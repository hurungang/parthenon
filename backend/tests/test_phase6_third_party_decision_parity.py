"""Phase 6 tests — third-party and decision-tool parity.

Covers tasks 6.1–6.7 of ``unified-agent-io-contract``:

* 6.1 — input contract exposure on the client validate/config surface;
* 6.2 — typed submissions validated against the input contract before
  enqueue (field-level rejection, no session row; valid input enqueues);
* 6.3 — envelope-shaped client session-poll responses (typed → JSON,
  text → text, in-flight → nulls);
* 6.4 — decision-tool input schema resolved from the canonical definition
  (list-of-child expanded; simple data types unaffected);
* 6.5 — decision-tool selection stays read-only over the registry (no
  inline schema, cross-tenant reference rejected);
* 6.6 — assistant-managed data types accept the canonical definition with
  child references at write parity, correctable field-level errors, and no
  delete verb.
"""
from __future__ import annotations

import hashlib
import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_service_certificate
from app.core.tenant_context import TenantContext
from app.core.tenant_signature import build_tenant_signature_headers
from app.db.models.agent_client import AgentClient, AgentClientKeyType
from app.db.models.agents import (
    AgentInputType,
    AgentJob,
    AgentJobStatus,
    AgentOutputType,
    AgentResultValidationStatus,
    AgentType,
)
from app.db.models.decision_tools import DecisionTool
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.main import create_app
from app.schemas.decision_tools import DecisionToolCreate
from app.services.agents import input_contract_validation as icv
from app.services.agents.io_contract import build_result_envelope
from app.services.agents.management_payload import ManagementValidationError
from app.services.agents.system_tool_registry import SystemToolRegistry
from app.services.data_types.service import DataTypeService
from app.services.system_one.decision_tool_service import (
    DecisionToolService,
    DecisionToolValidationError,
    build_input_schema,
)


# ── fixtures / helpers ───────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def tenant(test_engine) -> Tenant:
    """A committed tenant visible to every session in the module."""
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        tenant = Tenant(
            name=f"p6-{uuid.uuid4().hex[:8]}", slug=f"p6-{uuid.uuid4().hex[:8]}"
        )
        session.add(tenant)
        await session.commit()
        return tenant


def _local_session(test_engine) -> async_sessionmaker:
    return async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )


async def _mk_data_type(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    name: str,
    fields: list[dict[str, Any]] | None = None,
    schema: dict[str, Any] | None = None,
) -> Any:
    service = DataTypeService()
    result = await service.create(
        db,
        name=name,
        slug=name,
        description=None,
        fields=fields,
        schema=schema,
        tenant_id=tenant_id,
    )
    await db.flush()
    return result.data_type


def _app_with_overrides(test_engine, *, commit: bool = True):
    """App with the internal service-certificate check bypassed and the DB
    overridden to the test engine."""
    app = create_app()

    async def allow_cert():
        return {"cert_type": "service", "service_name": "communication-hub"}

    app.dependency_overrides[require_service_certificate] = allow_cert

    SessionLocal = _local_session(test_engine)

    async def override_db():
        async with SessionLocal() as session:
            yield session
            if commit:
                await session.commit()

    app.dependency_overrides[get_db] = override_db
    return app


def _tenant_headers(tenant: Tenant) -> dict[str, str]:
    return build_tenant_signature_headers(
        TenantContext(
            tenant_id=tenant.id,
            slug=tenant.slug,
            name=tenant.name,
            is_system_tenant=False,
        )
    )


# ── 6.1 — input contract exposure ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_input_contract_exposed_on_client_validate(db_session, tenant):
    """A client with a contracted agent type receives the resolved input
    contract (schema, slug, enforcement) without any management call."""
    from app.api.v1.internal.agent_client_validation import validate_client_internal
    from app.schemas.agent_client import ClientValidateRequest

    dt = await _mk_data_type(
        db_session,
        tenant.id,
        f"lead-{uuid.uuid4().hex[:6]}",
        fields=[
            {"name": "title", "type": "string", "required": True},
            {"name": "score", "type": "number", "required": False},
        ],
    )
    agent_type = AgentType(
        name=f"at-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        input_type=AgentInputType.typed,
        input_data_type_id=dt.id,
        output_type=AgentOutputType.text,
    )
    db_session.add(agent_type)
    await db_session.flush()

    raw_key = "phn_cl_pk_testcredential"
    client = AgentClient(
        tenant_id=tenant.id,
        name="acme-p61",
        slug="acme-p61",
        agent_type_id=agent_type.id,
        key_type=AgentClientKeyType.publishable,
        key_hash=hashlib.sha256(raw_key.encode()).hexdigest(),
        key_prefix="phn_cl_pk",
    )
    db_session.add(client)
    await db_session.flush()

    response = await validate_client_internal(
        ClientValidateRequest(key_hash=client.key_hash), db_session
    )
    assert response.valid is True
    assert response.input_contract is not None
    contract = response.input_contract
    assert contract["source"] == "data_type"
    assert contract["enforced"] is True
    assert contract["data_type_slug"] == dt.slug
    schema = contract["schema"]
    assert schema["properties"]["title"]["type"] == "string"
    assert schema["properties"]["score"]["type"] == "number"


@pytest.mark.asyncio
async def test_no_input_contract_reports_clearly(db_session, tenant):
    """An agent type without an input contract reports that clearly (None)."""
    from app.api.v1.internal.agent_client_validation import validate_client_internal
    from app.schemas.agent_client import ClientValidateRequest

    agent_type = AgentType(
        name=f"at-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        input_type=AgentInputType.typed,
        output_type=AgentOutputType.text,
    )
    db_session.add(agent_type)
    await db_session.flush()

    client = AgentClient(
        tenant_id=tenant.id,
        name="acme-p61b",
        slug="acme-p61b",
        agent_type_id=agent_type.id,
        key_type=AgentClientKeyType.secret,
        key_hash=hashlib.sha256(b"another-credential").hexdigest(),
        key_prefix="phn_cl_sk",
    )
    db_session.add(client)
    await db_session.flush()

    response = await validate_client_internal(
        ClientValidateRequest(key_hash=client.key_hash), db_session
    )
    assert response.input_contract is None


@pytest.mark.asyncio
async def test_integrate_config_relays_input_contract_verbatim():
    """The CH /integrate/config surface relays the resolved contract without
    interpreting it (CH gains no contract logic)."""
    from app.communication_hub.api.integration_gateway import get_config

    contract = {"source": "data_type", "schema": {"type": "object"}, "enforced": True}
    ctx = {
        "client_id": "c-1",
        "client_name": "acme",
        "agent_type_id": "a-1",
        "agent_type_name": "Extract",
        "agent_type_input_type": "data",
        "input_contract": contract,
        "key_type": "secret",
        "tenant_slug": "acme",
        "tenant_name": "Acme",
        "white_label_theme": None,
    }
    config = await get_config(request=None, ctx=ctx)
    assert config["input_contract"] == contract


# ── 6.2 — validate typed submissions before enqueue ──────────────────────────


@pytest.mark.asyncio
async def test_invalid_typed_submit_rejected_field_level(db_session, tenant):
    """An invalid typed input is rejected with field-level errors and no
    session row is created."""
    dt = await _mk_data_type(
        db_session,
        tenant.id,
        f"ticket-{uuid.uuid4().hex[:6]}",
        fields=[
            {"name": "title", "type": "string", "required": True},
            {
                "name": "priority",
                "type": "enum",
                "required": True,
                "enum_values": [{"value": "low"}, {"value": "high"}],
            },
        ],
    )
    agent_type = AgentType(
        name=f"at-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        input_type=AgentInputType.typed,
        input_data_type_id=dt.id,
        output_type=AgentOutputType.text,
    )
    db_session.add(agent_type)
    await db_session.flush()

    before = (
        await db_session.execute(select(func.count()).select_from(AgentJob))
    ).scalar_one()

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await icv.validate_input_against_contract(
            db_session,
            agent_type,
            {"priority": "urgent"},  # title missing; priority not an allowed value
            tenant_id=tenant.id,
            error_code="invalid_client_input",
        )
    detail = excinfo.value.detail
    assert excinfo.value.status_code == 422
    assert detail["error"] == "invalid_client_input"
    fields = {f["field"] for f in detail["fields"]}
    assert fields == {"title", "priority"}

    after = (
        await db_session.execute(select(func.count()).select_from(AgentJob))
    ).scalar_one()
    assert after == before  # no session row created on rejection


@pytest.mark.asyncio
async def test_valid_typed_input_passes(db_session, tenant):
    dt = await _mk_data_type(
        db_session,
        tenant.id,
        f"ticket-{uuid.uuid4().hex[:6]}",
        fields=[{"name": "title", "type": "string", "required": True}],
    )
    agent_type = AgentType(
        name=f"at-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        input_type=AgentInputType.typed,
        input_data_type_id=dt.id,
        output_type=AgentOutputType.text,
    )
    db_session.add(agent_type)
    await db_session.flush()

    snapshot = await icv.validate_input_against_contract(
        db_session,
        agent_type,
        {"title": "Hello"},
        tenant_id=tenant.id,
    )
    assert snapshot.input_contract.enforced is True


@pytest.mark.asyncio
async def test_agent_without_input_contract_accepts_payloads(db_session, tenant):
    """Agents without an enforced input contract keep accepting today's
    payloads (legacy free-text schema stays non-enforcing)."""
    agent_type = AgentType(
        name=f"at-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        input_type=AgentInputType.typed,
        input_schema={"type": "object", "properties": {"anything": {}}},
        output_type=AgentOutputType.text,
    )
    db_session.add(agent_type)
    await db_session.flush()

    snapshot = await icv.validate_input_against_contract(
        db_session, agent_type, {"anything": "goes"}, tenant_id=tenant.id
    )
    assert snapshot.input_contract.enforced is False


@pytest.mark.asyncio
async def test_invoke_endpoint_rejects_invalid_input_before_enqueue(
    test_engine, tenant, monkeypatch
):
    """Endpoint level: invalid submit → 422, no AgentJob row, and the
    Communication Hub trigger is never reached (validation happens before
    enqueue)."""
    from app.services.control_center import comm_hub_client

    async def fail_trigger(self, **kwargs):  # pragma: no cover — must not run
        raise AssertionError("hub trigger must not be reached on invalid input")

    monkeypatch.setattr(
        comm_hub_client.CommunicationHubClient, "trigger_execution", fail_trigger
    )

    SessionLocal = _local_session(test_engine)
    async with SessionLocal() as db:
        dt = await _mk_data_type(
            db,
            tenant.id,
            f"ticket-{uuid.uuid4().hex[:6]}",
            fields=[{"name": "title", "type": "string", "required": True}],
        )
        agent_type = AgentType(
            name=f"at-{uuid.uuid4().hex[:6]}",
            tenant_id=tenant.id,
            input_type=AgentInputType.typed,
            input_data_type_id=dt.id,
            output_type=AgentOutputType.text,
        )
        db.add(agent_type)
        await db.commit()
        agent_type_id = agent_type.id
        before = (
            await db.execute(select(func.count()).select_from(AgentJob))
        ).scalar_one()

    app = _app_with_overrides(test_engine)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/v1/internal/clients/invoke",
            json={
                "agent_type_id": str(agent_type_id),
                "input_data": {"title": None},
            },
            headers=_tenant_headers(tenant),
        )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == "invalid_client_input"
    assert {f["field"] for f in detail["fields"]} == {"title"}

    async with SessionLocal() as db:
        after = (
            await db.execute(select(func.count()).select_from(AgentJob))
        ).scalar_one()
    assert after == before  # no session row created on rejection


@pytest.mark.asyncio
async def test_invoke_endpoint_valid_input_enqueues(test_engine, tenant, monkeypatch):
    """Endpoint level: valid submit enqueues an AgentJob (hub trigger mocked)."""
    from app.services.control_center import comm_hub_client

    async def fake_trigger(self, **kwargs):
        return {"status": "queued"}

    monkeypatch.setattr(
        comm_hub_client.CommunicationHubClient, "trigger_execution", fake_trigger
    )

    SessionLocal = _local_session(test_engine)
    async with SessionLocal() as db:
        dt = await _mk_data_type(
            db,
            tenant.id,
            f"ticket-{uuid.uuid4().hex[:6]}",
            fields=[{"name": "title", "type": "string", "required": True}],
        )
        agent_type = AgentType(
            name=f"at-{uuid.uuid4().hex[:6]}",
            tenant_id=tenant.id,
            input_type=AgentInputType.typed,
            input_data_type_id=dt.id,
            output_type=AgentOutputType.text,
        )
        db.add(agent_type)
        await db.commit()
        agent_type_id = agent_type.id

    app = _app_with_overrides(test_engine)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/v1/internal/clients/invoke",
            json={
                "agent_type_id": str(agent_type_id),
                "input_data": {"title": "Hello"},
            },
            headers=_tenant_headers(tenant),
        )
    assert resp.status_code == 200, resp.text
    session_id = resp.json()["session_id"]

    async with SessionLocal() as db:
        job = await db.get(AgentJob, uuid.UUID(session_id))
        assert job is not None
        assert job.status == AgentJobStatus.queued


# ── 6.3 — envelope-shaped poll responses ─────────────────────────────────────


@pytest.mark.asyncio
async def test_poll_typed_result_is_json(test_engine, tenant):
    SessionLocal = _local_session(test_engine)
    async with SessionLocal() as db:
        agent_type = AgentType(
            name=f"at-{uuid.uuid4().hex[:6]}",
            tenant_id=tenant.id,
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.typed,
        )
        db.add(agent_type)
        await db.flush()
        envelope = build_result_envelope(
            status="completed",
            result_type="typed",
            result={"answer": 42, "confidence": 0.9},
            contract={"data_type_id": str(agent_type.id), "data_type_slug": "report"},
            producer={"path": "llm", "agent_type_id": str(agent_type.id)},
        )
        job = AgentJob(
            tenant_id=tenant.id,
            agent_type_id=agent_type.id,
            input_data={"q": 1},
            status=AgentJobStatus.completed,
            output_data=envelope.model_dump(mode="json"),
            result_type=AgentOutputType.typed,
            result_validation_status=AgentResultValidationStatus.valid,
        )
        db.add(job)
        await db.commit()
        job_id = job.id

    app = _app_with_overrides(test_engine, commit=False)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(f"/api/v1/internal/clients/session/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "completed"
    assert body["result_type"] == "typed"
    assert body["result"] == {"answer": 42, "confidence": 0.9}
    assert body["validation_status"] == "valid"


@pytest.mark.asyncio
async def test_poll_text_result_is_text(test_engine, tenant):
    SessionLocal = _local_session(test_engine)
    async with SessionLocal() as db:
        agent_type = AgentType(
            name=f"at-{uuid.uuid4().hex[:6]}",
            tenant_id=tenant.id,
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.text,
        )
        db.add(agent_type)
        await db.flush()
        # Legacy runtime outcome shape — resolves through the read adapter.
        job = AgentJob(
            tenant_id=tenant.id,
            agent_type_id=agent_type.id,
            input_data={"q": 1},
            status=AgentJobStatus.completed,
            output_data={"result": "plain text answer"},
        )
        db.add(job)
        await db.commit()
        job_id = job.id

    app = _app_with_overrides(test_engine, commit=False)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(f"/api/v1/internal/clients/session/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "completed"
    assert body["result_type"] == "text"
    assert body["result"] == "plain text answer"
    assert body["validation_status"] == "not_applicable"


@pytest.mark.asyncio
async def test_poll_in_flight_session_has_null_result_facts(test_engine, tenant):
    SessionLocal = _local_session(test_engine)
    async with SessionLocal() as db:
        agent_type = AgentType(
            name=f"at-{uuid.uuid4().hex[:6]}",
            tenant_id=tenant.id,
            input_type=AgentInputType.typed,
            output_type=AgentOutputType.typed,
        )
        db.add(agent_type)
        await db.flush()
        job = AgentJob(
            tenant_id=tenant.id,
            agent_type_id=agent_type.id,
            input_data={"q": 1},
            status=AgentJobStatus.running,
        )
        db.add(job)
        await db.commit()
        job_id = job.id

    app = _app_with_overrides(test_engine, commit=False)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(f"/api/v1/internal/clients/session/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "running"
    assert body["result_type"] is None
    assert body["result"] is None
    assert body["validation_status"] is None


# ── 6.4 — decision-tool schema resolution from canonical definitions ─────────


@pytest.mark.asyncio
async def test_decision_tool_schema_expands_list_of_child(db_session, tenant):
    child = await _mk_data_type(
        db_session,
        tenant.id,
        f"passenger-{uuid.uuid4().hex[:6]}",
        fields=[
            {"name": "name", "type": "string", "required": True},
            {"name": "age", "type": "number", "required": False},
        ],
    )
    parent = await _mk_data_type(
        db_session,
        tenant.id,
        f"trip-{uuid.uuid4().hex[:6]}",
        fields=[
            {"name": "destination", "type": "string", "required": True},
            {
                "name": "passengers",
                "type": "child",
                "child_data_type_id": str(child.id),
                "is_list": True,
                "required": True,
            },
        ],
    )
    tool = DecisionTool(
        tenant_id=tenant.id,
        name=f"gate-{uuid.uuid4().hex[:6]}",
        input_data_type_id=parent.id,
        output_data_type_id=child.id,
        input_data_type=parent,
        output_data_type=child,
    )
    db_session.add(tool)
    await db_session.flush()

    schema = await build_input_schema(db_session, tool)
    assert schema is not None
    passengers = schema["properties"]["passengers"]
    assert passengers["type"] == "array"
    assert passengers["items"]["type"] == "object"
    # One-level expansion: the child's resolved properties are inlined.
    assert passengers["items"]["properties"]["name"]["type"] == "string"
    assert passengers["items"]["properties"]["age"]["type"] == "number"
    assert passengers["items"].get("x-parthenon-child-expanded") is True
    assert schema["properties"]["destination"]["type"] == "string"


@pytest.mark.asyncio
async def test_decision_tool_schema_simple_data_type_unchanged(db_session, tenant):
    dt = await _mk_data_type(
        db_session,
        tenant.id,
        f"simple-{uuid.uuid4().hex[:6]}",
        fields=[
            {"name": "title", "type": "string", "required": True},
            {"name": "count", "type": "number", "required": False},
        ],
    )
    tool = DecisionTool(
        tenant_id=tenant.id,
        name=f"gate-{uuid.uuid4().hex[:6]}",
        input_data_type_id=dt.id,
        output_data_type_id=dt.id,
        input_data_type=dt,
        output_data_type=dt,
    )
    db_session.add(tool)
    await db_session.flush()

    schema = await build_input_schema(db_session, tool)
    assert schema["type"] == "object"
    assert schema["properties"]["title"] == {"type": "string"}
    assert schema["properties"]["count"] == {"type": "number"}
    assert schema["required"] == ["title"]


@pytest.mark.asyncio
async def test_decision_tool_schema_legacy_row_without_definition(db_session, tenant):
    """A pre-change row (schema IS NULL) still derives a schema through the
    same canonicalizer (legacy field-list derivation)."""
    from app.db.models.agent_data_type import AgentDataType

    dt = AgentDataType(
        tenant_id=tenant.id,
        name=f"legacy-{uuid.uuid4().hex[:6]}",
        slug=f"legacy-{uuid.uuid4().hex[:6]}",
        schema=None,
        fields=[
            {"name": "name", "type": "string", "required": True},
            {"name": "note", "type": "string", "required": False},
        ],
    )
    db_session.add(dt)
    await db_session.flush()
    tool = DecisionTool(
        tenant_id=tenant.id,
        name=f"gate-{uuid.uuid4().hex[:6]}",
        input_data_type_id=dt.id,
        output_data_type_id=dt.id,
        input_data_type=dt,
        output_data_type=dt,
    )
    db_session.add(tool)
    await db_session.flush()

    schema = await build_input_schema(db_session, tool)
    assert schema is not None
    assert schema["properties"]["name"]["type"] == "string"


# ── 6.5 — decision-tool selection stays read-only over the registry ──────────


def test_decision_tool_payload_rejects_inline_schema():
    """A decision tool cannot be saved with an inline/ad-hoc schema: the
    payload contract only accepts registry references (data type ids)."""
    assert "schema" not in DecisionToolCreate.model_fields
    assert "input_schema" not in DecisionToolCreate.model_fields
    assert "output_schema" not in DecisionToolCreate.model_fields
    assert "input_data_type_id" in DecisionToolCreate.model_fields
    assert "output_data_type_id" in DecisionToolCreate.model_fields


@pytest.mark.asyncio
async def test_decision_tool_cross_tenant_reference_rejected(db_session, tenant):
    other_tenant = Tenant(
        name=f"p6o-{uuid.uuid4().hex[:8]}", slug=f"p6o-{uuid.uuid4().hex[:8]}"
    )
    db_session.add(other_tenant)
    await db_session.flush()
    foreign_dt = await _mk_data_type(
        db_session,
        other_tenant.id,
        f"foreign-{uuid.uuid4().hex[:6]}",
        fields=[{"name": "x", "type": "string", "required": True}],
    )

    service = DecisionToolService()
    payload = DecisionToolCreate(
        name=f"tool-{uuid.uuid4().hex[:6]}",
        input_data_type_id=foreign_dt.id,
        output_data_type_id=foreign_dt.id,
    )
    with pytest.raises(DecisionToolValidationError) as excinfo:
        await service.create(db_session, payload, tenant.id)
    assert excinfo.value.errors
    assert any("not found" in str(e) or "not visible" in str(e)
               for e in excinfo.value.errors)


# ── 6.6 — assistant-managed data types at parity ─────────────────────────────


@pytest.mark.asyncio
async def test_management_create_data_type_with_child_list(db_session, tenant):
    """The assistant write path accepts the canonical definition with a
    child list and regenerates projection + child rows (form parity)."""
    from app.api.v1.internal.management_tools import _create_resource

    child = await _mk_data_type(
        db_session,
        tenant.id,
        f"line-{uuid.uuid4().hex[:6]}",
        fields=[{"name": "sku", "type": "string", "required": True}],
    )
    definition = {
        "type": "object",
        "properties": {
            "order_id": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "x-parthenon-data-type-id": str(child.id),
                },
            },
        },
        "required": ["order_id", "items"],
    }
    name = f"order-{uuid.uuid4().hex[:6]}"
    result = await _create_resource(
        db_session,
        "data_types",
        {"name": name, "data": {"slug": name, "schema": definition}},
        tenant.id,
        "test-admin",
    )
    record = result["record"]
    assert record["schema"]["properties"]["items"]["type"] == "array"
    assert record["schema_version"] >= 1
    projected = {f["name"]: f for f in record["fields"]}
    assert projected["items"]["is_list"] is True
    assert projected["items"]["child_data_type_id"] == str(child.id)

    from app.db.models.agent_data_type import AgentDataTypeChildReference

    rows = (
        await db_session.execute(
            select(AgentDataTypeChildReference).where(
                AgentDataTypeChildReference.parent_data_type_id
                == uuid.UUID(str(record["id"]))
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].field_name == "items"
    assert rows[0].is_list is True
    assert rows[0].child_data_type_id == child.id


@pytest.mark.asyncio
async def test_management_invalid_definition_returns_correctable_errors(
    db_session, tenant
):
    """An invalid definition returns field-specific, correctable errors and
    writes nothing."""
    from app.api.v1.internal.management_tools import _create_resource

    name = f"bad-{uuid.uuid4().hex[:6]}"
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await _create_resource(
            db_session,
            "data_types",
            {
                "name": name,
                "data": {
                    "slug": name,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "broken": {"type": "object", "additionalProperties": True}
                        },
                    },
                },
            },
            tenant.id,
            "test-admin",
        )
    assert excinfo.value.status_code == 400
    problems = excinfo.value.detail["problems"]
    assert problems
    assert all(p["field"] for p in problems)  # field-specific (correctable)


@pytest.mark.asyncio
async def test_management_cross_tenant_child_reference_rejected(db_session, tenant):
    from app.api.v1.internal.management_tools import _create_resource

    other_tenant = Tenant(
        name=f"p6x-{uuid.uuid4().hex[:8]}", slug=f"p6x-{uuid.uuid4().hex[:8]}"
    )
    db_session.add(other_tenant)
    await db_session.flush()
    foreign = await _mk_data_type(
        db_session,
        other_tenant.id,
        f"foreign-{uuid.uuid4().hex[:6]}",
        fields=[{"name": "x", "type": "string", "required": True}],
    )
    name = f"bad-{uuid.uuid4().hex[:6]}"
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await _create_resource(
            db_session,
            "data_types",
            {
                "name": name,
                "data": {
                    "slug": name,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "child": {
                                "type": "object",
                                "x-parthenon-data-type-id": str(foreign.id),
                            }
                        },
                    },
                },
            },
            tenant.id,
            "test-admin",
        )
    assert excinfo.value.status_code == 400
    assert any(
        "different tenant" in p["problem"] for p in excinfo.value.detail["problems"]
    )


def test_management_toolset_has_no_data_type_delete():
    """The conversational toolset stays non-destructive: no delete verb for
    data types (deletion remains a UI-only action)."""
    parity = SystemToolRegistry.get_parity_map()
    assert ("agent::data_types", "delete") not in set(parity.values())
    assert ("agent::data_types", "create") in set(parity.values())
    assert ("agent::data_types", "update") in set(parity.values())


@pytest.mark.asyncio
async def test_management_update_data_type_with_schema(db_session, tenant):
    """The assistant update path accepts a canonical definition and keeps the
    projection in sync (parity with the form)."""
    from app.api.v1.internal.management_tools import (
        _create_resource,
        _update_resource,
    )

    child = await _mk_data_type(
        db_session,
        tenant.id,
        f"tag-{uuid.uuid4().hex[:6]}",
        fields=[{"name": "label", "type": "string", "required": True}],
    )
    name = f"doc-{uuid.uuid4().hex[:6]}"
    created = await _create_resource(
        db_session,
        "data_types",
        {
            "name": name,
            "data": {
                "slug": name,
                "fields": [{"name": "title", "type": "string", "required": True}],
            },
        },
        tenant.id,
        "test-admin",
    )
    dt_id = uuid.UUID(str(created["record"]["id"]))

    definition = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "tags": {
                "type": "array",
                "items": {"type": "object", "x-parthenon-data-type-id": str(child.id)},
            },
        },
        "required": ["title"],
    }
    updated = await _update_resource(
        db_session,
        "data_types",
        {"id": str(dt_id), "data": {"schema": definition}},
        tenant.id,
    )
    record = updated["record"]
    projected = {f["name"]: f for f in record["fields"]}
    assert projected["tags"]["is_list"] is True
    assert projected["tags"]["child_data_type_id"] == str(child.id)
    assert record["schema"]["properties"]["tags"]["type"] == "array"
