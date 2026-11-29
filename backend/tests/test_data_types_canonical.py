"""Tests for canonical data-type definitions, child references, list fields,
delete protection and projection drift repair.

Covers Phase 1 tasks 1.6–1.12 of ``unified-agent-io-contract``:

* primitive and enum round-trip between guided fields and canonical schema;
* list fields on primitives and on child references;
* one-level child rejection, self-reference rejection, cross-tenant rejection;
* delete protection from a parent data type, an input assignment, an output
  assignment and a decision tool;
* backfilled (schema-less) rows read correctly;
* source ↔ guided consistency and drift repair.
"""
from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.core.resource_types import RT_AGENT_DATA_TYPES
from app.db.models.agent_data_type import AgentDataType, AgentDataTypeChildReference
from app.db.models.agents import AgentInputType, AgentOutputType, AgentType
from app.db.models.decision_tools import DecisionTool
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.main import create_app
from app.middleware.auth import JWTAuthMiddleware
from app.services.data_types import schema_canonicalizer as canonical
from app.services.data_types.service import (
    DataTypeService,
    DataTypeValidationError,
)


# ── auth / client helpers (mirrors tests/test_data_types_api.py) ─────────────


def _bypass_auth():
    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "test-admin", "roles": ["admin"]}
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


def _allow_permission():
    def override():
        return {"sub": "test-admin", "roles": ["admin"]}

    return override


@pytest_asyncio.fixture
async def authed_client(test_engine):
    app = create_app()
    for action in ("read", "create", "update", "delete", "manage"):
        app.dependency_overrides[
            require_permission(RT_AGENT_DATA_TYPES, action)
        ] = _allow_permission()

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    with _bypass_auth():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


def _unique(prefix: str = "dt") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _payload(name: str | None = None, fields: list[dict[str, Any]] | None = None):
    unique = _unique()
    return {
        "name": name or unique,
        "slug": unique,
        "description": "test data type",
        "fields": fields
        or [
            {"name": "title", "type": "string", "required": True},
            {"name": "count", "type": "number", "required": False},
        ],
    }


async def _create_type(client: AsyncClient, **kwargs) -> dict[str, Any]:
    resp = await client.post("/api/v1/data-types", json=_payload(**kwargs))
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── 1.6 canonicalizer ────────────────────────────────────────────────────────


class TestSchemaCanonicalizer:
    def test_primitive_round_trip(self):
        fields = [
            {"name": "title", "type": "string", "required": True, "description": "T"},
            {"name": "count", "type": "number", "required": False, "default": 0},
            {"name": "active", "type": "boolean", "required": True},
            {"name": "when", "type": "date", "required": False},
        ]
        schema = canonical.fields_to_schema(fields)
        assert schema["type"] == "object"
        assert schema["properties"]["title"] == {
            "type": "string",
            "description": "T",
        }
        assert schema["properties"]["when"] == {"type": "string", "format": "date"}
        assert schema["required"] == ["title", "active"]

        back = canonical.schema_to_fields(schema)
        assert [f["name"] for f in back] == ["title", "count", "active", "when"]
        assert canonical.fields_to_schema(back) == schema
        assert canonical.is_guided_representable(schema)

    def test_enum_round_trip_preserves_value_descriptions(self):
        fields = [
            {
                "name": "severity",
                "type": "enum",
                "enum_values": [
                    {"value": "low", "description": "Low severity"},
                    {"value": "high"},
                ],
                "required": True,
            }
        ]
        schema = canonical.fields_to_schema(fields)
        assert schema["properties"]["severity"]["enum"] == ["low", "high"]
        assert schema["properties"]["severity"][canonical.ENUM_VALUES_KEY] == [
            {"value": "low", "description": "Low severity"},
            {"value": "high", "description": None},
        ]
        back = canonical.schema_to_fields(schema)
        assert back[0]["type"] == "enum"
        assert back[0]["enum_values"] == [
            {"value": "low", "description": "Low severity"},
            {"value": "high", "description": None},
        ]
        assert canonical.is_guided_representable(schema)

    def test_list_of_primitives_round_trip(self):
        fields = [
            {"name": "tags", "type": "string", "is_list": True, "required": False},
            {"name": "dates", "type": "date", "is_list": True, "required": False},
        ]
        schema = canonical.fields_to_schema(fields)
        assert schema["properties"]["tags"] == {
            "type": "array",
            "items": {"type": "string"},
        }
        assert schema["properties"]["dates"] == {
            "type": "array",
            "items": {"type": "string", "format": "date"},
        }
        back = canonical.schema_to_fields(schema)
        assert all(f["is_list"] for f in back)
        assert canonical.fields_to_schema(back) == schema

    def test_child_single_and_list_round_trip(self):
        child_id = str(uuid.uuid4())
        fields = [
            {"name": "home", "type": "child", "child_data_type_id": child_id},
            {
                "name": "passengers",
                "type": "child",
                "child_data_type_id": child_id,
                "is_list": True,
                "required": True,
            },
        ]
        schema = canonical.fields_to_schema(fields)
        assert schema["properties"]["home"] == {
            "type": "object",
            canonical.CHILD_ID_KEY: child_id,
        }
        assert schema["properties"]["passengers"] == {
            "type": "array",
            "items": {"type": "object", canonical.CHILD_ID_KEY: child_id},
        }
        refs = {r.field_name: r for r in canonical.extract_child_references(schema)}
        assert refs["home"].is_list is False
        assert refs["passengers"].is_list is True
        assert str(refs["home"].child_data_type_id) == child_id
        assert canonical.is_guided_representable(schema)

    def test_nested_object_is_rejected_not_truncated(self):
        nested = {
            "type": "object",
            "properties": {
                "inner": {"type": "object", "properties": {"x": {"type": "string"}}}
            },
        }
        problems = canonical.validate_schema(nested)
        assert problems and problems[0].field == "inner"
        assert "Nested objects are not supported" in problems[0].message
        assert not canonical.is_guided_representable(nested)

    def test_nested_array_is_rejected(self):
        nested = {
            "type": "object",
            "properties": {"grid": {"type": "array", "items": {"type": "array"}}},
        }
        problems = canonical.validate_schema(nested)
        assert any("Nested arrays" in p.message for p in problems)

    def test_composition_keywords_are_rejected(self):
        composed = {
            "type": "object",
            "properties": {"x": {"$ref": "#/definitions/x"}},
        }
        problems = canonical.validate_schema(composed)
        assert problems

    def test_extra_keywords_are_stripped_and_representable(self):
        """pattern/minimum-style keywords are stripped (never enforced), so
        the definition stays fully guided-representable."""
        schema = {
            "type": "object",
            "title": "Extra",
            "properties": {"x": {"type": "string", "pattern": "^a"}},
            "required": ["x"],
        }
        assert canonical.validate_schema(schema) == []
        stripped = canonical.strip_unsupported_keywords(schema)
        assert stripped["properties"]["x"] == {"type": "string"}
        assert canonical.is_guided_representable(stripped)
        # The guided projection survives the round trip.
        fields = canonical.schema_to_fields(stripped)
        assert fields[0]["name"] == "x"
        assert canonical.fields_to_schema(fields) == stripped

    def test_text_field_round_trips_as_multiline_string(self):
        fields = [{"name": "notes", "type": "text", "required": False}]
        schema = canonical.fields_to_schema(fields)
        assert schema["properties"]["notes"] == {
            "type": "string",
            "x-parthenon-multiline": True,
        }
        back = canonical.schema_to_fields(schema)
        assert back[0]["type"] == "text"
        assert canonical.is_guided_representable(schema)

    def test_integer_maps_to_number_when_stripped(self):
        schema = {
            "type": "object",
            "properties": {"n": {"type": "integer", "maximum": 10}},
        }
        stripped = canonical.strip_unsupported_keywords(schema)
        assert stripped["properties"]["n"] == {"type": "number"}
        assert canonical.is_guided_representable(stripped)

    def test_guided_field_validation_errors_name_the_field(self):
        with pytest.raises(canonical.SchemaDefinitionError) as exc:
            canonical.fields_to_schema(
                [{"name": "passengers", "type": "child"}], strict=True
            )
        assert any(p.field == "passengers" for p in exc.value.problems)

        with pytest.raises(canonical.SchemaDefinitionError) as exc:
            canonical.fields_to_schema(
                [{"name": "status", "type": "enum"}], strict=True
            )
        assert any(p.field == "status" for p in exc.value.problems)

    def test_drift_detection_is_field_level(self):
        schema = canonical.fields_to_schema(
            [
                {"name": "title", "type": "string", "required": True},
                {"name": "count", "type": "number", "required": False},
            ]
        )
        assert not canonical.detect_projection_drift(
            schema, canonical.schema_to_fields(schema)
        ).drifted

        drifted_fields = [
            {"name": "title", "type": "number", "required": True},
            {"name": "extra", "type": "string"},
        ]
        drift = canonical.detect_projection_drift(schema, drifted_fields)
        assert drift.drifted
        kinds = {(d.field, d.kind) for d in drift.differences}
        assert ("title", "type") in kinds
        assert ("count", "missing_in_projection") in kinds
        assert ("extra", "unexpected_in_projection") in kinds
        assert drift.has_definition

    def test_drift_without_definition_is_reported_as_pre_change(self):
        drift = canonical.detect_projection_drift(None, self._legacy_fields())
        assert drift.has_definition is False
        assert drift.drifted is False

    def test_regenerate_projection_matches_definition(self):
        schema = canonical.fields_to_schema(
            [{"name": "a", "type": "boolean", "required": False}]
        )
        assert canonical.regenerate_projection(schema) == canonical.schema_to_fields(schema)

    @staticmethod
    def _legacy_fields() -> list[dict[str, Any]]:
        return [{"name": "title", "type": "string", "required": True}]


# ── 1.7/1.8/1.11 API: definitions, list/child, source mode ──────────────────


class TestApiDefinitions:
    @pytest.mark.asyncio
    async def test_create_guided_fields_returns_definition_and_list_flag(
        self, authed_client: AsyncClient
    ):
        data = await _create_type(
            authed_client,
            fields=[
                {"name": "title", "type": "string", "required": True},
                {"name": "tags", "type": "string", "is_list": True, "required": False},
            ],
        )
        assert data["schema"]["properties"]["title"] == {"type": "string"}
        assert data["schema"]["properties"]["tags"] == {
            "type": "array",
            "items": {"type": "string"},
        }
        assert data["fields"][1]["is_list"] is True
        assert data["is_guided_representable"] is True
        assert data["schema_version"] == canonical.SCHEMA_VERSION_AUTHORED

    @pytest.mark.asyncio
    async def test_create_from_schema_source_mode(self, authed_client: AsyncClient):
        schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Full name"},
                "score": {"type": "number"},
            },
            "required": ["name"],
        }
        resp = await authed_client.post(
            "/api/v1/data-types",
            json={"name": _unique(), "slug": _unique(), "schema": schema},
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["schema"] == schema
        assert [f["name"] for f in data["fields"]] == ["name", "score"]
        assert data["fields"][0]["description"] == "Full name"

    @pytest.mark.asyncio
    async def test_source_mode_definition_wins_over_fields(
        self, authed_client: AsyncClient
    ):
        schema = {
            "type": "object",
            "properties": {"from_schema": {"type": "boolean"}},
        }
        resp = await authed_client.post(
            "/api/v1/data-types",
            json={
                "name": _unique(),
                "slug": _unique(),
                "schema": schema,
                "fields": [{"name": "from_fields", "type": "string"}],
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["schema"] == schema
        assert [f["name"] for f in data["fields"]] == ["from_schema"]

    @pytest.mark.asyncio
    async def test_unrepresentable_source_saves_with_flagged_representability(
        self, authed_client: AsyncClient
    ):
        schema = {
            "type": "object",
            "title": "Extended",
            "properties": {"x": {"type": "string", "pattern": "^a"}},
        }
        resp = await authed_client.post(
            "/api/v1/data-types",
            json={"name": _unique(), "slug": _unique(), "schema": schema},
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        # pattern-style keywords are stripped, not flagged non-representable
        assert data["is_guided_representable"] is True
        assert data["schema"]["properties"]["x"] == {"type": "string"}

    @pytest.mark.asyncio
    async def test_nested_source_definition_is_rejected_with_field(
        self, authed_client: AsyncClient
    ):
        resp = await authed_client.post(
            "/api/v1/data-types",
            json={
                "name": _unique(),
                "slug": _unique(),
                "schema": {
                    "type": "object",
                    "properties": {
                        "inner": {
                            "type": "object",
                            "properties": {"x": {"type": "string"}},
                        }
                    },
                },
            },
        )
        assert resp.status_code == 422, resp.text
        assert "inner" in resp.text

    @pytest.mark.asyncio
    async def test_child_without_id_is_rejected(self, authed_client: AsyncClient):
        resp = await authed_client.post(
            "/api/v1/data-types",
            json=_payload(
                fields=[{"name": "passengers", "type": "child"}]
            ),
        )
        assert resp.status_code == 422, resp.text
        assert "passengers" in resp.text

    @pytest.mark.asyncio
    async def test_child_reference_is_returned_and_counted(
        self, authed_client: AsyncClient
    ):
        child = await _create_type(authed_client)
        parent = await _create_type(
            authed_client,
            fields=[
                {
                    "name": "passengers",
                    "type": "child",
                    "child_data_type_id": child["id"],
                    "is_list": True,
                }
            ],
        )
        assert parent["child_reference_count"] == 1
        ref = parent["child_references"][0]
        assert ref["field_name"] == "passengers"
        assert ref["is_list"] is True
        assert ref["child_data_type_id"] == child["id"]

        detail = await authed_client.get(f"/api/v1/data-types/{child['id']}")
        assert detail.status_code == 200
        usage = detail.json()["usage"]
        parent_refs = usage["parent_data_types"]
        assert parent_refs[0]["name"] == parent["name"]
        assert parent_refs[0]["fields"][0]["field_name"] == "passengers"
        assert parent_refs[0]["fields"][0]["is_list"] is True

    @pytest.mark.asyncio
    async def test_validate_source_route(self, authed_client: AsyncClient):
        valid = await authed_client.post(
            "/api/v1/data-types/validate-source",
            json={
                "schema": {
                    "type": "object",
                    "properties": {"x": {"type": "string"}},
                }
            },
        )
        assert valid.status_code == 200, valid.text
        assert valid.json()["valid"] is True
        assert valid.json()["is_guided_representable"] is True
        assert valid.json()["fields"][0]["name"] == "x"

        invalid = await authed_client.post(
            "/api/v1/data-types/validate-source",
            json={
                "schema": {
                    "type": "object",
                    "properties": {
                        "inner": {"type": "object", "properties": {}}
                    },
                }
            },
        )
        assert invalid.status_code == 200, invalid.text
        body = invalid.json()
        assert body["valid"] is False
        assert body["is_guided_representable"] is False
        assert any(p["field"] == "inner" for p in body["problems"])

        # Nothing was persisted.
        listing = await authed_client.get("/api/v1/data-types", params={"search": "inner"})
        assert listing.json()["total"] == 0

    @pytest.mark.asyncio
    async def test_list_returns_schema_and_child_count(self, authed_client: AsyncClient):
        child = await _create_type(authed_client)
        await _create_type(
            authed_client,
            fields=[
                {"name": "one", "type": "child", "child_data_type_id": child["id"]},
                {
                    "name": "many",
                    "type": "child",
                    "child_data_type_id": child["id"],
                    "is_list": True,
                },
            ],
        )
        resp = await authed_client.get(
            "/api/v1/data-types", params={"search": child["name"]}
        )
        assert resp.status_code == 200
        item = next(i for i in resp.json()["items"] if i["id"] == child["id"])
        assert item["schema"]["type"] == "object"
        assert item["child_reference_count"] == 0
        assert item["is_guided_representable"] is True

    @pytest.mark.asyncio
    async def test_usage_true_lists_agent_types_split_by_input_output(
        self, authed_client: AsyncClient, db_session: AsyncSession
    ):
        data_type = await _create_type(authed_client)
        dt_id = uuid.UUID(data_type["id"])

        db_session.add_all(
            [
                AgentType(
                    name=_unique("out"),
                    output_data_type_id=dt_id,
                    input_type=AgentInputType.none,
                    output_type=AgentOutputType.typed,
                ),
                AgentType(
                    name=_unique("in"),
                    input_data_type_id=dt_id,
                    input_type=AgentInputType.typed,
                    output_type=AgentOutputType.text,
                ),
            ]
        )
        await db_session.commit()

        resp = await authed_client.get(
            "/api/v1/data-types", params={"usage": "true", "search": data_type["name"]}
        )
        assert resp.status_code == 200, resp.text
        item = next(i for i in resp.json()["items"] if i["id"] == data_type["id"])
        usage = item["usage"]
        assert len(usage["output_agent_types"]) == 1
        assert len(usage["input_agent_types"]) == 1
        assert len(usage["referencing_agent_types"]) == 1  # legacy key = output
        assert usage["total_dependents"] == 2


    @pytest.mark.asyncio
    async def test_update_source_mode_regenerates_projection_and_fields_keep_schema(
        self, authed_client: AsyncClient
    ):
        created = await _create_type(
            authed_client,
            fields=[{"name": "title", "type": "string"}],
        )

        schema = {
            "type": "object",
            "properties": {
                "age": {"type": "number"},
                "active": {"type": "boolean"},
            },
            "required": ["age"],
        }
        updated = await authed_client.put(
            f"/api/v1/data-types/{created['id']}", json={"schema": schema}
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["schema"] == schema
        assert [f["name"] for f in body["fields"]] == ["age", "active"]
        assert body["fields"][0]["required"] is True

        # The guided view derives the definition on the next save.
        guided = await authed_client.put(
            f"/api/v1/data-types/{created['id']}",
            json={"fields": [{"name": "note", "type": "string", "is_list": True}]},
        )
        assert guided.status_code == 200, guided.text
        guided_body = guided.json()
        assert guided_body["schema"]["properties"]["note"] == {
            "type": "array",
            "items": {"type": "string"},
        }
        assert guided_body["fields"][0]["is_list"] is True

    @pytest.mark.asyncio
    async def test_child_not_found_is_rejected_with_field(
        self, authed_client: AsyncClient
    ):
        resp = await authed_client.post(
            "/api/v1/data-types",
            json=_payload(
                fields=[
                    {
                        "name": "linked",
                        "type": "child",
                        "child_data_type_id": str(uuid.uuid4()),
                    }
                ]
            ),
        )
        assert resp.status_code == 422, resp.text
        assert "linked" in resp.text
        assert "does not exist" in resp.text

    @pytest.mark.asyncio
    async def test_one_level_rejection_via_api(self, authed_client: AsyncClient):
        grandchild = await _create_type(authed_client)
        child = await _create_type(
            authed_client,
            fields=[
                {
                    "name": "grandchild",
                    "type": "child",
                    "child_data_type_id": grandchild["id"],
                }
            ],
        )
        resp = await authed_client.post(
            "/api/v1/data-types",
            json=_payload(
                fields=[
                    {
                        "name": "child",
                        "type": "child",
                        "child_data_type_id": child["id"],
                    }
                ]
            ),
        )
        assert resp.status_code == 422, resp.text
        assert "one level" in resp.text.lower()

    @pytest.mark.asyncio
    async def test_delete_blocked_by_parent_reports_usage_in_detail(
        self, authed_client: AsyncClient
    ):
        child = await _create_type(authed_client)
        parent = await _create_type(
            authed_client,
            fields=[
                {"name": "linked", "type": "child", "child_data_type_id": child["id"]}
            ],
        )
        detail = await authed_client.get(f"/api/v1/data-types/{child['id']}")
        usage = detail.json()["usage"]
        assert usage["parent_data_types"][0]["id"] == parent["id"]
        assert usage["total_dependents"] == 1


# ── 1.9 delete protection ────────────────────────────────────────────────────


class TestDeleteProtection:
    @pytest.mark.asyncio
    async def test_delete_blocked_by_parent_names_field_and_child_survives_parent_delete(
        self, authed_client: AsyncClient
    ):
        child = await _create_type(authed_client)
        parent = await _create_type(
            authed_client,
            fields=[
                {
                    "name": "passengers",
                    "type": "child",
                    "child_data_type_id": child["id"],
                    "is_list": True,
                }
            ],
        )

        blocked = await authed_client.delete(f"/api/v1/data-types/{child['id']}")
        assert blocked.status_code == 409, blocked.text
        detail = blocked.json()["detail"]
        assert detail["parent_data_types"][0]["name"] == parent["name"]
        assert detail["parent_data_types"][0]["fields"][0]["field_name"] == "passengers"
        assert parent["name"] in detail["error"]

        # Deleting the parent removes only its own child rows.
        deleted = await authed_client.delete(f"/api/v1/data-types/{parent['id']}")
        assert deleted.status_code == 204, deleted.text
        assert (
            await authed_client.get(f"/api/v1/data-types/{child['id']}")
        ).status_code == 200

    @pytest.mark.asyncio
    async def test_delete_blocked_by_input_agent_type(
        self, authed_client: AsyncClient, db_session: AsyncSession
    ):
        data_type = await _create_type(authed_client)
        agent = AgentType(
            name=_unique("input-agent"),
            input_data_type_id=uuid.UUID(data_type["id"]),
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.text,
        )
        db_session.add(agent)
        await db_session.commit()

        resp = await authed_client.delete(f"/api/v1/data-types/{data_type['id']}")
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["input_agent_types"][0]["name"] == agent.name
        assert agent.name in detail["error"]

    @pytest.mark.asyncio
    async def test_delete_blocked_by_output_agent_type(
        self, authed_client: AsyncClient, db_session: AsyncSession
    ):
        data_type = await _create_type(authed_client)
        agent = AgentType(
            name=_unique("output-agent"),
            output_data_type_id=uuid.UUID(data_type["id"]),
            input_type=AgentInputType.none,
            output_type=AgentOutputType.typed,
        )
        db_session.add(agent)
        await db_session.commit()

        resp = await authed_client.delete(f"/api/v1/data-types/{data_type['id']}")
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["output_agent_types"][0]["name"] == agent.name
        assert detail["referencing_agent_types"][0]["name"] == agent.name

    @pytest.mark.asyncio
    async def test_delete_blocked_by_decision_tool(
        self, authed_client: AsyncClient, db_session: AsyncSession
    ):
        data_type = await _create_type(authed_client)
        tool = DecisionTool(
            name=_unique("decision"),
            input_data_type_id=uuid.UUID(data_type["id"]),
        )
        db_session.add(tool)
        await db_session.commit()

        resp = await authed_client.delete(f"/api/v1/data-types/{data_type['id']}")
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["decision_tools"][0]["name"] == tool.name
        assert tool.name in detail["error"]


# ── 1.8 service child rules ──────────────────────────────────────────────────


class TestServiceChildRules:
    @pytest.mark.asyncio
    async def test_child_must_exist(self, db_session: AsyncSession):
        service = DataTypeService()
        name = _unique()
        with pytest.raises(DataTypeValidationError) as exc:
            await service.create(
                db_session,
                name=name,
                slug=_unique(),
                description=None,
                fields=[
                    {
                        "name": "broken",
                        "type": "child",
                        "child_data_type_id": str(uuid.uuid4()),
                    }
                ],
                tenant_id=None,
            )
        assert any(p.field == "broken" for p in exc.value.problems)
        count = (
            await db_session.execute(
                select(func.count())
                .select_from(AgentDataType)
                .where(AgentDataType.name == name)
            )
        ).scalar_one()
        assert count == 0  # no partial write

    @pytest.mark.asyncio
    async def test_self_reference_is_rejected(self, db_session: AsyncSession):
        service = DataTypeService()
        created = await service.create(
            db_session,
            name=_unique(),
            slug=_unique(),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        data_type = created.data_type

        with pytest.raises(DataTypeValidationError) as exc:
            await service.update(
                db_session,
                data_type.id,
                fields=[
                    {
                        "name": "self",
                        "type": "child",
                        "child_data_type_id": str(data_type.id),
                    }
                ],
            )
        assert any(p.field == "self" for p in exc.value.problems)

    @pytest.mark.asyncio
    async def test_cross_tenant_child_is_rejected(self, db_session: AsyncSession):
        tenant_a = Tenant(name=_unique("tenant-a"), slug=_unique("tenant-a"))
        tenant_b = Tenant(name=_unique("tenant-b"), slug=_unique("tenant-b"))
        db_session.add_all([tenant_a, tenant_b])
        await db_session.flush()

        service = DataTypeService()
        child = await service.create(
            db_session,
            name=_unique("child"),
            slug=_unique("child"),
            description=None,
            fields=[{"name": "title", "type": "string"}],
            tenant_id=tenant_b.id,
        )

        with pytest.raises(DataTypeValidationError) as exc:
            await service.create(
                db_session,
                name=_unique("parent"),
                slug=_unique("parent"),
                description=None,
                fields=[
                    {
                        "name": "linked",
                        "type": "child",
                        "child_data_type_id": str(child.data_type.id),
                    }
                ],
                tenant_id=tenant_a.id,
            )
        assert any(
            p.field == "linked" and "different tenant" in p.message
            for p in exc.value.problems
        )
        parents = (
            await db_session.execute(
                select(func.count())
                .select_from(AgentDataType)
                .where(AgentDataType.tenant_id == tenant_a.id)
            )
        ).scalar_one()
        assert parents == 0

    @pytest.mark.asyncio
    async def test_one_level_rejected_both_directions(self, db_session: AsyncSession):
        service = DataTypeService()
        grandchild = await service.create(
            db_session,
            name=_unique("grandchild"),
            slug=_unique("grandchild"),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        child = await service.create(
            db_session,
            name=_unique("child"),
            slug=_unique("child"),
            description=None,
            fields=[
                {
                    "name": "grandchild",
                    "type": "child",
                    "child_data_type_id": str(grandchild.data_type.id),
                }
            ],
        )

        # A type that already has children cannot become a child itself.
        with pytest.raises(DataTypeValidationError) as exc:
            await service.create(
                db_session,
                name=_unique("parent"),
                slug=_unique("parent"),
                description=None,
                fields=[
                    {
                        "name": "child",
                        "type": "child",
                        "child_data_type_id": str(child.data_type.id),
                    }
                ],
            )
        assert any("one level" in p.message.lower() for p in exc.value.problems)

        # A child data type cannot gain children of its own.
        with pytest.raises(DataTypeValidationError) as exc:
            await service.update(
                db_session,
                grandchild.data_type.id,
                fields=[
                    {
                        "name": "nested",
                        "type": "child",
                        "child_data_type_id": str(child.data_type.id),
                    }
                ],
            )
        assert any("one level" in p.message.lower() for p in exc.value.problems)

    @pytest.mark.asyncio
    async def test_update_returns_dependent_parents(self, db_session: AsyncSession):
        service = DataTypeService()
        child = await service.create(
            db_session,
            name=_unique("child"),
            slug=_unique("child"),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        parent = await service.create(
            db_session,
            name=_unique("parent"),
            slug=_unique("parent"),
            description=None,
            fields=[
                {
                    "name": "linked",
                    "type": "child",
                    "child_data_type_id": str(child.data_type.id),
                    "is_list": True,
                }
            ],
        )

        result = await service.update(
            db_session,
            child.data_type.id,
            fields=[{"name": "title", "type": "string", "description": "edited"}],
        )
        assert len(result.dependent_parents) == 1
        assert result.dependent_parents[0]["id"] == str(parent.data_type.id)
        assert result.dependent_parents[0]["fields"] == [
            {"field_name": "linked", "is_list": True}
        ]

    @pytest.mark.asyncio
    async def test_projection_and_child_rows_are_consistent_after_save(
        self, db_session: AsyncSession
    ):
        service = DataTypeService()
        child = await service.create(
            db_session,
            name=_unique("child"),
            slug=_unique("child"),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        parent = await service.create(
            db_session,
            name=_unique("parent"),
            slug=_unique("parent"),
            description=None,
            fields=[
                {"name": "count", "type": "number"},
                {
                    "name": "children",
                    "type": "child",
                    "child_data_type_id": str(child.data_type.id),
                    "is_list": True,
                },
            ],
        )
        dt = parent.data_type
        assert dt.schema["properties"]["children"]["type"] == "array"
        assert dt.fields[1]["is_list"] is True

        rows = (
            await db_session.execute(
                select(AgentDataTypeChildReference).where(
                    AgentDataTypeChildReference.parent_data_type_id == dt.id
                )
            )
        ).scalars().all()
        assert [(r.field_name, r.is_list) for r in rows] == [("children", True)]


# ── 1.10 drift reconcile / repair + backfilled reads ────────────────────────


class TestReconcileAndLegacyReads:
    @pytest.mark.asyncio
    async def test_backfilled_row_reads_through_derived_definition(
        self, authed_client: AsyncClient, db_session: AsyncSession
    ):
        # Simulate a pre-change row: fields only, no canonical definition.
        data_type = AgentDataType(
            id=uuid.uuid4(),
            tenant_id=None,
            name=_unique("legacy"),
            slug=_unique("legacy"),
            schema=None,
            fields=[
                {"name": "title", "type": "string", "required": True},
                {
                    "name": "severity",
                    "type": "enum",
                    "enum_values": ["low", "high"],
                    "required": False,
                },
            ],
        )
        db_session.add(data_type)
        await db_session.commit()

        resp = await authed_client.get(f"/api/v1/data-types/{data_type.id}")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["schema"]["type"] == "object"
        assert body["schema"]["properties"]["severity"]["enum"] == ["low", "high"]
        assert body["is_guided_representable"] is True

    @pytest.mark.asyncio
    async def test_reconcile_reports_pre_change_rows_separately(
        self, db_session: AsyncSession
    ):
        data_type = AgentDataType(
            id=uuid.uuid4(),
            tenant_id=None,
            name=_unique("legacy"),
            slug=_unique("legacy"),
            schema=None,
            fields=[{"name": "title", "type": "string"}],
        )
        db_session.add(data_type)
        await db_session.commit()

        report = await DataTypeService().reconcile_projections(
            db_session, repair=True, data_type_id=data_type.id
        )
        assert report["pre_change"] == [
            {"id": str(data_type.id), "name": data_type.name}
        ]
        assert report["drifted"] == []
        assert report["repaired"] == []

    @pytest.mark.asyncio
    async def test_reconcile_detects_and_repairs_corrupted_projection(
        self, db_session: AsyncSession
    ):
        service = DataTypeService()
        created = await service.create(
            db_session,
            name=_unique(),
            slug=_unique(),
            description=None,
            fields=[
                {"name": "title", "type": "string", "required": True},
                {"name": "count", "type": "number", "required": False},
            ],
        )
        data_type = created.data_type
        data_type_id = data_type.id
        expected_fields = canonical.schema_to_fields(data_type.schema)

        # Corrupt the projection while leaving the definition untouched.
        await db_session.execute(
            update(AgentDataType)
            .where(AgentDataType.id == data_type_id)
            .values(fields=[{"name": "wrong", "type": "boolean"}])
        )
        await db_session.commit()
        db_session.expire_all()

        report = await service.reconcile_projections(
            db_session, repair=True, data_type_id=data_type_id
        )
        assert report["drifting_count"] == 1
        assert report["repaired"][0]["id"] == str(data_type_id)
        assert report["repaired"][0]["differences"]

        db_session.expire_all()
        repaired = await service.get(db_session, data_type_id)
        assert repaired.fields == expected_fields

        # Repair is idempotent: a second pass reports zero drift.
        second = await service.reconcile_projections(
            db_session, repair=True, data_type_id=data_type_id
        )
        assert second["drifting_count"] == 0

    @pytest.mark.asyncio
    async def test_reconcile_repairs_child_reference_drift(
        self, db_session: AsyncSession
    ):
        service = DataTypeService()
        child = await service.create(
            db_session,
            name=_unique("child"),
            slug=_unique("child"),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        parent = await service.create(
            db_session,
            name=_unique("parent"),
            slug=_unique("parent"),
            description=None,
            fields=[
                {
                    "name": "linked",
                    "type": "child",
                    "child_data_type_id": str(child.data_type.id),
                    "is_list": True,
                }
            ],
        )
        parent_id = parent.data_type.id

        # Drop the projection row behind the service's back.
        await db_session.execute(
            AgentDataTypeChildReference.__table__.delete().where(
                AgentDataTypeChildReference.parent_data_type_id == parent_id
            )
        )
        await db_session.commit()

        report = await service.reconcile_projections(
            db_session, repair=True, data_type_id=parent_id
        )
        assert report["drifting_count"] == 1
        assert report["repaired"][0]["child_reference_drift"] is True
        db_session.expire_all()

        rows = await service._children.list_child_rows(db_session, parent_id)
        assert [(r.field_name, r.is_list) for r in rows] == [("linked", True)]

    @pytest.mark.asyncio
    async def test_reconcile_without_repair_reports_only(self, db_session: AsyncSession):
        service = DataTypeService()
        created = await service.create(
            db_session,
            name=_unique(),
            slug=_unique(),
            description=None,
            fields=[{"name": "title", "type": "string"}],
        )
        data_type = created.data_type
        data_type_id = data_type.id
        await db_session.execute(
            update(AgentDataType)
            .where(AgentDataType.id == data_type_id)
            .values(fields=[{"name": "wrong", "type": "number"}])
        )
        await db_session.commit()
        db_session.expire_all()

        report = await service.reconcile_projections(
            db_session, repair=False, data_type_id=data_type_id
        )
        assert report["drifting_count"] == 1
        assert report["repaired"] == []

        db_session.expire_all()
        unchanged = await service.get(db_session, data_type_id)
        assert unchanged.fields == [{"name": "wrong", "type": "number"}]
