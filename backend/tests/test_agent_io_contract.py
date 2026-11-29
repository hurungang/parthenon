"""Phase 2 tests for the unified agent I/O contract.

Covers tasks 2.1–2.10 of ``unified-agent-io-contract``:

* declared-result-type normalisation and the contract resolution matrix;
* the legacy adapter (auto/markdown/json → text, typed-without-data-type → text,
  legacy free-text schemas surfaced read-only);
* the read-only contract snapshot with one level of child expansion;
* scriptability classification (declared type only);
* envelope build / normalise / validate invariants;
* invariant enforcement on the REST write path and the management/assistant
  path;
* the resolved contract on the agent-type read path (declared type, both
  contracts, legacy markers);
* no stored value is ever rewritten by a read.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.api.v1.internal import management_tools
from app.core.resource_types import RT_AGENT, RT_AGENT_DATA_TYPES, RT_AGENT_SKILLS
from app.db.models.agent_data_type import AgentDataType
from app.db.models.agents import AgentInputType, AgentOutputType, AgentType
from app.db.session import get_db
from app.main import create_app
from app.middleware.auth import JWTAuthMiddleware
from app.schemas.result_envelope import (
    EnvelopeError,
    EnvelopeProducer,
    EnvelopeStatus,
    ResultEnvelope,
)
from app.services.agents import io_contract as contract
from app.services.agents.io_contract import (
    BoundaryClassification,
    ContractSource,
    DeclaredResultType,
)
from app.services.agents.management_payload import ManagementValidationError

TENANT_A = uuid.uuid4()
TENANT_B = uuid.uuid4()


def _dt(
    *,
    name: str = "Passenger",
    slug: str = "passenger",
    schema: dict[str, Any] | None = None,
    fields: list[dict[str, Any]] | None = None,
    schema_version: int = 2,
) -> dict[str, Any]:
    """Duck-typed data type row (io_contract accepts dicts and ORM rows)."""
    return {
        "id": str(uuid.uuid4()),
        "name": name,
        "slug": slug,
        "schema": schema,
        "fields": fields,
        "schema_version": schema_version,
        "is_guided_representable": True,
    }


def _data_type_schema(*, list_child: bool = False, child_id: str | None = None) -> dict[str, Any]:
    passenger_prop: dict[str, Any] = {
        "type": "object",
        "x-parthenon-data-type-id": child_id or str(uuid.uuid4()),
        "description": "one passenger",
    }
    prop = {"type": "array", "items": passenger_prop} if list_child else passenger_prop
    return {
        "type": "object",
        "properties": {
            "booking_ref": {"type": "string"},
            "passengers": prop,
        },
        "required": ["booking_ref"],
    }


# ── 2.1 / 2.2 — normalisation and the legacy adapter ─────────────────────────


class TestDeclaredResultTypeNormalization:
    @pytest.mark.parametrize(
        ("stored", "input_type", "expected"),
        [
            ("auto", "none", DeclaredResultType.text),
            ("text", "none", DeclaredResultType.text),
            ("markdown", "none", DeclaredResultType.text),
            ("json", "none", DeclaredResultType.text),
            ("typed", "none", DeclaredResultType.typed),
            (None, "none", DeclaredResultType.text),
            ("unknown-value", "none", DeclaredResultType.text),
            # Conversational: always text under the simplified vocabulary.
            ("auto", "conversation", DeclaredResultType.text),
            (None, "conversation", DeclaredResultType.text),
            ("typed", "conversation", DeclaredResultType.text),
            ("markdown", "conversation", DeclaredResultType.text),
        ],
    )
    def test_task_and_conversational_normalisation(self, stored, input_type, expected):
        assert (
            contract.normalize_declared_result_type(stored, input_type) is expected
        )

    def test_typed_without_data_type_reads_as_text(self):
        assert (
            contract.normalize_declared_result_type(
                "typed", "none", has_output_data_type=False
            )
            is DeclaredResultType.text
        )

    def test_enum_members_and_strings_are_interchangeable(self):
        assert (
            contract.normalize_declared_result_type(AgentOutputType.markdown, "none")
            is DeclaredResultType.text
        )
        assert (
            contract.normalize_declared_result_type(
                "conversation", AgentInputType.conversation
            )
            is DeclaredResultType.text
        )


class TestLegacyAdapter:
    def test_task_auto_is_text_and_never_reclassified(self):
        legacy = contract.normalize_legacy_contract(
            stored_result_type="auto",
            input_type="none",
            input_schema=None,
            output_schema=None,
        )
        assert legacy.declared_result_type is DeclaredResultType.text
        assert legacy.legacy_auto is True
        assert legacy.legacy is True
        assert "legacy_auto" in legacy.legacy_reasons

    def test_conversational_auto_is_text(self):
        legacy = contract.normalize_legacy_contract(
            stored_result_type="auto", input_type="conversation"
        )
        assert legacy.declared_result_type is DeclaredResultType.text
        assert legacy.legacy_auto is False  # conversational auto is expected

    def test_typed_without_data_type_is_text(self):
        legacy = contract.normalize_legacy_contract(
            stored_result_type="typed", input_type="none"
        )
        assert legacy.declared_result_type is DeclaredResultType.text
        assert legacy.typed_without_data_type is True

    def test_legacy_free_text_schema_is_surfaced_read_only(self):
        legacy = contract.normalize_legacy_contract(
            stored_result_type="typed",
            input_type="typed",
            input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
            output_schema={"type": "object", "properties": {"a": {"type": "string"}}},
        )
        assert legacy.source is ContractSource.legacy_schema
        assert legacy.legacy_input_schema is True
        assert legacy.legacy_output_schema is True

    def test_attached_data_type_on_auto_row_is_not_enforced(self):
        legacy = contract.normalize_legacy_contract(
            stored_result_type="auto",
            input_type="none",
            output_data_type_id=str(uuid.uuid4()),
        )
        assert legacy.declared_result_type is DeclaredResultType.text
        assert legacy.attached_data_type_not_enforced is True
        assert legacy.source is ContractSource.none

    def test_adapter_never_rewrites_stored_values(self):
        row = {"output_type": "auto", "input_schema": {"x": 1}}
        before = dict(row)
        contract.normalize_legacy_contract(
            stored_result_type=row["output_type"],
            input_type="none",
            input_schema=row["input_schema"],
        )
        assert row == before


# ── 2.1 — contract invariants ────────────────────────────────────────────────


class TestContractInvariants:
    def _problems(self, **kwargs) -> list[str]:
        defaults = dict(input_type="none", result_type=None)
        defaults.update(kwargs)
        return [p.field for p in contract.assert_contract_invariants(**defaults)]

    @pytest.mark.parametrize(
        "kwargs",
        [
            dict(input_type="none", result_type="text"),
            dict(input_type="none", result_type="typed", output_data_type_id="dt"),
            # text input with a description is saveable
            dict(
                input_type="text",
                result_type="text",
                input_description="provide the booking reference",
            ),
            dict(
                input_type="typed",
                result_type="text",
                input_data_type_id="in",
                input_data_type_exists=True,
                input_data_type_same_tenant=True,
            ),
            dict(
                input_type="typed",
                result_type="typed",
                input_data_type_id="in",
                output_data_type_id="out",
                input_data_type_exists=True,
                input_data_type_same_tenant=True,
                output_data_type_exists=True,
                output_data_type_same_tenant=True,
            ),
            dict(input_type="conversation", result_type="text"),
            dict(input_type="conversation", result_type=None),
        ],
    )
    def test_allowed_combinations(self, kwargs):
        assert self._problems(**kwargs) == []

    @pytest.mark.parametrize(
        ("kwargs", "field"),
        [
            # typed requires an output data type
            (dict(input_type="none", result_type="typed"), "output_data_type_id"),
            # non-typed must not carry a data type
            (
                dict(input_type="none", result_type="text", output_data_type_id="dt"),
                "output_data_type_id",
            ),
            (
                # legacy vocabulary values are retired for new configurations
                dict(input_type="none", result_type="json", output_data_type_id="dt"),
                "output_type",
            ),
            (
                dict(input_type="none", result_type="markdown"),
                "output_type",
            ),
            # text input requires a non-empty description
            (
                dict(input_type="text", result_type="text"),
                "input_description",
            ),
            (
                dict(input_type="text", result_type="text", input_description="   "),
                "input_description",
            ),
            # a text input carries no data type
            (
                dict(
                    input_type="text",
                    result_type="text",
                    input_description="describe",
                    input_data_type_id="in",
                ),
                "input_data_type_id",
            ),
            # auto is retired for new/edited task configurations
            (dict(input_type="none", result_type="auto"), "output_type"),
            # input_type typed requires an input contract
            (
                dict(input_type="typed", result_type="text", input_data_type_exists=None),
                "input_data_type_id",
            ),
            # an input data type requires input_type typed
            (
                dict(
                    input_type="none",
                    result_type="text",
                    input_data_type_id="in",
                    input_data_type_exists=True,
                    input_data_type_same_tenant=True,
                ),
                "input_data_type_id",
            ),
            # conversational agents carry neither contract
            (
                dict(
                    input_type="conversation",
                    result_type="text",
                    output_data_type_id="dt",
                ),
                "output_data_type_id",
            ),
            (
                dict(
                    input_type="conversation",
                    result_type="text",
                    input_data_type_id="dt",
                ),
                "input_data_type_id",
            ),
            # conversational agents have no selectable result type
            (
                dict(input_type="conversation", result_type="typed"),
                "output_type",
            ),
            # missing / foreign references are reference errors
            (
                dict(
                    input_type="none",
                    result_type="typed",
                    output_data_type_id="dt",
                    output_data_type_exists=False,
                ),
                "output_data_type_id",
            ),
            (
                dict(
                    input_type="none",
                    result_type="typed",
                    output_data_type_id="dt",
                    output_data_type_exists=True,
                    output_data_type_same_tenant=False,
                ),
                "output_data_type_id",
            ),
        ],
    )
    def test_rejected_combinations_name_the_field(self, kwargs, field):
        assert self._problems(**kwargs) == [field]

    def test_typed_input_requires_a_data_type(self):
        """input_type='typed' requires an input data type (legacy schemas are
        superseded by the vocabulary simplification migration)."""
        problems = contract.assert_contract_invariants(
            input_type="typed",
            result_type="text",
            input_schema={"type": "object", "properties": {"q": {"type": "string"}}},
        )
        assert [p.field for p in problems] == ["input_data_type_id"]


# ── 2.4 — scriptability classifier ───────────────────────────────────────────


class TestScriptability:
    @pytest.mark.parametrize(
        ("result_type", "expected"),
        [
            ("typed", True),
            ("json", False),
            ("text", False),
            ("markdown", False),
            ("auto", False),
            (None, False),
        ],
    )
    def test_is_scriptable_result_type(self, result_type, expected):
        assert contract.is_scriptable_result_type(result_type) is expected

    def test_classification_ignores_payload_appearance(self):
        # A markdown-looking body declared as typed is classified by the type.
        assert contract.is_scriptable_result_type("typed") is True
        assert contract.is_scriptable_result_type("text") is False

    def test_conversational_is_not_a_boundary(self):
        assert (
            contract.classify_boundary("markdown", input_type="conversation")
            is BoundaryClassification.not_a_boundary
        )
        assert (
            contract.classify_boundary("typed", input_type="conversation")
            is BoundaryClassification.not_a_boundary
        )

    def test_legacy_auto_resolves_before_classification(self):
        assert (
            contract.classify_boundary("auto", input_type="none")
            is BoundaryClassification.semantic
        )
        assert contract.boundaries_allow_fully_scripted(["auto"]) is False

    def test_fully_scripted_requires_every_scriptable_boundary(self):
        assert contract.boundaries_allow_fully_scripted(["typed", "typed"]) is True
        assert contract.boundaries_allow_fully_scripted(["typed", "json"]) is False
        assert contract.boundaries_allow_fully_scripted(["text"]) is False
        assert contract.boundaries_allow_fully_scripted([]) is False

    def test_snapshot_boundary_verdict(self):
        typed_snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=_dt(),
        )
        assert typed_snapshot.output_boundary is BoundaryClassification.scriptable
        assert typed_snapshot.fully_scriptable is True

        text_snapshot = contract.build_contract_snapshot(
            stored_result_type="text", input_type="none"
        )
        assert text_snapshot.output_boundary is BoundaryClassification.semantic
        assert text_snapshot.fully_scriptable is False

        conversation = contract.build_contract_snapshot(
            stored_result_type="auto", input_type="conversation"
        )
        assert conversation.output_boundary is BoundaryClassification.not_a_boundary
        assert conversation.fully_scriptable is False


# ── 2.3 / 2.9 — contract snapshot and definition source ──────────────────────


class TestContractSnapshot:
    def test_no_contracts_yields_no_schema(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="text", input_type="none"
        )
        assert snapshot.declared_result_type is DeclaredResultType.text
        assert snapshot.input_contract.source is ContractSource.none
        assert snapshot.output_contract.source is ContractSource.none
        assert snapshot.input_contract.schema is None
        assert snapshot.output_contract.schema is None
        assert snapshot.schema_prompt is None

    def test_snapshot_is_deterministic(self):
        output_dt = _dt(schema=_data_type_schema())
        first = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=output_dt,
        )
        second = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=output_dt,
        )
        assert first == second
        assert first.as_dict() == second.as_dict()

    def test_one_level_child_expansion_with_list_marker(self):
        child = _dt(
            name="Passenger",
            slug="passenger",
            schema={
                "type": "object",
                "properties": {
                    "full_name": {"type": "string"},
                    "seat": {"type": "string"},
                },
                "required": ["full_name"],
            },
        )
        parent_schema = {
            "type": "object",
            "properties": {
                "booking_ref": {"type": "string"},
                "passengers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "x-parthenon-data-type-id": child["id"],
                    },
                },
            },
            "required": ["booking_ref"],
        }
        parent = _dt(name="Booking", slug="booking", schema=parent_schema)
        snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=parent,
            child_data_types={child["id"]: child},
        )
        passengers = snapshot.output_contract.schema["properties"]["passengers"]
        assert passengers["type"] == "array"
        assert passengers["items"]["type"] == "object"
        assert passengers["items"]["properties"]["full_name"] == {"type": "string"}
        assert passengers["items"]["required"] == ["full_name"]
        assert passengers["items"]["x-parthenon-child-expanded"] is True
        assert "passengers" in snapshot.schema_prompt
        assert "full_name" in snapshot.schema_prompt

    def test_schema_wins_over_guided_fields(self):
        guided_fields = [{"name": "legacy_field", "type": "string", "required": True}]
        canonical_schema = {
            "type": "object",
            "properties": {"canonical_field": {"type": "number"}},
            "required": [],
        }
        snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=_dt(schema=canonical_schema, fields=guided_fields),
        )
        properties = snapshot.output_contract.schema["properties"]
        assert "canonical_field" in properties
        assert "legacy_field" not in properties
        assert snapshot.output_contract.derived_from_fields is False

    def test_pre_change_row_falls_back_to_guided_projection(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=_dt(
                schema=None,
                fields=[{"name": "title", "type": "string", "required": True}],
                schema_version=1,
            ),
        )
        assert snapshot.output_contract.derived_from_fields is True
        assert "title" in snapshot.output_contract.schema["properties"]
        assert snapshot.output_contract.schema_version == 1

    def test_conversational_snapshot_has_no_contracts(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="auto",
            input_type="conversation",
            input_schema={"type": "object"},
            output_schema={"type": "object"},
        )
        assert snapshot.declared_result_type is DeclaredResultType.text
        assert snapshot.input_contract.source is ContractSource.none
        assert snapshot.output_contract.source is ContractSource.none

    def test_legacy_output_schema_is_read_only_and_not_enforced(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="auto",
            input_type="none",
            output_schema={"type": "object", "properties": {"x": {"type": "string"}}},
        )
        assert snapshot.output_contract.source is ContractSource.legacy_schema
        assert snapshot.output_contract.enforced is False
        assert snapshot.declared_result_type is DeclaredResultType.text

    def test_typed_snapshot_exposes_identity_and_version(self):
        output_dt = _dt(
            name="Booking",
            slug="booking",
            schema=_data_type_schema(),
            schema_version=2,
        )
        snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=output_dt,
        )
        assert snapshot.output_contract.data_type_id == output_dt["id"]
        assert snapshot.output_contract.data_type_slug == "booking"
        assert snapshot.output_contract.data_type_name == "Booking"
        assert snapshot.output_contract.schema_version == 2
        assert snapshot.output_contract.enforced is True
        # No secrets in the snapshot.
        flattened = repr(snapshot.as_dict()).lower()
        for forbidden in ("token", "credential", "password", "secret"):
            assert forbidden not in flattened

    def test_resolve_contract_reads_agent_configuration(self):
        class Row:
            output_type = "json"
            input_type = "none"
            input_schema = None
            output_schema = None
            input_data_type = None
            output_data_type = None

        snapshot = contract.resolve_contract(Row())
        # legacy json rows read as text under the simplified vocabulary
        assert snapshot.declared_result_type is DeclaredResultType.text


# ── 2.5 — envelope build / normalise / validate ──────────────────────────────


PRODUCER = {
    "path": "llm",
    "agent_type_id": str(uuid.uuid4()),
    "session_id": str(uuid.uuid4()),
}
DATA_TYPE_ID = str(uuid.uuid4())


def _envelope(**overrides: Any) -> dict[str, Any]:
    payload = {
        "envelope_version": "agent-result/1",
        "status": "completed",
        "result_type": "text",
        "result": "hello",
        "validation_status": "not_applicable",
        "contract": {"source": "none"},
        "producer": PRODUCER,
    }
    payload.update(overrides)
    return payload


class TestResultEnvelope:
    def test_enums_match_the_field_dictionary(self):
        assert [s.value for s in EnvelopeStatus] == [
            "queued",
            "running",
            "waiting_for_human",
            "completed",
            "failed",
            "terminated",
        ]

    def test_build_text_envelope(self):
        envelope = contract.build_result_envelope(
            status="completed",
            result_type="text",
            result="done",
            producer=PRODUCER,
        )
        assert isinstance(envelope, ResultEnvelope)
        assert envelope.result == "done"
        assert envelope.validation_status.value == "not_applicable"
        assert envelope.contract.source is ContractSource.none

    def test_build_typed_envelope_requires_contract(self):
        with pytest.raises(contract.EnvelopeValidationError) as excinfo:
            contract.build_result_envelope(
                status="completed",
                result_type="typed",
                result={"a": 1},
                producer=PRODUCER,
            )
        assert any(
            field == "contract.data_type_id" for field, _ in excinfo.value.problems
        )

    def test_build_typed_envelope_from_snapshot(self):
        output_dt = _dt(schema=_data_type_schema())
        snapshot = contract.build_contract_snapshot(
            stored_result_type="typed",
            input_type="none",
            output_data_type=output_dt,
        )
        envelope = contract.build_result_envelope(
            status="completed",
            result_type="typed",
            result={"booking_ref": "ABC"},
            validation_status="valid",
            snapshot=snapshot,
            producer=PRODUCER,
        )
        assert envelope.result_type is DeclaredResultType.typed
        assert str(envelope.contract.data_type_id) == output_dt["id"]
        assert envelope.contract.schema_version == 2

    def test_non_typed_must_not_carry_data_type(self):
        with pytest.raises(contract.EnvelopeValidationError):
            contract.validate_envelope(
                _envelope(
                    contract={
                        "source": "data_type",
                        "data_type_id": DATA_TYPE_ID,
                    }
                )
            )

    def test_no_contract_requires_not_applicable(self):
        with pytest.raises(contract.EnvelopeValidationError):
            contract.validate_envelope(_envelope(validation_status="valid"))

    def test_failed_result_carries_no_result_and_requires_error(self):
        with pytest.raises(contract.EnvelopeValidationError) as excinfo:
            contract.validate_envelope(
                _envelope(status="failed", result="oops", error=None)
            )
        fields = {field for field, _ in excinfo.value.problems}
        assert "result" in fields
        assert "error" in fields

        failed = contract.build_result_envelope(
            status="failed",
            result_type="text",
            result=None,
            producer=PRODUCER,
            error={"message": "provider failed", "category": "provider_error"},
        )
        assert failed.result is None
        assert isinstance(failed.error, EnvelopeError)

    def test_business_field_at_envelope_level_is_rejected(self):
        with pytest.raises(contract.EnvelopeValidationError) as excinfo:
            contract.validate_envelope(_envelope(customer_name="Ada"))
        assert any(
            "customer_name" in field for field, _ in excinfo.value.problems
        )

    def test_validation_error_requires_raw_payload(self):
        with pytest.raises(contract.EnvelopeValidationError):
            contract.validate_envelope(
                _envelope(
                    result_type="typed",
                    result={"a": 1},
                    validation_status="validation_error",
                    contract={"source": "data_type", "data_type_id": DATA_TYPE_ID},
                )
            )

    def test_normalize_legacy_output_type_shape(self):
        envelope = contract.normalize_result_envelope(
            {
                "result": {"booking_ref": "ABC"},
                "__output_type": "typed",
                "contract": {"source": "data_type", "data_type_id": DATA_TYPE_ID},
                "validation_status": "valid",
            },
            producer=PRODUCER,
        )
        assert envelope.result == {"booking_ref": "ABC"}
        assert envelope.result_type is DeclaredResultType.typed
        assert envelope.status is EnvelopeStatus.completed

    def test_normalize_bare_payload_uses_snapshot_declared_type(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="markdown", input_type="none"
        )
        envelope = contract.normalize_result_envelope(
            {"answer": "hi"}, snapshot=snapshot, producer=PRODUCER
        )
        assert envelope.result_type is DeclaredResultType.text
        assert envelope.result == '{"answer": "hi"}'

    def test_normalise_legacy_auto_reads_as_text(self):
        envelope = contract.normalize_result_envelope(
            {"result": "body", "output_type": "auto"}, producer=PRODUCER
        )
        assert envelope.result_type is DeclaredResultType.text

    def test_build_envelope_from_legacy_auto_snapshot_is_unenforced_text(self):
        snapshot = contract.build_contract_snapshot(
            stored_result_type="auto",
            input_type="none",
            output_data_type=_dt(schema=_data_type_schema()),
        )
        envelope = contract.build_result_envelope(
            status="completed",
            result_type=snapshot.declared_result_type,
            result="body",
            snapshot=snapshot,
            producer=PRODUCER,
        )
        assert envelope.result_type is DeclaredResultType.text
        assert envelope.contract.data_type_id is None
        assert envelope.validation_status.value == "not_applicable"
        assert envelope.result == "body"

    def test_producer_is_required(self):
        with pytest.raises(contract.EnvelopeValidationError):
            contract.validate_envelope(_envelope(producer=None))

    def test_build_failed_envelope_is_valid(self):
        envelope = contract.build_result_envelope(
            status="terminated",
            result_type="markdown",
            producer=EnvelopeProducer(path="llm", agent_type_id=uuid.uuid4()),
            error={
                "message": "operator terminated",
                "category": "terminated",
                "stop_reason": "operator_terminated",
            },
        )
        assert envelope.error.stop_reason == "operator_terminated"


# ── 2.6 / 2.7 / 2.8 — REST write and read paths ──────────────────────────────


def _bypass_auth():
    from unittest.mock import patch

    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "test-admin", "roles": ["admin"]}
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


def _allow():
    def override():
        return {"sub": "test-admin", "roles": ["admin"], "permissions": ["*::*"]}

    return override


@pytest_asyncio.fixture
async def client(test_engine):
    app = create_app()
    for resource in (RT_AGENT, RT_AGENT_SKILLS, RT_AGENT_DATA_TYPES):
        for action in ("read", "create", "update", "delete", "manage"):
            app.dependency_overrides[require_permission(resource, action)] = _allow()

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
        ) as http_client:
            yield http_client


async def _bindables(client: AsyncClient) -> tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    skill = await client.post(
        "/api/v1/skills", json={"name": f"contract-skill-{suffix}", "tool_ids": []}
    )
    assert skill.status_code == 201, skill.text
    skill_id = skill.json()["id"]
    role = await client.post(
        "/api/v1/agents/roles",
        json={"name": f"contract-role-{suffix}", "skill_ids": [skill_id], "sop_ids": []},
    )
    assert role.status_code == 201, role.text
    return skill_id, role.json()["id"]


async def _data_type(client: AsyncClient, *, label: str = "booking") -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/data-types",
        json={
            "name": f"{label}-{suffix}",
            "slug": f"{label}-{suffix}",
            "description": "contract test",
            "fields": [{"name": "booking_ref", "type": "string", "required": True}],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_agent(
    client: AsyncClient,
    *,
    skill_id: str,
    role_id: str,
    suffix: str,
    **overrides: Any,
) -> Any:
    payload = {
        "name": f"contract-agent-{suffix}",
        "role_id": role_id,
        "skill_bindings": [{"skill_id": skill_id, "order": 1}],
    }
    payload.update(overrides)
    return await client.post("/api/v1/agents/types", json=payload)


def _problem_fields(response) -> set[str]:
    detail = response.json().get("detail", {})
    return {problem["field"] for problem in detail.get("problems", [])}


@pytest.mark.asyncio
class TestRestWritePath:
    async def test_create_defaults_to_text_not_auto(self, client):
        skill_id, role_id = await _bindables(client)
        resp = await _create_agent(
            client, skill_id=skill_id, role_id=role_id, suffix=uuid.uuid4().hex[:8]
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["output_type"] == "text"
        assert body["declared_result_type"] == "text"
        assert body["legacy_auto"] is False

    async def test_create_rejects_auto(self, client):
        skill_id, role_id = await _bindables(client)
        resp = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="auto",
        )
        assert resp.status_code == 422, resp.text
        assert "output_type" in _problem_fields(resp)

    async def test_create_rejects_typed_without_data_type(self, client):
        skill_id, role_id = await _bindables(client)
        resp = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="typed",
        )
        assert resp.status_code == 422, resp.text
        assert "output_data_type_id" in _problem_fields(resp)

    async def test_create_rejects_data_type_on_non_typed(self, client):
        skill_id, role_id = await _bindables(client)
        data_type = await _data_type(client)
        resp = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="text",
            output_data_type_id=data_type["id"],
        )
        assert resp.status_code == 422, resp.text
        assert "output_data_type_id" in _problem_fields(resp)

    async def test_create_rejects_unknown_and_foreign_data_types(self, client, db_session):
        skill_id, role_id = await _bindables(client)
        missing = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="typed",
            output_data_type_id=str(uuid.uuid4()),
        )
        assert missing.status_code == 422, missing.text
        assert "output_data_type_id" in _problem_fields(missing)

        foreign = await _data_type(client)
        row = (
            await db_session.execute(
                select(AgentDataType).where(
                    AgentDataType.id == uuid.UUID(foreign["id"])
                )
            )
        ).scalar_one()
        row.tenant_id = TENANT_B
        await db_session.flush()

        cross = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="typed",
            output_data_type_id=foreign["id"],
        )
        assert cross.status_code == 422, cross.text
        assert "output_data_type_id" in _problem_fields(cross)

    async def test_typed_agent_round_trips_declared_type_and_contracts(self, client):
        skill_id, role_id = await _bindables(client)
        input_dt = await _data_type(client, label="input")
        output_dt = await _data_type(client, label="output")
        resp = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            input_type="typed",
            input_data_type_id=input_dt["id"],
            output_type="typed",
            output_data_type_id=output_dt["id"],
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["declared_result_type"] == "typed"
        assert body["input_data_type_name"] == input_dt["name"]
        assert body["output_data_type_name"] == output_dt["name"]
        assert body["is_conversational"] is False
        assert body["legacy_contract"] is False

    async def test_conversational_create_forces_text(self, client):
        skill_id, role_id = await _bindables(client)
        resp = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            input_type="conversation",
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["output_type"] == "text"
        assert body["declared_result_type"] == "text"
        assert body["is_conversational"] is True

    async def test_conversational_create_rejects_result_type_and_data_types(self, client):
        skill_id, role_id = await _bindables(client)
        data_type = await _data_type(client)

        for overrides, field in (
            ({"input_type": "conversation", "output_type": "typed"}, "output_type"),
            ({"input_type": "conversation", "output_type": "json"}, "output_type"),
            (
                {
                    "input_type": "conversation",
                    "output_data_type_id": data_type["id"],
                },
                "output_data_type_id",
            ),
            (
                {
                    "input_type": "conversation",
                    "input_data_type_id": data_type["id"],
                },
                "input_data_type_id",
            ),
        ):
            resp = await _create_agent(
                client,
                skill_id=skill_id,
                role_id=role_id,
                suffix=uuid.uuid4().hex[:8],
                **overrides,
            )
            assert resp.status_code == 422, (overrides, resp.text)
            assert field in _problem_fields(resp)

    async def test_update_legacy_auto_row_stays_editable_for_unrelated_fields(
        self, client, db_session
    ):
        skill_id, role_id = await _bindables(client)
        created = await _create_agent(
            client, skill_id=skill_id, role_id=role_id, suffix=uuid.uuid4().hex[:8]
        )
        assert created.status_code == 201, created.text
        agent_type_id = uuid.UUID(created.json()["id"])

        row = await db_session.get(AgentType, agent_type_id)
        row.output_type = AgentOutputType.auto
        await db_session.flush()

        unrelated = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"guardrail_max_iterations": 12},
        )
        assert unrelated.status_code == 200, unrelated.text
        assert unrelated.json()["output_type"] == "auto"
        assert unrelated.json()["declared_result_type"] == "text"
        assert unrelated.json()["legacy_auto"] is True

        # Contract edits require choosing an explicit value.
        blocked = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"output_type": "auto"},
        )
        assert blocked.status_code == 422, blocked.text
        assert "output_type" in _problem_fields(blocked)

        chosen = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"output_type": "text"},
        )
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["declared_result_type"] == "text"

    async def test_read_never_rewrites_stored_legacy_values(self, client, db_session):
        skill_id, role_id = await _bindables(client)
        created = await _create_agent(
            client, skill_id=skill_id, role_id=role_id, suffix=uuid.uuid4().hex[:8]
        )
        agent_type_id = uuid.UUID(created.json()["id"])
        row = await db_session.get(AgentType, agent_type_id)
        row.output_type = AgentOutputType.auto
        row.output_schema = {"type": "object", "properties": {"a": {"type": "string"}}}
        await db_session.flush()

        read = await client.get(f"/api/v1/agents/types/{agent_type_id}")
        assert read.status_code == 200, read.text
        body = read.json()
        assert body["output_type"] == "auto"  # stored value untouched
        assert body["declared_result_type"] == "text"
        assert body["legacy_auto"] is True
        assert body["legacy_output_schema"] is True

        await db_session.refresh(row)
        assert row.output_type == AgentOutputType.auto

    async def test_update_typed_agent_clears_data_type_when_leaving_typed(self, client):
        skill_id, role_id = await _bindables(client)
        output_dt = await _data_type(client)
        created = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="typed",
            output_data_type_id=output_dt["id"],
        )
        assert created.status_code == 201, created.text
        agent_type_id = created.json()["id"]

        rejected = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"output_type": "text"},
        )
        assert rejected.status_code == 422, rejected.text
        assert "output_data_type_id" in _problem_fields(rejected)

        cleared = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"output_type": "text", "output_data_type_id": None},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["output_type"] == "text"
        assert cleared.json()["output_data_type_id"] is None

    async def test_converting_task_agent_to_conversation_clears_contract(self, client):
        skill_id, role_id = await _bindables(client)
        output_dt = await _data_type(client)
        created = await _create_agent(
            client,
            skill_id=skill_id,
            role_id=role_id,
            suffix=uuid.uuid4().hex[:8],
            output_type="typed",
            output_data_type_id=output_dt["id"],
        )
        assert created.status_code == 201, created.text
        agent_type_id = created.json()["id"]

        converted = await client.put(
            f"/api/v1/agents/types/{agent_type_id}",
            json={"input_type": "conversation"},
        )
        assert converted.status_code == 200, converted.text
        body = converted.json()
        assert body["output_type"] == "text"
        assert body["output_data_type_id"] is None
        assert body["declared_result_type"] == "text"


# ── 2.6 — management/assistant path shares the invariants ────────────────────


class TestManagementPathInvariants:
    def test_auto_is_rejected_with_structured_problem(self):
        with pytest.raises(ManagementValidationError) as excinfo:
            management_tools._validate_agent_contract(
                input_type=AgentInputType.none, result_type=AgentOutputType.auto
            )
        assert excinfo.value.first.field == "output_type"

    def test_typed_without_data_type_is_rejected(self):
        with pytest.raises(ManagementValidationError) as excinfo:
            management_tools._validate_agent_contract(
                input_type=AgentInputType.none, result_type=AgentOutputType.typed
            )
        assert excinfo.value.first.field == "output_data_type_id"

    def test_conversational_conflict_path_uses_shared_invariants(self):
        with pytest.raises(ManagementValidationError) as excinfo:
            management_tools._validate_conversational_output_conflict(
                AgentInputType.conversation, "data-type-id"
            )
        assert excinfo.value.first.field == "output_data_type_id"

    def test_valid_typed_configuration_passes(self):
        management_tools._validate_agent_contract(
            input_type=AgentInputType.none,
            result_type=AgentOutputType.typed,
            output_data_type_id="data-type-id",
        )

    def test_text_input_without_description_is_rejected(self):
        with pytest.raises(ManagementValidationError) as excinfo:
            management_tools._validate_agent_contract(
                input_type="text", result_type=AgentOutputType.text
            )
        assert excinfo.value.first.field == "input_description"

    def test_text_input_with_description_passes(self):
        management_tools._validate_agent_contract(
            input_type="text",
            result_type=AgentOutputType.text,
            input_description="provide the ticket id",
        )

    def test_serializer_exposes_declared_type_and_legacy_markers(self):
        class Row:
            id = uuid.uuid4()
            name = "legacy-agent"
            description = None
            identity_id = None
            role_id = None
            model_id = None
            system_instruction = None
            input_type = AgentInputType.none
            output_type = AgentOutputType.auto
            input_schema = None
            output_schema = {"type": "object", "properties": {"a": {"type": "string"}}}
            output_data_type_id = None
            input_data_type_id = None
            guardrail_max_iterations = 10
            guardrail_max_delegation_depth = 3
            guardrail_max_delegated_steps = 20
            guardrail_execution_timeout_seconds = 300
            guardrail_token_budget = None
            guardrail_token_enforcement_mode = "observe"
            guardrail_token_fallback_mode = "observe_and_log"
            guardrail_conversational_token_visibility_mode = "enabled"
            guardrail_conversational_continuation_policy = "allow"
            is_active = True
            is_system = False
            # Relationship attributes exist but are "unloaded" for inspection.
            input_data_type = None
            output_data_type = None

        record = management_tools._serialize_agent_type(Row())
        assert record["declared_result_type"] == "text"
        assert record["legacy_auto"] is True
        assert record["legacy_output_schema"] is True
        assert record["legacy_contract"] is True
