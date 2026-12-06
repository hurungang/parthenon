"""Phase 3.10 — envelopes for failed runs.

Covers the done conditions:

* a GuardrailStop persists a failed envelope (declared result type, error
  category ``guardrail_stop``, NO result) while the existing
  ``stop_category``/``stop_reason``/``stop_details`` attribution is sent
  unchanged;
* a model-availability block maps to the provider/guardrail error families;
* an unexpected exception persists a failed envelope with the internal-error
  category — no failure path synthesises a payload;
* a failed envelope produced by the loop itself is relayed through the
  failure path (``mark_session_failed`` with the envelope attached).
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest

from app.schemas.result_envelope import (
    EnvelopeErrorCategory,
    EnvelopeProducerPath,
    EnvelopeStatus,
)
from app.services.agents.guardrails import GuardrailStop
from app.services.agents.io_contract import build_result_envelope
from app.services.agents.runtime_executor import (
    AgentRuntimeExecutor,
    _loop_producer,
)


def _context(*, stored_result_type: str = "text") -> dict[str, Any]:
    return {
        "agent_type_id": str(uuid.uuid4()),
        "agent_type_slug": "writer",
        "contract": {
            "declared_result_type": stored_result_type,
            "conversational": False,
            "stored_result_type": stored_result_type,
            "input_contract": {"source": "none", "enforced": False},
            "output_contract": {"source": "none", "enforced": False},
            "input_boundary": "not_a_boundary",
            "output_boundary": "semantic",
            "legacy": False,
            "legacy_reasons": [],
        },
    }


def _stub_execution(event_loop, executor: AgentRuntimeExecutor) -> None:
    """Stub the pre-execution plumbing so ``run`` reaches the loop."""
    import app.agent_runtime.comm_hub_client as comm_hub_module
    import app.services.agents.execution_logging_callback as exec_log_module
    import app.services.agents.guardrail_callback as guardrail_cb_module

    event_loop.setattr(
        executor, "_build_guardrail_state", lambda *a, **kw: SimpleNamespace()
    )
    event_loop.setattr(
        executor, "_precheck_delegation_graph", AsyncMock()
    )
    event_loop.setattr(
        executor, "_preflight_model_availability", AsyncMock()
    )
    event_loop.setattr(guardrail_cb_module, "GuardrailCallback", lambda **kw: SimpleNamespace())
    event_loop.setattr(
        exec_log_module, "ExecutionLoggingCallback", lambda **kw: SimpleNamespace()
    )
    event_loop.setattr(
        comm_hub_module,
        "CommHubToolClient",
        lambda: SimpleNamespace(set_certificate=lambda *a: None),
    )


@pytest.mark.asyncio
async def test_guardrail_stop_persists_failed_envelope_with_stop_attribution(
    monkeypatch,
) -> None:
    executor = AgentRuntimeExecutor()
    session_id = uuid.uuid4()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())

    stop = GuardrailStop(
        reason="iteration_limit_exceeded",
        message="Iteration budget exhausted",
        details={"iterations": 24},
    )

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor, "_run_task_loop_ar", AsyncMock(side_effect=stop)
    )

    await executor.run(session_id, data_client)

    data_client.mark_session_failed.assert_awaited_once()
    args, kwargs = data_client.mark_session_failed.await_args
    assert args[0] == session_id
    assert args[1] == "Iteration budget exhausted"
    # Existing stop attribution is unchanged.
    assert kwargs["stop_category"] == "guardrail_stop"
    assert kwargs["stop_reason"] == "iteration_limit_exceeded"
    assert kwargs["stop_details"] == {"iterations": 24}
    # The failure envelope: declared type, guardrail category, NO result.
    envelope = kwargs["envelope"]
    assert envelope is not None
    assert envelope.status == EnvelopeStatus.failed
    assert envelope.result is None
    assert envelope.error is not None
    assert envelope.error.category == EnvelopeErrorCategory.guardrail_stop
    assert envelope.error.message == "Iteration budget exhausted"
    assert envelope.error.stop_reason == "iteration_limit_exceeded"
    assert envelope.result_type.value == "text"
    assert envelope.contract.source.value == "none"


@pytest.mark.asyncio
async def test_model_availability_block_maps_to_provider_error(monkeypatch) -> None:
    from app.services.agents.guardrails import ModelAvailabilityBlockedError

    executor = AgentRuntimeExecutor()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor,
        "_preflight_model_availability",
        AsyncMock(
            side_effect=ModelAvailabilityBlockedError(
                message="vendor disabled",
                blocked_by="vendor_disabled",
                disabled_reason="off",
            )
        ),
    )

    await executor.run(uuid.uuid4(), data_client)

    data_client.mark_session_failed.assert_awaited_once()
    kwargs = data_client.mark_session_failed.await_args.kwargs
    envelope = kwargs["envelope"]
    assert envelope.error.category == EnvelopeErrorCategory.provider_error
    assert kwargs["stop_category"] == "guardrail_stop"
    assert kwargs["stop_reason"] == "vendor_disabled"


@pytest.mark.asyncio
async def test_unexpected_exception_persists_internal_error_envelope(
    monkeypatch,
) -> None:
    executor = AgentRuntimeExecutor()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor,
        "_run_task_loop_ar",
        AsyncMock(side_effect=ValueError("loop exploded")),
    )

    await executor.run(uuid.uuid4(), data_client)

    data_client.mark_session_failed.assert_awaited_once()
    args, kwargs = data_client.mark_session_failed.await_args
    assert "ValueError" in args[1]
    envelope = kwargs["envelope"]
    assert envelope.status == EnvelopeStatus.failed
    assert envelope.result is None  # no failure path synthesises a payload
    assert envelope.error.category == EnvelopeErrorCategory.internal_error
    assert kwargs["stop_category"] == "functional_failure"


@pytest.mark.asyncio
async def test_failed_loop_envelope_is_relayed_through_failure_path(
    monkeypatch,
) -> None:
    """A loop that RETURNS a failed envelope completes via the failure path —
    the envelope itself is persisted (no double-shaped error)."""
    from app.schemas.result_envelope import EnvelopeError, ResultEnvelope

    failed = build_result_envelope(
        status=EnvelopeStatus.failed,
        result_type="text",
        error=EnvelopeError(
            message="incomplete loop", category=EnvelopeErrorCategory.provider_error
        ),
        producer=_loop_producer(
            path=EnvelopeProducerPath.llm,
            agent_type_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
        ),
    )
    assert isinstance(failed, ResultEnvelope)

    executor = AgentRuntimeExecutor()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor, "_run_task_loop_ar", AsyncMock(return_value=failed)
    )

    await executor.run(uuid.uuid4(), data_client)

    # Completion must NOT run; the failure path relays the loop's envelope.
    data_client.mark_session_completed.assert_not_awaited()
    data_client.mark_session_failed.assert_awaited_once()
    args, kwargs = data_client.mark_session_failed.await_args
    assert args[1] == "incomplete loop"
    assert kwargs["envelope"] is failed
    assert kwargs["stop_category"] == "functional_failure"


@pytest.mark.asyncio
async def test_terminated_run_keeps_operator_attribution(monkeypatch) -> None:
    """Termination attribution is NOT altered: the run-level handlers never
    overwrite an operator termination (the terminal-state guard in Control
    Center is exercised in the persistence suite)."""
    executor = AgentRuntimeExecutor()
    session_id = uuid.uuid4()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor,
        "_run_task_loop_ar",
        AsyncMock(
            side_effect=GuardrailStop(
                reason="cycle_detected", message="cycle", details={}
            )
        ),
    )

    await executor.run(session_id, data_client)

    # The run reports guardrail_stop with its own attribution; no handler
    # synthesises a "terminated" status or rewrites the stop category to a
    # termination family.
    kwargs = data_client.mark_session_failed.await_args.kwargs
    assert kwargs["stop_category"] != "terminated"
    assert kwargs["envelope"].error.category == EnvelopeErrorCategory.guardrail_stop


@pytest.mark.asyncio
async def test_successful_run_persists_envelope_and_declared_type(
    monkeypatch,
) -> None:
    """For contrast: a successful loop envelope goes through the completion
    path with the envelope and its facts (3.8 sender side)."""
    envelope = build_result_envelope(
        status=EnvelopeStatus.completed,
        result_type="text",
        result="# done",
        producer=_loop_producer(
            path=EnvelopeProducerPath.llm,
            agent_type_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
        ),
    )

    executor = AgentRuntimeExecutor()
    data_client = AsyncMock()
    data_client.get_session = AsyncMock(
        return_value={"agent_type_id": str(uuid.uuid4())}
    )
    data_client.get_agent_context = AsyncMock(return_value=_context())
    data_client.log_execution_event = AsyncMock()

    _stub_execution(monkeypatch, executor)
    monkeypatch.setattr(
        executor, "_persist_typed_output_from_envelope", AsyncMock()
    )
    monkeypatch.setattr(
        executor, "_run_task_loop_ar", AsyncMock(return_value=envelope)
    )

    await executor.run(uuid.uuid4(), data_client)

    data_client.mark_session_completed.assert_awaited_once()
    args, _kwargs = data_client.mark_session_completed.await_args
    assert args[0] is not None
    assert args[1] is envelope
    data_client.mark_session_failed.assert_not_awaited()


def test_agent_job_flags_optimization_command_runs():
    """List/detail surfaces can flag optimization sessions without the mission."""
    from app.db.models.agents import AgentJob

    assert AgentJob(input_data={"__command": "optimize-and-verify"}).is_optimization
    assert not AgentJob(input_data={"message": "book a flight"}).is_optimization
    assert not AgentJob(input_data=None).is_optimization


@pytest.mark.asyncio
async def test_command_run_never_validates_or_persists_business_output():
    """An optimization run's final status report is NOT a business result."""
    envelope = build_result_envelope(
        status=EnvelopeStatus.completed,
        result_type="typed",
        result={"value": "optimization finished — plan is ready"},
        contract={"data_type_id": str(uuid.uuid4()), "data_type_name": "out"},
        producer=_loop_producer(
            path=EnvelopeProducerPath.llm,
            agent_type_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
        ),
    )
    executor = AgentRuntimeExecutor()
    data_client = AsyncMock()

    await executor._persist_typed_output_from_envelope(
        envelope=envelope,
        context={"output_data_type_id": str(uuid.uuid4())},
        job_data={
            "agent_type_id": str(uuid.uuid4()),
            "input_data": {"__command": "optimize-and-verify"},
        },
        session_id=uuid.uuid4(),
        data_client=data_client,
    )

    data_client.validate_typed_output.assert_not_awaited()
    data_client.persist_typed_output.assert_not_awaited()
    assert envelope.validation_status.value == "not_applicable"


def test_script_result_envelope_unwraps_the_script_result_wrapper():
    """Scripts return {'result': value}; the envelope records the business value."""
    from app.agent_runtime.scripts.dispatch import _script_result_envelope

    envelope = _script_result_envelope(
        snapshot=None,
        result={"result": "hello from the script"},
        agent_type_id=str(uuid.uuid4()),
        session_id=str(uuid.uuid4()),
        script_version_id=None,
        plan_id=None,
        telemetry={},
    )

    assert envelope.result == "hello from the script"


@pytest.mark.asyncio
async def test_shared_typed_output_persistence_creates_and_links_output():
    """Both execution paths create the AgentOutput via one shared helper."""
    from app.agent_runtime.typed_output import persist_typed_output_from_envelope

    envelope = build_result_envelope(
        status=EnvelopeStatus.completed,
        result_type="typed",
        result={"pnr": "ABC123"},
        contract={"data_type_id": str(uuid.uuid4()), "data_type_name": "booking"},
        producer=_loop_producer(
            path=EnvelopeProducerPath.fully_scripted,
            agent_type_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
        ),
    )
    data_client = AsyncMock()
    data_client.validate_typed_output = AsyncMock(
        return_value={"valid": True, "errors": []}
    )
    data_client.persist_typed_output = AsyncMock(
        return_value={"id": str(uuid.uuid4())}
    )

    await persist_typed_output_from_envelope(
        envelope=envelope,
        session_id=uuid.uuid4(),
        agent_type_id=uuid.uuid4(),
        data_client=data_client,
    )

    assert envelope.validation_status.value == "valid"
    assert envelope.contract.typed_output_id is not None
    data_client.persist_typed_output.assert_awaited_once()
