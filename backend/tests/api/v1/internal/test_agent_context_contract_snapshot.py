"""Phase 3.1 tests — contract snapshot on the internal agent-context endpoint.

``GET /internal/data/agent-types/{id}/context`` (served by Control Center over
the service certificate + signed tenant headers) must return a single resolved
``contract`` block:

* declared result type, input/output resolved schema with one-level child
  expansion and list markers, data-type identity/slug/name, schema version,
  per-boundary scriptability, and the schema prompt block;
* the deprecated aliases (``output_type``, ``output_data_type_id``,
  ``output_schema``, ``output_json_schema``, ``output_schema_prompt``) stay
  populated for one release;
* no identity tokens, credentials, or provider secrets anywhere in the
  snapshot.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.internal.agent_data import get_agent_context
from app.db.models.agent_data_type import AgentDataType, AgentDataTypeChildReference
from app.db.models.agents import AgentInputType, AgentOutputType, AgentType

#: Key fragments that must NEVER appear in a contract snapshot.
_SECRET_MARKERS = (
    "api_key", "apikey", "token", "secret", "password",
    "authorization", "credential", "connection_string",
)


def _assert_no_secrets(node: Any) -> None:
    """Recursively assert no secret-bearing key appears in the snapshot."""
    if isinstance(node, dict):
        for key, value in node.items():
            assert not any(marker in str(key).lower() for marker in _SECRET_MARKERS), (
                f"contract snapshot must never carry a secret-bearing key: {key}"
            )
            _assert_no_secrets(value)
    elif isinstance(node, list):
        for item in node:
            _assert_no_secrets(item)


async def _seed_child_parent_data_types(
    db: AsyncSession,
) -> tuple[AgentDataType, AgentDataType]:
    """Seed a parent data type with a list-of-child field and its child row."""
    child = AgentDataType(
        name="Passenger",
        slug=f"passenger-{uuid.uuid4().hex[:8]}",
        description="one passenger",
        fields=[
            {"name": "full_name", "type": "string", "required": True},
            {"name": "seat", "type": "string", "required": False},
        ],
        schema={
            "type": "object",
            "properties": {
                "full_name": {"type": "string"},
                "seat": {"type": "string"},
            },
            "required": ["full_name"],
        },
        is_guided_representable=True,
        schema_version=2,
    )
    db.add(child)
    await db.flush()

    child_id = str(child.id)
    parent = AgentDataType(
        name="Booking",
        slug=f"booking-{uuid.uuid4().hex[:8]}",
        description="booking contract",
        fields=[
            {"name": "booking_ref", "type": "string", "required": True},
            {"name": "passengers", "type": "string", "required": False},
        ],
        schema={
            "type": "object",
            "properties": {
                "booking_ref": {"type": "string"},
                "passengers": {
                    "type": "array",
                    "description": "all passengers on the booking",
                    "items": {"type": "object", "x-parthenon-data-type-id": child_id},
                },
            },
            "required": ["booking_ref", "passengers"],
        },
        is_guided_representable=True,
        schema_version=2,
    )
    db.add(parent)
    await db.flush()
    db.add(
        AgentDataTypeChildReference(
            tenant_id=None,
            parent_data_type_id=parent.id,
            child_data_type_id=child.id,
            field_name="passengers",
            is_list=True,
        )
    )
    await db.flush()
    return parent, child


class TestContextContractSnapshot:
    @pytest.mark.asyncio
    async def test_typed_agent_snapshot_with_list_of_child(
        self, db_session: AsyncSession
    ) -> None:
        """A typed agent's context carries the full contract snapshot with the
        expanded list-of-child schema, plus the populated deprecated aliases."""
        parent, child = await _seed_child_parent_data_types(db_session)

        agent_type = AgentType(
            name=f"typed-agent-{uuid.uuid4().hex[:8]}",
            input_type=AgentInputType.none,
            output_type=AgentOutputType.typed,
            output_data_type_id=parent.id,
            output_schema=None,
        )
        db_session.add(agent_type)
        await db_session.flush()

        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        # ── Snapshot present and complete ─────────────────────────────────
        contract = context.contract
        assert contract is not None, "typed agent context must carry the snapshot"
        assert contract["declared_result_type"] == "typed"
        assert contract["conversational"] is False
        assert contract["legacy"] is False

        output_contract = contract["output_contract"]
        assert output_contract["source"] == "data_type"
        assert output_contract["enforced"] is True
        assert output_contract["data_type_id"] == str(parent.id)
        assert output_contract["data_type_slug"] == parent.slug
        assert output_contract["data_type_name"] == "Booking"
        assert output_contract["schema_version"] == 2

        # One-level child expansion + list marker.
        schema = output_contract["schema"]
        passengers = schema["properties"]["passengers"]
        assert passengers["type"] == "array"
        items = passengers["items"]
        assert items.get("x-parthenon-child-expanded") is True
        assert "full_name" in items["properties"]
        assert items["required"] == ["full_name"]
        # The child's identity survives expansion.
        assert items.get("x-parthenon-data-type-id") == str(child.id)
        assert set(schema["required"]) == {"booking_ref", "passengers"}

        # Scriptability: typed output boundary is scriptable; with no other
        # boundary present the advisory verdict permits fully_scripted.
        assert contract["output_boundary"] == "scriptable"
        assert contract["fully_scriptable"] is True

        # The schema prompt block rides the snapshot.
        prompt = contract["schema_prompt"]
        assert isinstance(prompt, str) and prompt
        assert "booking_ref" in prompt
        assert "full_name" in prompt  # expanded child fields included

        # ── Deprecated aliases stay populated ─────────────────────────────
        assert context.output_type == "typed"
        assert context.output_data_type_id == str(parent.id)
        assert context.output_data_type_name == "Booking"
        assert context.output_schema is None
        # Structured-output alias derives from the resolved contract now.
        assert context.output_json_schema is not None
        assert context.output_json_schema["properties"]["passengers"]["items"][
            "properties"
        ].keys() >= {"full_name", "seat"}
        assert context.output_schema_prompt is not None

        # ── No secrets anywhere in the snapshot ───────────────────────────
        _assert_no_secrets(contract)

    @pytest.mark.asyncio
    async def test_legacy_auto_agent_reads_as_text_with_aliases(
        self, db_session: AsyncSession
    ) -> None:
        """A legacy ``auto`` agent resolves to text; the legacy free-text schema
        stays on the alias field and is not enforced (no provider schema)."""
        legacy_schema = {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
        }
        agent_type = AgentType(
            name=f"legacy-agent-{uuid.uuid4().hex[:8]}",
            input_type=AgentInputType.none,
            output_type=AgentOutputType.auto,
            output_schema=legacy_schema,
        )
        db_session.add(agent_type)
        await db_session.flush()

        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        contract = context.contract
        assert contract is not None
        assert contract["declared_result_type"] == "text"
        assert contract["legacy"] is True
        assert "legacy_auto" in contract["legacy_reasons"]
        assert contract["output_boundary"] == "semantic"
        # Legacy schema surfaces read-only, never enforced.
        assert contract["output_contract"]["source"] == "legacy_schema"
        assert contract["output_contract"]["enforced"] is False

        # Deprecated aliases carry their previous values.
        assert context.output_type == "auto"
        assert context.output_schema == legacy_schema
        assert context.output_data_type_id is None
        assert context.output_json_schema is None
        assert context.output_schema_prompt is None
        _assert_no_secrets(contract)

    @pytest.mark.asyncio
    async def test_conversational_agent_has_no_contracts(
        self, db_session: AsyncSession
    ) -> None:
        """A conversational agent: text, no data-type contract, not a workflow
        boundary (conversational agents are fixed to text)."""
        agent_type = AgentType(
            name=f"conv-agent-{uuid.uuid4().hex[:8]}",
            input_type=AgentInputType.conversation,
            output_type=AgentOutputType.markdown,
        )
        db_session.add(agent_type)
        await db_session.flush()

        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        contract = context.contract
        assert contract is not None
        assert contract["declared_result_type"] == "text"
        assert contract["conversational"] is True
        assert contract["output_boundary"] == "not_a_boundary"
        assert contract["input_boundary"] == "not_a_boundary"
        assert contract["output_contract"]["source"] == "none"
        assert contract["schema_prompt"] is None
        _assert_no_secrets(contract)

    @pytest.mark.asyncio
    async def test_text_agent_snapshot_has_no_schema(
        self, db_session: AsyncSession
    ) -> None:
        """A plain text agent: declared text, no schema, aliases unchanged."""
        agent_type = AgentType(
            name=f"text-agent-{uuid.uuid4().hex[:8]}",
            input_type=AgentInputType.none,
            output_type=AgentOutputType.text,
        )
        db_session.add(agent_type)
        await db_session.flush()

        context = await get_agent_context(agent_type_id=agent_type.id, db=db_session)

        contract = context.contract
        assert contract is not None
        assert contract["declared_result_type"] == "text"
        assert contract["output_contract"]["source"] == "none"
        assert contract["output_contract"]["schema"] is None
        assert contract["schema_prompt"] is None
        assert context.output_json_schema is None
        assert context.output_schema_prompt is None
        assert context.output_type == "text"
