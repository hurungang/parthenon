"""Phase 7.2 — cross-surface consistency: one result, one shape, one content type.

For representative results (typed valid, typed validation failure,
contract-less JSON, markdown delegated, text legacy, failed) every read
surface must report the SAME status, declared result type and payload
format:

* the execution-log session-result read (``GET /api/v1/agents/sessions/{id}/result``);
* the result repository (``GET /api/v1/results/{id}``);
* the delegation hand-off read (internal ``GET /api/v1/internal/data/sessions/{id}``,
  the surface an A2A waiter relays from);
* the third-party poll (``GET /api/v1/internal/clients/session/{id}``, the
  surface behind ``GET /integrate/session/{id}`` — CH relays it verbatim);
* the CSV export / auto-outputs listing (``agent-outputs``).

The test fails if any surface diverges on status, type, or payload format.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission, require_service_certificate
from app.core.resource_types import (
    RT_AGENT,
    RT_AGENT_OUTPUTS,
    RT_AGENT_SKILLS,
    RT_AGENT_TRAILS,
)
from app.middleware.auth import JWTAuthMiddleware
from app.db.models.agent_output import AgentOutput, AgentOutputValidationStatus
from app.db.models.agents import (
    AgentInputType,
    AgentJob,
    AgentJobStatus,
    AgentOutputType,
    AgentResultValidationStatus,
    AgentType,
)
from app.db.models.results import ResultRecord
from app.db.session import get_db
from app.main import create_app
from app.services.results.store import RESULT_CONTENT_TYPES


# ── fixtures / helpers ───────────────────────────────────────────────────────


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
    for resource in (RT_AGENT, RT_AGENT_SKILLS, RT_AGENT_TRAILS, RT_AGENT_OUTPUTS):
        for action in ("read", "create", "update", "delete", "manage"):
            app.dependency_overrides[require_permission(resource, action)] = _allow()

    async def allow_cert():
        return {"cert_type": "service", "service_name": "communication-hub"}

    app.dependency_overrides[require_service_certificate] = allow_cert

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    # The bypassed auth middleware never runs its PlatformUser upsert.
    from app.db.models.platform_user import PlatformUser
    from sqlalchemy import select as _select

    async with SessionLocal() as session:
        existing = (
            await session.execute(
                _select(PlatformUser).where(PlatformUser.sub == "test-admin")
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                PlatformUser(
                    sub="test-admin",
                    email="test-admin@parthenon.test",
                    display_name="Test Admin",
                )
            )
            await session.commit()

    with _bypass_auth():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            yield http_client


def _envelope_payload(
    *,
    status: str,
    result_type: str,
    result: Any = None,
    validation_status: str = "not_applicable",
    producer_path: str = "llm",
    contract: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "envelope_version": "agent-result/1",
        "status": status,
        "result_type": result_type,
        "result": result,
        "validation_status": validation_status,
        "contract": contract or {"source": "none"},
        "error": error,
        "producer": {
            "path": producer_path,
            "agent_type_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
        },
    }


async def _seed_scenario(
    db: AsyncSession,
    *,
    label: str,
    agent_output_type: AgentOutputType,
    job_status: AgentJobStatus,
    output_data: Any,
    result_type: AgentOutputType | None,
    validation_status: AgentResultValidationStatus | None,
    repo_content_type: str | None = None,
    repo_payload: dict[str, Any] | None = None,
    with_output_record: bool = False,
    data_type_id: uuid.UUID | None = None,
) -> AgentJob:
    """Seed the agent type, session, repository record and typed output."""
    agent_type = AgentType(
        name=f"xs-{label}-{uuid.uuid4().hex[:6]}",
        input_type=AgentInputType.none,
        output_type=agent_output_type,
        output_data_type_id=data_type_id,
    )
    db.add(agent_type)
    await db.flush()

    job = AgentJob(
        agent_type_id=agent_type.id,
        status=job_status,
        output_data=output_data,
        result_type=result_type,
        result_validation_status=validation_status,
        error_message=("boom" if job_status == AgentJobStatus.failed else None),
    )
    db.add(job)
    await db.flush()

    if repo_content_type is not None:
        db.add(
            ResultRecord(
                agent_type_id=agent_type.id,
                title=f"xs-{label}",
                content_type=repo_content_type,
                payload=repo_payload or {},
            )
        )
    if with_output_record:
        assert data_type_id is not None
        db.add(
            AgentOutput(
                data_type_id=data_type_id,
                agent_type_id=agent_type.id,
                execution_session_id=job.id,
                field_values={"booking_ref": "BR-1"},
                validation_status=(
                    AgentOutputValidationStatus.valid
                    if validation_status is AgentResultValidationStatus.valid
                    else AgentOutputValidationStatus.validation_error
                ),
                result_type=AgentOutputType.typed,
            )
        )
    await db.flush()
    return job


# ── the six representative scenarios ─────────────────────────────────────────


@pytest_asyncio.fixture
async def scenarios(test_engine):
    """Seed the six representative results; return label → (job, expect) plus
    a session factory for the internal surface readers."""
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    db = SessionLocal()
    from app.db.models.tenant import Tenant

    tenant = Tenant(name=f"xs-{uuid.uuid4().hex[:8]}", slug=f"xs-{uuid.uuid4().hex[:8]}")
    db.add(tenant)
    await db.flush()

    data_type = None  # typed scenarios need a data type row

    from app.db.models.agent_data_type import AgentDataType

    data_type = AgentDataType(
        name=f"xs-dt-{uuid.uuid4().hex[:6]}",
        slug=f"xs-dt-{uuid.uuid4().hex[:6]}",
        tenant_id=tenant.id,
        fields=[{"name": "booking_ref", "type": "string", "required": True}],
    )
    db.add(data_type)
    await db.flush()

    seeded: dict[str, dict[str, Any]] = {}

    typed_envelope = _envelope_payload(
        status="completed",
        result_type="typed",
        result={"booking_ref": "BR-1"},
        validation_status="valid",
        contract={"source": "data_type", "data_type_id": str(data_type.id)},
    )
    job = await _seed_scenario(
        db,
        label="typed-valid",
        agent_output_type=AgentOutputType.typed,
        job_status=AgentJobStatus.completed,
        output_data=typed_envelope,
        result_type=AgentOutputType.typed,
        validation_status=AgentResultValidationStatus.valid,
        repo_content_type=RESULT_CONTENT_TYPES["typed"],
        repo_payload={"booking_ref": "BR-1"},
        with_output_record=True,
        data_type_id=data_type.id,
    )
    seeded["typed_valid"] = {
        "job": job,
        "expect": {
            "status": "completed",
            "result_type": "typed",
            "validation_status": "valid",
            "content_type": "application/json",
            "payload": {"booking_ref": "BR-1"},
            "repo": True,
        },
    }

    invalid_envelope = _envelope_payload(
        status="completed",
        result_type="typed",
        result={"unexpected": "shape"},
        validation_status="validation_error",
        contract={
            "source": "data_type",
            "data_type_id": str(data_type.id),
            "raw_payload": "{\"unexpected\": \"shape\"}",
        },
    )
    job = await _seed_scenario(
        db,
        label="typed-invalid",
        agent_output_type=AgentOutputType.typed,
        job_status=AgentJobStatus.completed,
        output_data=invalid_envelope,
        result_type=AgentOutputType.typed,
        validation_status=AgentResultValidationStatus.validation_error,
        with_output_record=True,
        data_type_id=data_type.id,
    )
    seeded["typed_validation_failure"] = {
        "job": job,
        "expect": {
            "status": "completed",
            "result_type": "typed",
            "validation_status": "validation_error",
            "content_type": "application/json",
            "payload": {"unexpected": "shape"},
            "repo": False,  # a validation failure keeps the raw fallback out of the repository
        },
    }

    json_envelope = _envelope_payload(
        status="completed",
        result_type="json",
        result={"summary": {"count": 3}},
    )
    job = await _seed_scenario(
        db,
        label="json",
        agent_output_type=AgentOutputType.json,
        job_status=AgentJobStatus.completed,
        output_data=json_envelope,
        result_type=AgentOutputType.json,
        validation_status=AgentResultValidationStatus.not_applicable,
        # Legacy ``json`` reads as ``text`` — its rendered content is stored
        # as text/plain (one content type per declared result type).
        repo_content_type=RESULT_CONTENT_TYPES["text"],
        repo_payload={"summary": {"count": 3}},
    )
    seeded["json"] = {
        "job": job,
        "expect": {
            "status": "completed",
            "result_type": "text",
            "validation_status": "not_applicable",
            "content_type": "text/plain",
            "payload": {"summary": {"count": 3}},
            "repo": True,
        },
    }

    md_envelope = _envelope_payload(
        status="completed",
        result_type="markdown",
        result="# Delegated report\nDone.",
        producer_path="delegated",
    )
    job = await _seed_scenario(
        db,
        label="markdown-delegated",
        agent_output_type=AgentOutputType.markdown,
        job_status=AgentJobStatus.completed,
        output_data=md_envelope,
        result_type=AgentOutputType.markdown,
        validation_status=AgentResultValidationStatus.not_applicable,
        # Legacy ``markdown`` reads as ``text`` — stored as text/plain.
        repo_content_type=RESULT_CONTENT_TYPES["text"],
        repo_payload={"result": "# Delegated report\nDone."},
    )
    seeded["markdown_delegated"] = {
        "job": job,
        "expect": {
            "status": "completed",
            "result_type": "text",
            "validation_status": "not_applicable",
            "content_type": "text/plain",
            "payload": "# Delegated report\nDone.",
            "repo": True,
        },
    }

    # Legacy text: no recorded envelope facts; a bare string payload.
    job = await _seed_scenario(
        db,
        label="text-legacy",
        agent_output_type=AgentOutputType.auto,
        job_status=AgentJobStatus.completed,
        output_data="plain legacy answer",
        result_type=None,
        validation_status=None,
        repo_content_type=RESULT_CONTENT_TYPES["text"],
        repo_payload={"result": "plain legacy answer"},
    )
    seeded["text_legacy"] = {
        "job": job,
        "expect": {
            "status": "completed",
            "result_type": "text",
            "validation_status": None,
            "content_type": "text/plain",
            "payload": "plain legacy answer",
            "repo": True,
        },
    }

    failed_envelope = _envelope_payload(
        status="failed",
        result_type="markdown",
        result=None,
        error={"message": "boom", "category": "execution"},
    )
    job = await _seed_scenario(
        db,
        label="failed",
        agent_output_type=AgentOutputType.markdown,
        job_status=AgentJobStatus.failed,
        output_data=failed_envelope,
        result_type=AgentOutputType.markdown,
        validation_status=AgentResultValidationStatus.not_applicable,
    )
    seeded["failed"] = {
        "job": job,
        "expect": {
            "status": "failed",
            # Legacy ``markdown`` reads as ``text``; a failure carries no
            # business payload.
            "result_type": "text",
            "validation_status": "not_applicable",
            "content_type": None,
            "payload": None,
            "repo": False,
        },
    }

    await db.flush()
    await db.commit()
    await db.close()
    return seeded


@pytest_asyncio.fixture
async def scenario_db(test_engine):
    """A plain session over the same engine for the internal surface readers."""
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        yield session


# ── the consistency assertions ───────────────────────────────────────────────


async def _read_execution_log(client: AsyncClient, job_id) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/agents/sessions/{job_id}/result")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _read_repository(client: AsyncClient, agent_type_id) -> dict[str, Any] | None:
    resp = await client.get(f"/api/v1/results?agent_type_id={agent_type_id}")
    assert resp.status_code == 200, resp.text
    items = resp.json()
    return items[0] if items else None


async def _read_delegation_handoff(db: AsyncSession, job_id) -> dict[str, Any]:
    from app.api.v1.internal.session_data import get_session

    return (await get_session(job_id, db)).model_dump(mode="json")


async def _read_third_party_poll(db: AsyncSession, job_id) -> dict[str, Any]:
    from app.api.v1.internal.agent_client_invoke import get_client_session

    return (await get_client_session(job_id, db)).model_dump(mode="json")


async def _read_auto_outputs(client: AsyncClient, agent_type_id) -> dict[str, Any] | None:
    resp = await client.get(f"/api/v1/agent-outputs/auto?agent_type_id={agent_type_id}")
    assert resp.status_code == 200, resp.text
    items = resp.json().get("items", [])
    return items[0] if items else None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label",
    (
        "typed_valid",
        "typed_validation_failure",
        "json",
        "markdown_delegated",
        "text_legacy",
        "failed",
    ),
)
async def test_surfaces_agree_on_status_type_and_payload(client, scenarios, scenario_db, label):
    seeded = scenarios[label]
    job = seeded["job"]
    expect = seeded["expect"]

    # ── 1 — execution log (session result read) ──────────────────────────
    log = await _read_execution_log(client, job.id)
    log_status = getattr(log["status"], "value", log["status"])
    assert log_status == expect["status"], f"execution log status diverged ({label})"
    assert log["declared_result_type"] == expect["result_type"], (
        f"execution log diverged on declared result type ({label})"
    )
    _assert_payload_format(log["output_data"], expect, f"execution-log/{label}")

    # ── 2 — delegation hand-off (internal session read; A2A relay source) ─
    handoff = await _read_delegation_handoff(scenario_db, job.id)
    assert handoff["status"] == expect["status"], (
        f"delegation hand-off status diverged ({label})"
    )
    handoff_type = handoff["result_type"]
    if label == "text_legacy":
        # Legacy rows carry no recorded facts on this surface; the relay
        # resolves the type from the payload at the consuming read.
        assert handoff_type in (expect["result_type"], None)
    else:
        assert handoff_type == expect["result_type"], (
            f"delegation hand-off diverged on declared result type ({label})"
        )
    _assert_payload_format(handoff["output_data"], expect, f"hand-off/{label}")

    # ── 3 — third-party poll (same normalisation as the in-product read) ──
    poll = await _read_third_party_poll(scenario_db, job.id)
    assert poll["status"] == expect["status"], f"poll status diverged ({label})"
    assert poll["result_type"] == expect["result_type"], (
        f"third-party poll diverged on declared result type ({label})"
    )
    poll_result = poll["result"]
    if isinstance(poll_result, dict) and "result" in poll_result and "envelope_version" in poll_result:
        poll_result = poll_result["result"]
    if expect["payload"] is None:
        assert poll_result in (None, {}, []), f"poll synthesised a payload ({label})"
    else:
        assert poll_result == expect["payload"], f"poll payload diverged ({label})"

    # ── 4 — result repository ─────────────────────────────────────────────
    record = await _read_repository(client, job.agent_type_id)
    if not expect["repo"]:
        # Failed runs and raw-fallback validation failures produce no
        # repository record — nothing is synthesised.
        assert record is None, f"no repository record expected ({label})"
    else:
        assert record is not None, f"repository record missing ({label})"
        assert record["content_type"] == expect["content_type"], (
            f"repository content type diverged ({label})"
        )
        assert record["status"] == "completed"
        assert record["result_type"] == _repo_result_family(expect), (
            f"repository result type diverged ({label})"
        )
        _assert_repo_payload(record["payload"], expect, f"repository/{label}")


def _repo_result_family(expect: dict) -> str:
    """The repository resolves application/json conservatively as ``json``."""
    if expect["result_type"] == "typed":
        return "json"
    return expect["result_type"]


def _assert_repo_payload(payload: Any, expect: dict, surface: str) -> None:
    """The repository stores the rendered result content, one format."""
    expected = expect["payload"]
    if isinstance(expected, str):
        stored = payload.get("result") if isinstance(payload, dict) else payload
        assert stored == expected, f"{surface}: text payload diverged"
    elif expected is not None:
        assert isinstance(payload, dict), f"{surface}: expected JSON payload"
        if "booking_ref" in expected:
            assert payload == expected or payload.get("result") == expected, (
                f"{surface}: typed payload diverged"
            )
        else:
            assert payload == expected or payload.get("result") == expected, (
                f"{surface}: json payload diverged"
            )


@pytest.mark.asyncio
async def test_export_matches_declared_type_and_verdict(client, scenarios):
    """The CSV export carries the same declared result type and validation
    verdict as every other surface, for the typed scenarios."""
    import csv
    import io

    for label in ("typed_valid", "typed_validation_failure"):
        job = scenarios[label]["job"]
        expect = scenarios[label]["expect"]
        resp = await client.get(
            f"/api/v1/agent-outputs/export?agent_type_id={job.agent_type_id}"
        )
        assert resp.status_code == 200, resp.text
        rows = list(csv.DictReader(io.StringIO(resp.text)))
        assert len(rows) == 1, f"export row missing for {label}"
        row = rows[0]
        assert row["result_type"] == expect["result_type"], (
            f"export diverged on declared result type ({label})"
        )
        assert row["validation_status"] == expect["validation_status"], (
            f"export diverged on validation verdict ({label})"
        )


@pytest.mark.asyncio
async def test_auto_outputs_listing_matches_declared_type(client, scenarios):
    """The auto-outputs listing (markdown/legacy surfaces) reports the same
    declared result type as the execution log."""
    for label in ("markdown_delegated", "text_legacy"):
        job = scenarios[label]["job"]
        expect = scenarios[label]["expect"]
        item = await _read_auto_outputs(client, job.agent_type_id)
        assert item is not None, f"auto-outputs item missing ({label})"
        assert item["result_type"] == expect["result_type"], (
            f"auto-outputs diverged on declared result type ({label})"
        )


def _assert_payload_format(output_data: Any, expect: dict, surface: str) -> None:
    """Fail if the surface's payload diverges from the canonical envelope."""
    if expect["payload"] is None:
        # Failed runs carry no business payload — the envelope's result is null.
        if isinstance(output_data, dict):
            assert output_data.get("result") in (None, {}), (
                f"{surface}: failed run synthesised a payload"
            )
            assert output_data.get("status") == "failed"
        return
    if isinstance(expect["payload"], str):
        if isinstance(output_data, dict):
            assert output_data.get("result") == expect["payload"], (
                f"{surface}: payload text diverged"
            )
        else:
            assert output_data == expect["payload"], f"{surface}: payload diverged"
    else:
        assert isinstance(output_data, dict), f"{surface}: expected envelope payload"
        result = output_data.get("result")
        if isinstance(expect["payload"], dict) and "booking_ref" in expect["payload"]:
            # Typed payloads stay structural inside the envelope.
            assert result == expect["payload"], f"{surface}: typed payload diverged"
        elif isinstance(result, dict):
            assert result == expect["payload"], f"{surface}: json payload diverged"
        else:
            assert result == expect["payload"], f"{surface}: payload diverged"
