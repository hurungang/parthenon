"""Phase 4 (unified-agent-io-contract) — optimization integration tests.

Covers tasks 4.1–4.7 of the change:

- 4.1  ``get_execution_log`` exposes the reference execution's result envelope
       facts (status, declared result type, validation status, payload) and
       the agent's declared contract — typed, text and legacy rows resolve
       through the read adapter with nothing rewritten;
- 4.2  ``generate_optimized_plan`` validates every authored step contract:
       unknown result types and contracts referencing a data type the agent
       does not have are rejected with correctable messages (nothing
       persists); the final step's output contract must match the agent's
       declared output contract;
- 4.3  ``fully_scripted`` is accepted ONLY when every step and delegated
       hand-off boundary is typed — Control Center plan validation is
       the BINDING authority; rejections name the offending boundary and
       state it must remain an LLM semantic bridge;
- 4.4  replay verification additionally checks the produced result against
       the declared output contract (structured, fixable mismatch — replay
       stays replay-only);
- 4.5  script input validation resolves from the resolved input contract,
       including one-level child/list expansion; the legacy ``input_schema``
       fallback keeps working through the adapter;
- 4.6  per-step contracts and per-hand-off declared result types persist
       inside ``plan_steps`` and ``get_optimized_implementation_plan``
       returns them; legacy plans without contracts still load;
- 4.7  optimizer mission + optimization-mode rules + tool descriptions carry
       the contract guidance.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_service_certificate
from app.db.models.agent_data_type import (
    AgentDataType,
    AgentDataTypeChildReference,
)
from app.db.models.agents import (
    AgentInputType,
    AgentJob,
    AgentJobStatus,
    AgentOutputType,
    AgentPlan,
    AgentPlanStatus,
    AgentResultValidationStatus,
    AgentType,
)
from app.db.models.optimized_plan import OptimizedImplementationPlan
from app.db.models.session_logs import ExecutionLogEntry
from app.db.session import get_db
from app.main import create_app
from app.services.agents.command_prompts import OPTIMIZE_AND_VERIFY_COMMAND
from app.services.agents.optimization_mode import OPTIMIZATION_CONVERSATION_RULES
from app.services.agents.system_tool_registry import SystemToolRegistry
from app.services.tenancy.root_tenant import ensure_root_tenant

_SCRIPT = (
    "def run(context, tools):\n"
    "    return {'result': context.get('x', 0)}\n"
)


# ── Fixtures ──────────────────────────────────────────────────────────────────


def _bypass_service_cert():
    async def override():
        return {"cert_type": "service", "service_name": "agent-runtime"}

    return override


@pytest_asyncio.fixture
async def internal_client(test_engine) -> AsyncGenerator[AsyncClient, None]:
    """Client with service-cert + internal tenant deps overridden, real DB."""
    app = create_app()
    app.dependency_overrides[require_service_certificate] = _bypass_service_cert()

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    async with SessionLocal() as session:
        await ensure_root_tenant(session)
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest_asyncio.fixture
async def ar_boundary(monkeypatch):
    """Stub the CC→CH→AR egress at the ``CommunicationHubClient`` seam.

    Emulates Agent Runtime faithfully: a ``replay_required`` request runs the
    submitted source in the REAL sandbox with the replay tool client; a live
    request is counted (and must never happen from optimization).
    """
    from types import SimpleNamespace

    from app.agent_runtime.api.script_tools import ReplayToolClient
    from app.agent_runtime.scripts.sandbox import SandboxCaps, run_sandboxed_python
    from app.services.control_center import comm_hub_client

    captured: dict[str, Any] = {"live_runs": 0, "replay_runs": 0}

    async def fake_forward_sandboxed_script(
        self, *, python_source: str, session_id: str, agent_type_id: str,
        input_context: dict[str, Any] | None = None,
        tenant_context: Any = None,
        reference_tool_responses: list[dict[str, Any]] | None = None,
        replay_required: bool = False,
    ) -> dict[str, Any]:
        captured["python_source"] = python_source
        captured["replay_required"] = replay_required
        if replay_required:
            captured["replay_runs"] += 1
            tool_client: Any = ReplayToolClient(reference_tool_responses or [])
        else:
            captured["live_runs"] += 1
            tool_client = None
        try:
            loop = asyncio.get_running_loop()
            output = await asyncio.to_thread(
                run_sandboxed_python,
                python_source,
                tool_client=tool_client,
                session_id=session_id,
                agent_type_id=agent_type_id,
                script_version_label="inline",
                input_context=input_context,
                caps=SandboxCaps(),
                loop=loop,
            )
        except Exception as exc:  # emulate AR's structured error surfacing
            first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            return {"result": None, "error": f"{type(exc).__name__}: {first}"}
        return {"result": output, "error": None}

    monkeypatch.setattr(
        comm_hub_client.CommunicationHubClient,
        "forward_sandboxed_script",
        fake_forward_sandboxed_script,
    )
    return SimpleNamespace(captured=captured)


def _session_factory(test_engine):
    return async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )


async def _seed_data_type(
    test_engine,
    *,
    name: str,
    schema: dict[str, Any],
    tenant_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Create one registry data type with the given canonical definition."""
    data_type_id = uuid.uuid4()
    SessionLocal = _session_factory(test_engine)
    async with SessionLocal() as session:
        session.add(
            AgentDataType(
                id=data_type_id,
                tenant_id=tenant_id,
                name=name,
                slug=name,
                schema=schema,
                fields=[
                    {"name": prop, "type": "string", "required": True}
                    for prop in (schema.get("properties") or {})
                ],
            )
        )
        await session.commit()
    return data_type_id


async def _seed_child_reference(
    test_engine,
    *,
    parent_id: uuid.UUID,
    child_id: uuid.UUID,
    field_name: str,
    is_list: bool,
    tenant_id: uuid.UUID | None = None,
) -> None:
    SessionLocal = _session_factory(test_engine)
    async with SessionLocal() as session:
        session.add(
            AgentDataTypeChildReference(
                parent_data_type_id=parent_id,
                child_data_type_id=child_id,
                field_name=field_name,
                is_list=is_list,
                tenant_id=tenant_id,
            )
        )
        await session.commit()


async def _seed_agent_type(
    test_engine,
    *,
    output_type: AgentOutputType = AgentOutputType.text,
    input_type: AgentInputType = AgentInputType.none,
    input_schema: dict[str, Any] | None = None,
    output_data_type_id: uuid.UUID | None = None,
    input_data_type_id: uuid.UUID | None = None,
    with_base_plan: bool = False,
) -> uuid.UUID:
    agent_type_id = uuid.uuid4()
    SessionLocal = _session_factory(test_engine)
    async with SessionLocal() as session:
        session.add(
            AgentType(
                id=agent_type_id,
                name=f"contract-{agent_type_id.hex[:8]}",
                input_type=input_type,
                input_schema=input_schema,
                output_type=output_type,
                output_data_type_id=output_data_type_id,
                input_data_type_id=input_data_type_id,
            )
        )
        if with_base_plan:
            session.add(
                AgentPlan(
                    id=uuid.uuid4(),
                    agent_type_id=agent_type_id,
                    generation_status=AgentPlanStatus.success,
                    plan_steps=[
                        {"order": 1, "type": "tool_call", "name": "Fetch"},
                    ],
                )
            )
        await session.commit()
    return agent_type_id


async def _seed_reference_execution(
    test_engine,
    *,
    agent_type_id: uuid.UUID,
    input_payload: dict[str, Any] | None = None,
    output_data: Any = None,
    result_type: AgentOutputType | None = None,
    validation_status: AgentResultValidationStatus | None = None,
) -> uuid.UUID:
    """One completed NORMAL execution with a recorded tool call/response pair."""
    job_id = uuid.uuid4()
    started = datetime.now(UTC) - timedelta(minutes=5)
    SessionLocal = _session_factory(test_engine)
    async with SessionLocal() as session:
        session.add(
            AgentJob(
                id=job_id,
                agent_type_id=agent_type_id,
                status=AgentJobStatus.completed,
                input_data=dict(input_payload) if input_payload else {"x": 41},
                output_data=output_data,
                result_type=result_type,
                result_validation_status=validation_status,
                created_at=started,
                started_at=started,
                completed_at=started + timedelta(seconds=30),
            )
        )
        await session.flush()
        session.add(
            ExecutionLogEntry(
                session_id=job_id,
                timestamp=started + timedelta(seconds=1),
                log_level="INFO",
                event_type="tool_call",
                message="Tool call: demo____fetch",
                data={
                    "tool": "demo____fetch",
                    "arguments": {"id": "p-1"},
                    "input": '{"id": "p-1"}',
                    "input_truncated": False,
                    "run_id": "run-1",
                },
            )
        )
        session.add(
            ExecutionLogEntry(
                session_id=job_id,
                timestamp=started + timedelta(seconds=2),
                log_level="INFO",
                event_type="tool_response",
                message="Tool response (0.10s)",
                data={
                    "output": '{"ok": true}',
                    "output_truncated": False,
                    "run_id": "run-1",
                },
            )
        )
        await session.commit()
    return job_id


async def _call(
    client: AsyncClient, tool: str, tool_args: dict[str, Any]
) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/internal/system-tools/{tool}",
        json={"session_id": str(uuid.uuid4()), "tool_args": tool_args},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


async def _plan_rows(test_engine, agent_type_id: uuid.UUID) -> list[Any]:
    SessionLocal = _session_factory(test_engine)
    async with SessionLocal() as session:
        result = await session.execute(
            select(OptimizedImplementationPlan).where(
                OptimizedImplementationPlan.agent_type_id == agent_type_id
            )
        )
        return list(result.scalars().all())


# ── 4.1 — reference result + contract in get_execution_log ───────────────────


class TestExecutionLogReferenceResultAndContract:
    async def test_typed_run_exposes_envelope_result_and_typed_contract(
        self, internal_client, test_engine
    ):
        output_dt_id = await _seed_data_type(
            test_engine,
            name="weather-report",
            schema={
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "temp": {"type": "number"},
                },
                "required": ["city", "temp"],
            },
        )
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.typed,
            output_data_type_id=output_dt_id,
        )
        payload = {"city": "MEL", "temp": 21}
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            output_data={
                "envelope_version": "agent-result/1",
                "status": "completed",
                "result_type": "typed",
                "result": payload,
                "validation_status": "valid",
            },
            result_type=AgentOutputType.typed,
            validation_status=AgentResultValidationStatus.valid,
        )

        result = await _call(
            internal_client, "get-execution-log", {"agent_type_id": str(agent_type_id)}
        )

        reference = result["reference_result"]
        assert reference["status"] == "completed"
        assert reference["result_type"] == "typed"
        assert reference["validation_status"] == "valid"
        # The business payload — not the envelope — is the reference result.
        assert reference["result"] == payload

        contract = result["contract"]
        assert contract["declared_result_type"] == "typed"
        assert contract["conversational"] is False
        assert contract["output_boundary"] == "scriptable"
        assert contract["output_contract"]["source"] == "data_type"
        assert contract["output_contract"]["data_type_id"] == str(output_dt_id)
        assert contract["output_contract"]["schema"]["required"] == ["city", "temp"]

    async def test_text_run_resolves_declared_type_and_not_applicable(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.text
        )
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            output_data="# Weather Report\n\nSunny.",
        )

        result = await _call(
            internal_client, "get-execution-log", {"agent_type_id": str(agent_type_id)}
        )

        reference = result["reference_result"]
        assert reference["result_type"] == "text"
        assert reference["validation_status"] == "not_applicable"
        assert reference["result"] == "# Weather Report\n\nSunny."

        contract = result["contract"]
        assert contract["declared_result_type"] == "text"
        assert contract["output_boundary"] == "semantic"
        assert contract["output_contract"]["source"] == "none"

    async def test_legacy_auto_row_resolves_text_through_the_adapter(
        self, internal_client, test_engine
    ):
        """Historical rows resolve at read time; nothing is rewritten."""
        agent_type_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.auto
        )
        legacy_payload = {"result": "plain body"}
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            output_data=legacy_payload,  # pre-envelope runtime outcome
        )

        result = await _call(
            internal_client, "get-execution-log", {"agent_type_id": str(agent_type_id)}
        )

        reference = result["reference_result"]
        assert reference["result_type"] == "text"
        assert reference["result"] == legacy_payload  # payload NOT rewritten

        contract = result["contract"]
        assert contract["declared_result_type"] == "text"
        assert contract["legacy"] is True
        assert "legacy_auto" in contract["legacy_reasons"]
        assert contract["stored_result_type"] == "auto"

    async def test_no_reference_execution_has_null_reference_result(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_agent_type(test_engine)
        result = await _call(
            internal_client, "get-execution-log", {"agent_type_id": str(agent_type_id)}
        )
        assert result["reference_result"] is None
        assert result["selection"] == "none"
        # The contract is still exposed — the optimizer can read the declared
        # contract before any run exists.
        assert result["contract"]["declared_result_type"] == "text"


# ── 4.2 + 4.3 — step-contract validation & the fully_scripted verdict ────────


_TYPED_OUTPUT_DT_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}


async def _seed_typed_agent(test_engine, **kwargs):
    output_dt_id = await _seed_data_type(
        test_engine, name=f"typed-out-{uuid.uuid4().hex[:6]}", schema=_TYPED_OUTPUT_DT_SCHEMA
    )
    input_dt_id = await _seed_data_type(
        test_engine, name=f"typed-in-{uuid.uuid4().hex[:6]}", schema=_TYPED_OUTPUT_DT_SCHEMA
    )
    kwargs.setdefault("input_type", AgentInputType.typed)
    kwargs.setdefault("input_data_type_id", input_dt_id)
    return await _seed_agent_type(
        test_engine,
        output_type=AgentOutputType.typed,
        output_data_type_id=output_dt_id,
        **kwargs,
    )


_TYPED_STEPS = [
    {
        "order": 1,
        "name": "Fetch and format",
        "python_source": _SCRIPT,
        "input_contract": {"result_type": "typed"},
        "output_contract": {"result_type": "typed"},
    },
]

_TEXT_STEPS = [
    {
        "order": 1,
        "name": "Fetch and format",
        "python_source": _SCRIPT,
        "input_contract": {"result_type": "text"},
        "output_contract": {"result_type": "text"},
    },
]


class TestOptimizedPlanContractValidation:
    async def test_accepts_fully_scripted_plan_with_all_typed_contracts(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": _TYPED_STEPS,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "ready", result
        assert result["fully_scripted"] is True

    async def test_accepts_non_fully_scripted_plan_with_semantic_bridge_step(
        self, internal_client, test_engine
    ):
        """A text output needs an LLM semantic bridge — without the
        fully_scripted claim the plan persists (the step keeps working without
        declared contracts)."""
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Fetch data",
                "python_source": _SCRIPT,
                "input_contract": {"result_type": "text"},
                "output_contract": {"result_type": "text"},
            },
            {
                "order": 2,
                "name": "Narrate report",
                "type": "processing",
                "description": "LLM semantic bridge: turn the data into a report",
                "output_contract": {"result_type": "text"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "ready", result
        assert result["fully_scripted"] is False

    async def test_rejects_fully_scripted_across_text_boundary(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Fetch",
                "python_source": _SCRIPT,
                "input_contract": {"result_type": "typed"},
                "output_contract": {"result_type": "typed"},
            },
            {
                "order": 2,
                "name": "Narrate",
                "input_contract": {"result_type": "typed"},
                "output_contract": {"result_type": "text"},
            },
            {
                "order": 3,
                "name": "Package",
                "output_contract": {"result_type": "typed"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "step 2" in result["error"].lower()
        assert "text" in result["error"]
        assert "semantic bridge" in result["error"]
        assert "fully_scripted=false" in result["error"]
        problems = result["problems"]
        assert any(p["step"].startswith("step 2") for p in problems)
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_fully_scripted_when_the_agent_boundary_is_text(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            with_base_plan=True,
        )
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": _TEXT_STEPS,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "output" in result["error"]
        assert "semantic bridge" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_fully_scripted_when_a_step_declares_no_contracts(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [{"order": 1, "name": "Undeclared", "python_source": _SCRIPT}]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "cannot support a fully_scripted claim" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_fully_scripted_claim_without_any_steps(
        self, internal_client, test_engine
    ):
        """A zero-step composition has no declared final output contract — the
        claim cannot be validated, so it is rejected."""
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": [],
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "at least one authored step" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_fully_scripted_across_delegated_text_handoff(
        self, internal_client, test_engine
    ):
        """A hand-off follows the CHILD's declared type (text → semantic)."""
        child_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.text
        )
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Delegate summary",
                "type": "agent_delegation",
                "target_agent_type_id": str(child_id),
                "input_contract": {"result_type": "text"},
                "output_contract": {"result_type": "text"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "hand-off" in result["error"]
        assert "text" in result["error"]
        assert "semantic bridge" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_delegated_typed_handoff_supports_fully_scripted(
        self, internal_client, test_engine
    ):
        child_dt = await _seed_data_type(
            test_engine,
            name=f"child-out-{uuid.uuid4().hex[:6]}",
            schema=_TYPED_OUTPUT_DT_SCHEMA,
        )
        child_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.typed, output_data_type_id=child_dt
        )
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Delegate summary",
                "type": "agent_delegation",
                "target_agent_type_id": str(child_id),
                "input_contract": {"result_type": "typed"},
                "output_contract": {"result_type": "typed"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "ready", result

    async def test_rejects_unknown_result_type_with_correctable_message(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Bad",
                "output_contract": {"result_type": "yaml"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "unknown result_type" in result["error"]
        assert "yaml" in result["error"]
        assert "typed" in result["error"]  # the valid vocabulary is named
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_contract_referencing_a_data_type_the_agent_lacks(
        self, internal_client, test_engine
    ):
        foreign_dt = str(uuid.uuid4())
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Foreign reference",
                "output_contract": {"result_type": "typed", "data_type_id": foreign_dt},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert foreign_dt in result["error"]
        assert "does not have" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_rejects_mismatched_final_output_contract(
        self, internal_client, test_engine
    ):
        """The final step's output contract must match the agent's declared
        output contract (result type)."""
        agent_type_id = await _seed_typed_agent(
            test_engine,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Final",
                "output_contract": {"result_type": "text"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "final step" in result["error"]
        assert "typed" in result["error"] and "text" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_typed_contract_without_agent_data_type_is_rejected(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Typed without data type",
                "output_contract": {"result_type": "typed"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "validation_error"
        assert "data type" in result["error"]
        assert await _plan_rows(test_engine, agent_type_id) == []

    async def test_needs_feedback_plan_still_persists_without_steps(
        self, internal_client, test_engine
    ):
        """A bounded stop persists needs_feedback with no steps — validation
        must not block the empty composition."""
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            with_base_plan=True,
        )
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": [],
                "fully_scripted": False,
                "status": "needs_feedback",
                "error": "verification exhausted attempts",
            },
        )
        assert result["status"] == "needs_feedback", result


# ── 4.4 — replay result-contract verification ────────────────────────────────


class TestReplayResultContractCheck:
    async def _seed_typed_weather_agent(self, test_engine) -> uuid.UUID:
        output_dt_id = await _seed_data_type(
            test_engine,
            name="replay-weather",
            schema={
                "type": "object",
                "properties": {"city": {"type": "string"}, "temp": {"type": "number"}},
                "required": ["city", "temp"],
            },
        )
        return await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.typed,
            output_data_type_id=output_dt_id,
        )

    async def test_mismatched_result_fails_verification_with_contract_mismatches(
        self, internal_client, test_engine, ar_boundary
    ):
        agent_type_id = await self._seed_typed_weather_agent(test_engine)
        await _seed_reference_execution(test_engine, agent_type_id=agent_type_id)

        source = (
            "def run(context, tools):\n"
            "    return {'result': {'city': 'MEL'}}\n"  # missing required 'temp'
        )
        result = await _call(
            internal_client,
            "execute-script",
            {"agent_type_id": str(agent_type_id), "python_source": source},
        )
        assert result["status"] == "validation_error", result
        assert "typed" in result["error"]
        assert any("temp" in m for m in result["contract_mismatches"])
        assert result["declared_result_type"] == "typed"
        assert result["required_output_keys"] == ["city", "temp"]
        # Replay happened (replay-only semantics unchanged).
        assert ar_boundary.captured["replay_runs"] == 1
        assert ar_boundary.captured["live_runs"] == 0

    async def test_matching_result_still_verifies(
        self, internal_client, test_engine, ar_boundary
    ):
        agent_type_id = await self._seed_typed_weather_agent(test_engine)
        await _seed_reference_execution(test_engine, agent_type_id=agent_type_id)

        source = (
            "def run(context, tools):\n"
            "    return {'result': {'city': 'MEL', 'temp': 21}}\n"
        )
        result = await _call(
            internal_client,
            "execute-script",
            {"agent_type_id": str(agent_type_id), "python_source": source},
        )
        # The AR contract dict wraps the script return: output.result is the
        # script's own {'result': ...} body.
        assert result.get("output", {}).get("result") == {
            "city": "MEL",
            "temp": 21,
        }, result
        assert "error" not in result

    async def test_text_agent_rejecting_a_non_string_result(
        self, internal_client, test_engine, ar_boundary
    ):
        agent_type_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.text
        )
        await _seed_reference_execution(test_engine, agent_type_id=agent_type_id)
        source = "def run(context, tools):\n    return {'result': {'oops': 1}}\n"
        result = await _call(
            internal_client,
            "execute-script",
            {"agent_type_id": str(agent_type_id), "python_source": source},
        )
        assert result["status"] == "validation_error"
        assert "text" in result["error"]

    async def test_replay_stays_replay_only(self, internal_client, test_engine, ar_boundary):
        agent_type_id = await self._seed_typed_weather_agent(test_engine)
        await _seed_reference_execution(test_engine, agent_type_id=agent_type_id)
        source = (
            "def run(context, tools):\n"
            "    return {'result': {'city': 'MEL', 'temp': 21}}\n"
        )
        await _call(
            internal_client,
            "execute-script",
            {"agent_type_id": str(agent_type_id), "python_source": source},
        )
        assert ar_boundary.captured["replay_required"] is True
        assert ar_boundary.captured["live_runs"] == 0


# ── 4.5 — script input validation from the input contract ────────────────────


class TestScriptInputContractValidation:
    async def _seed_child_contract_agent(self, test_engine) -> uuid.UUID:
        child_id = await _seed_data_type(
            test_engine,
            name="passenger",
            schema={
                "type": "object",
                "properties": {"name": {"type": "string"}, "seat": {"type": "string"}},
                "required": ["name"],
            },
        )
        child_row_id = child_id
        parent_id = await _seed_data_type(
            test_engine,
            name="booking",
            schema={
                "type": "object",
                "properties": {
                    "trip": {
                        "type": "object",
                        "x-parthenon-data-type-id": str(child_row_id),
                    },
                    "passengers": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "x-parthenon-data-type-id": str(child_row_id),
                        },
                    },
                },
                "required": ["trip", "passengers"],
            },
        )
        await _seed_child_reference(
            test_engine,
            parent_id=parent_id,
            child_id=child_row_id,
            field_name="trip",
            is_list=False,
        )
        await _seed_child_reference(
            test_engine,
            parent_id=parent_id,
            child_id=child_row_id,
            field_name="passengers",
            is_list=True,
        )
        return await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            input_type=AgentInputType.typed,
            input_data_type_id=parent_id,
        )

    async def test_child_and_list_expansion_validates_nested_required_keys(
        self, internal_client, test_engine, ar_boundary
    ):
        agent_type_id = await self._seed_child_contract_agent(test_engine)
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            input_payload={
                "trip": {"name": "main"},
                "passengers": [{"name": "Ada"}],
            },
        )
        source = (
            "def run(context, tools):\n"
            "    return {'result': {'ok': True}}\n"
        )
        result = await _call(
            internal_client,
            "execute-script",
            {
                "agent_type_id": str(agent_type_id),
                "python_source": source,
                "input": {
                    "trip": {"seat": "12A"},  # missing child required 'name'
                    "passengers": [{"seat": "1A"}],  # missing child required 'name'
                },
            },
        )
        assert result["status"] == "validation_error", result
        assert "trip.name" in result["missing_input_keys"]
        assert "passengers[0].name" in result["missing_input_keys"]
        assert set(result["required_input_keys"]) == {"trip", "passengers"}

    async def test_valid_child_input_passes_and_replays(
        self, internal_client, test_engine, ar_boundary
    ):
        agent_type_id = await self._seed_child_contract_agent(test_engine)
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            input_payload={
                "trip": {"name": "main"},
                "passengers": [{"name": "Ada"}],
            },
        )
        source = (
            "def run(context, tools):\n"
            "    return {'result': context['trip']['name']}\n"
        )
        result = await _call(
            internal_client,
            "execute-script",
            {
                "agent_type_id": str(agent_type_id),
                "python_source": source,
            },
        )
        assert result.get("output", {}).get("result") == "main", result

    async def test_agent_without_input_contract_is_unaffected(
        self, internal_client, test_engine, ar_boundary
    ):
        """No input contract → no input validation (free-prompt agents)."""
        agent_type_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.text
        )
        await _seed_reference_execution(test_engine, agent_type_id=agent_type_id)
        source = (
            "def run(context, tools):\n"
            "    return {'result': 'hello ' + str(context.get('anything'))}\n"
        )
        result = await _call(
            internal_client,
            "execute-script",
            {
                "agent_type_id": str(agent_type_id),
                "python_source": source,
                "input": {"anything": "goes"},
            },
        )
        assert "error" not in result, result

    async def test_legacy_input_schema_fallback_still_validates(
        self, internal_client, test_engine, ar_boundary
    ):
        """Pre-change agents (legacy free-text input schema) keep validating."""
        schema = {
            "type": "object",
            "properties": {"travel_date": {"type": "string"}},
            "required": ["travel_date"],
        }
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            input_type=AgentInputType.typed,
            input_schema=schema,
        )
        await _seed_reference_execution(
            test_engine,
            agent_type_id=agent_type_id,
            input_payload={"travel_date": "2026-11-15"},
        )
        source = "def run(context, tools):\n    return {'result': 'ok'}\n"
        result = await _call(
            internal_client,
            "execute-script",
            {
                "agent_type_id": str(agent_type_id),
                "python_source": source,
                "input": {"date": "2026-11-15"},
            },
        )
        assert result["status"] == "validation_error"
        assert result["missing_input_keys"] == ["travel_date"]
        assert "travel_date" in result["valid_input_keys"]


# ── 4.6 — declared types persisted in plan payloads ──────────────────────────


class TestPlanPayloadDeclaredTypes:
    async def test_persists_step_contracts_and_handoff_declared_types(
        self, internal_client, test_engine
    ):
        input_dt_id = await _seed_data_type(
            test_engine,
            name="plan-input",
            schema={
                "type": "object",
                "properties": {"q": {"type": "string"}},
                "required": ["q"],
            },
        )
        output_dt_id = await _seed_data_type(
            test_engine,
            name="plan-output",
            schema={
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            },
        )
        child_dt_id = await _seed_data_type(
            test_engine,
            name="plan-child",
            schema={
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            },
        )
        child_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.typed,
            output_data_type_id=child_dt_id,
        )
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.typed,
            input_type=AgentInputType.typed,
            input_data_type_id=input_dt_id,
            output_data_type_id=output_dt_id,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Script step",
                "python_source": _SCRIPT,
                "input_contract": {"result_type": "typed"},
                "output_contract": {"result_type": "typed"},
            },
            {
                "order": 2,
                "name": "Delegate",
                "type": "agent_delegation",
                "target_agent_type_id": str(child_id),
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": True,
                "status": "ready",
            },
        )
        assert result["status"] == "ready", result

        rows = await _plan_rows(test_engine, agent_type_id)
        assert len(rows) == 1
        persisted = rows[0].plan_steps
        # Typed step contracts persist with the agent's data-type ids.
        assert persisted[0]["input_contract"] == {
            "result_type": "typed",
            "data_type_id": str(input_dt_id),
        }
        assert persisted[0]["output_contract"] == {
            "result_type": "typed",
            "data_type_id": str(output_dt_id),
        }
        # The delegated hand-off carries the child's declared result type.
        assert persisted[1]["declared_result_type"] == "typed"

        # The read tool returns them (steps + explicit summary).
        read = await _call(
            internal_client,
            "get-optimized-implementation-plan",
            {"agent_type_id": str(agent_type_id)},
        )
        assert read["steps"] == persisted
        contracts = read["step_contracts"]
        assert contracts[0]["input_contract"]["data_type_id"] == str(input_dt_id)
        assert contracts[0]["output_contract"]["data_type_id"] == str(output_dt_id)
        assert contracts[1]["declared_result_type"] == "typed"

    async def test_non_typed_contract_persists_without_data_type_id(
        self, internal_client, test_engine
    ):
        agent_type_id = await _seed_agent_type(
            test_engine,
            output_type=AgentOutputType.text,
            with_base_plan=True,
        )
        steps = [
            {
                "order": 1,
                "name": "Text step",
                "python_source": _SCRIPT,
                "input_contract": {"result_type": "text"},
                "output_contract": {"result_type": "text"},
            },
        ]
        result = await _call(
            internal_client,
            "generate-optimized-plan",
            {
                "agent_type_id": str(agent_type_id),
                "steps": steps,
                "fully_scripted": False,
                "status": "ready",
            },
        )
        assert result["status"] == "ready", result
        rows = await _plan_rows(test_engine, agent_type_id)
        assert rows[0].plan_steps[0]["output_contract"] == {
            "result_type": "text",
            "data_type_id": None,
        }

    async def test_legacy_plan_without_contracts_still_loads(
        self, internal_client, test_engine
    ):
        """An older plan without declared types reads unchanged (read-time
        compatibility — no migration)."""
        agent_type_id = await _seed_agent_type(
            test_engine, output_type=AgentOutputType.text, with_base_plan=True
        )
        SessionLocal = _session_factory(test_engine)
        async with SessionLocal() as session:
            base = (
                await session.execute(
                    select(AgentPlan).where(
                        AgentPlan.agent_type_id == agent_type_id
                    )
                )
            ).scalar_one()
            session.add(
                OptimizedImplementationPlan(
                    agent_type_id=agent_type_id,
                    agent_plan_id=base.id,
                    plan_steps=[{"order": 1, "name": "old step"}],
                    fully_scripted=False,
                )
            )
            await session.commit()

        read = await _call(
            internal_client,
            "get-optimized-implementation-plan",
            {"agent_type_id": str(agent_type_id)},
        )
        assert read["steps"] == [{"order": 1, "name": "old step"}]
        assert read["step_contracts"][0]["input_contract"] is None
        assert read["step_contracts"][0]["output_contract"] is None
        assert read["step_contracts"][0]["declared_result_type"] is None


# ── 4.7 — optimizer mission + mode prompts + tool descriptions ───────────────


class TestPromptContractGuidance:
    def test_command_mission_carries_contract_guidance(self):
        mission = OPTIMIZE_AND_VERIFY_COMMAND
        # The reference result + contract are the evidence.
        assert "reference_result" in mission
        assert "`contract`" in mission
        # Scriptable vs semantic bridge vocabulary.
        assert "SCRIPTABLE" in mission
        assert "SEMANTIC BRIDGE" in mission
        # The binding fully_scripted rule + resubmission guidance.
        assert "fully_scripted=false" in mission
        # The documented script return shape matches the declared contract.
        assert "'result'" in mission
        # No prompt instructs the optimizer to declare scriptability itself —
        # plan validation is the binding authority.
        assert "binding" in mission.lower()

    def test_optimization_conversation_rules_carry_contract_guidance(self):
        rules = OPTIMIZATION_CONVERSATION_RULES
        assert "reference_result" in rules
        assert "semantic bridge" in rules
        assert "fully_scripted" in rules
        assert "input_contract" in rules
        assert "output_contract" in rules
        assert "ONLY" in rules  # plan validation is the only authority

    def test_system_tool_descriptions_carry_contract_guidance(self):
        get_log = SystemToolRegistry.get("get_execution_log")
        assert get_log is not None
        assert "reference_result" in get_log.description
        assert "`contract`" in get_log.description
        assert "scriptable" in get_log.description
        assert "semantic bridge" in get_log.description

        generate_script = SystemToolRegistry.get("generate_script")
        assert generate_script is not None
        assert "'result'" in generate_script.description
        assert "declared output contract" in generate_script.description

        execute_script = SystemToolRegistry.get("execute_script")
        assert execute_script is not None
        assert "declared output contract" in execute_script.description
        assert "validation_error" in execute_script.description

        generate_plan = SystemToolRegistry.get("generate_optimized_plan")
        assert generate_plan is not None
        assert "input_contract" in generate_plan.description
        assert "output_contract" in generate_plan.description
        assert "ONLY" in generate_plan.description
        assert "semantic bridge" in generate_plan.description
        assert "fully_scripted=false" in generate_plan.description
