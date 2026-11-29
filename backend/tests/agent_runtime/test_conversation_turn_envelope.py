"""Phase 3.11 — internal-only envelopes for conversational turns.

Covers the done conditions:

* a conversational turn builds an envelope with ``result_type`` fixed to
  ``text``, no data-type contract (``contract.source = none``) and
  ``producer.path = conversational``;
* the envelope is recorded in **logs/diagnostics only** — the returned turn
  tuple is byte-identical to the pre-change behaviour;
* a failed turn (timeout, guardrail stop, unexpected exception) records a
  failed envelope with the mapped error category and NO result;
* conversation durability and suppression bookkeeping are untouched.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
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
from app.services.agents import runtime_executor as executor_module
from app.services.agents.io_contract import ContractSource
from app.services.agents.runtime_executor import (
    AgentRuntimeExecutor,
    _conversation_turn_envelope,
    _log_conversation_turn_envelope,
)


# ── Envelope shape ────────────────────────────────────────────────────────────


def test_conversational_envelope_is_text_with_conversational_producer():
    envelope = _conversation_turn_envelope(
        agent_type_id=uuid.uuid4(),
        conv_session_id=uuid.uuid4(),
        status=EnvelopeStatus.completed,
        result="Here is **the answer**.",
    )

    assert envelope is not None
    assert envelope.result_type.value == "text"
    assert envelope.status == EnvelopeStatus.completed
    assert envelope.result == "Here is **the answer**."
    assert envelope.validation_status.value == "not_applicable"
    # No data-type contract: conversational agents carry none.
    assert envelope.contract.source is ContractSource.none
    assert envelope.contract.data_type_id is None
    assert envelope.producer.path == EnvelopeProducerPath.conversational
    assert envelope.error is None


@pytest.mark.parametrize(
    ("category", "status"),
    [
        (EnvelopeErrorCategory.timeout, EnvelopeStatus.failed),
        (EnvelopeErrorCategory.guardrail_stop, EnvelopeStatus.failed),
        (EnvelopeErrorCategory.internal_error, EnvelopeStatus.failed),
    ],
)
def test_failed_conversational_envelope_has_error_and_no_result(
    category: EnvelopeErrorCategory, status: EnvelopeStatus
):
    envelope = _conversation_turn_envelope(
        agent_type_id=uuid.uuid4(),
        conv_session_id=uuid.uuid4(),
        status=status,
        message="turn exploded",
        category=category,
    )

    assert envelope.status == EnvelopeStatus.failed
    assert envelope.result is None
    assert envelope.error is not None
    assert envelope.error.category == category
    assert envelope.error.message == "turn exploded"
    # The declared type stays text even for failures (no contract).
    assert envelope.result_type.value == "text"
    assert envelope.producer.path == EnvelopeProducerPath.conversational


def test_failed_conversational_envelope_keeps_stop_attribution():
    envelope = _conversation_turn_envelope(
        agent_type_id=uuid.uuid4(),
        conv_session_id=uuid.uuid4(),
        status=EnvelopeStatus.failed,
        message="iteration budget exhausted",
        category=EnvelopeErrorCategory.guardrail_stop,
    )
    assert envelope is not None and envelope.error is not None
    envelope.error.stop_reason = "iteration_limit_exceeded"
    envelope.error.stop_details = {"iterations": 24}
    assert envelope.error.stop_reason == "iteration_limit_exceeded"
    assert envelope.error.stop_details == {"iterations": 24}


# ── Logged, not returned: turn behaviour unchanged ────────────────────────────


def test_turn_envelope_is_recorded_in_logs_only(caplog):
    envelope = _conversation_turn_envelope(
        agent_type_id=uuid.uuid4(),
        conv_session_id=uuid.uuid4(),
        status=EnvelopeStatus.completed,
        result="reply",
    )
    with caplog.at_level(logging.INFO, logger="app.services.agents.runtime_executor"):
        _log_conversation_turn_envelope(envelope, "conv-1", "completed")

    assert any("Conversation turn envelope (internal)" in r.message for r in caplog.records)
    record = next(r for r in caplog.records if "Conversation turn envelope" in r.message)
    assert "status=completed" in record.getMessage()
    assert "result_type=text" in record.getMessage()
    assert "producer_path=conversational" in record.getMessage()
    payload = json.loads(record.getMessage().split("envelope=")[1])
    assert payload["result_type"] == "text"


def test_turn_envelope_logging_survives_none(caplog):
    """A None envelope (build failure) logs nothing and raises nothing."""
    _log_conversation_turn_envelope(None, "conv-2", "completed")
    assert not any("Conversation turn envelope" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_turn_wrapper_returns_tuple_unchanged_and_logs_completed(caplog):
    """A completed turn returns the exact tuple the inner body produced —
    the envelope is only logged."""
    executor = AgentRuntimeExecutor(data_client=AsyncMock())
    expected = ("the reply", {"token_usage_current_session": 10}, [{"status": "x"}])
    inner_envelope_logged: list = []

    with patch.object(
        executor,
        "_execute_conversation_turn_from_context_inner",
        new=AsyncMock(return_value=expected),
    ):
        with patch.object(
            executor_module,
            "_log_conversation_turn_envelope",
            side_effect=lambda env, sid, outcome: inner_envelope_logged.append(
                (env, outcome)
            ),
        ):
            result = await executor._run_conversation_turn(
                agent_type_id=uuid.uuid4(),
                agent_context={},
                model_config={"provider_type": "openai"},
                messages=[{"role": "user", "content": "hi"}],
                conv_session_id=uuid.uuid4(),
                cert_path=None,
                key_path=None,
                status_event_callback=None,
                turn_idempotency_key="key",
                resume_payload=None,
                resume_value=None,
            )

    assert result == expected
    assert len(inner_envelope_logged) == 0  # success is logged INSIDE the inner body


@pytest.mark.asyncio
async def test_turn_wrapper_logs_failed_envelope_on_unexpected_error(caplog):
    """An unexpected exception records a failed envelope (internal_error)
    before propagating — the chat transport behaviour is unchanged."""
    executor = AgentRuntimeExecutor(data_client=AsyncMock())
    conv_session_id = uuid.uuid4()
    logged: list = []

    with patch.object(
        executor,
        "_execute_conversation_turn_from_context_inner",
        new=AsyncMock(side_effect=RuntimeError("model burned down")),
    ):
        with patch.object(
            executor_module,
            "_log_conversation_turn_envelope",
            side_effect=lambda env, sid, outcome: logged.append((env, outcome)),
        ):
            with pytest.raises(RuntimeError):
                await executor._run_conversation_turn(
                    agent_type_id=uuid.uuid4(),
                    agent_context={},
                    model_config={"provider_type": "openai"},
                    messages=[{"role": "user", "content": "hi"}],
                    conv_session_id=conv_session_id,
                    cert_path=None,
                    key_path=None,
                    status_event_callback=None,
                    turn_idempotency_key="key",
                    resume_payload=None,
                    resume_value=None,
                )

    assert len(logged) == 1
    envelope, outcome = logged[0]
    assert outcome == "error"
    assert envelope.status == EnvelopeStatus.failed
    assert envelope.error.category == EnvelopeErrorCategory.internal_error
    assert "RuntimeError" in envelope.error.message
    assert envelope.result is None
    assert envelope.producer.path == EnvelopeProducerPath.conversational
    assert envelope.producer.session_id == conv_session_id


@pytest.mark.asyncio
async def test_turn_wrapper_logs_failed_envelope_on_guardrail_stop():
    """A guardrail stop records a failed envelope with the guardrail category
    and the stop attribution — the exception still propagates unchanged."""
    from app.services.agents.guardrails import GuardrailStop

    executor = AgentRuntimeExecutor(data_client=AsyncMock())
    logged: list = []
    stop = GuardrailStop(
        reason="iteration_limit_exceeded",
        message="stopped",
        details={"iterations": 10},
    )

    with patch.object(
        executor,
        "_execute_conversation_turn_from_context_inner",
        new=AsyncMock(side_effect=stop),
    ):
        with patch.object(
            executor_module,
            "_log_conversation_turn_envelope",
            side_effect=lambda env, sid, outcome: logged.append((env, outcome)),
        ):
            with pytest.raises(GuardrailStop):
                await executor._run_conversation_turn(
                    agent_type_id=uuid.uuid4(),
                    agent_context={},
                    model_config={"provider_type": "openai"},
                    messages=[{"role": "user", "content": "hi"}],
                    conv_session_id=uuid.uuid4(),
                    cert_path=None,
                    key_path=None,
                    status_event_callback=None,
                    turn_idempotency_key="key",
                    resume_payload=None,
                    resume_value=None,
                )

    envelope, outcome = logged[0]
    assert outcome == "guardrail_stop"
    assert envelope.error.category == EnvelopeErrorCategory.guardrail_stop
    assert envelope.error.stop_reason == "iteration_limit_exceeded"


@pytest.mark.asyncio
async def test_turn_suppression_flag_restored_after_error():
    """Execution-log suppression is restored even when the turn fails —
    task runs are unaffected (conversation durability bookkeeping intact)."""
    executor = AgentRuntimeExecutor(data_client=AsyncMock())
    assert getattr(executor, "_suppress_execution_log_shipping", False) is False

    with patch.object(
        executor,
        "_execute_conversation_turn_from_context_inner",
        new=AsyncMock(side_effect=ValueError("x")),
    ):
        with pytest.raises(ValueError):
            await executor._run_conversation_turn(
                agent_type_id=uuid.uuid4(),
                agent_context={},
                model_config={"provider_type": "openai"},
                messages=[{"role": "user", "content": "hi"}],
                conv_session_id=uuid.uuid4(),
                cert_path=None,
                key_path=None,
                status_event_callback=None,
                turn_idempotency_key="key",
                resume_payload=None,
                resume_value=None,
            )

    assert getattr(executor, "_suppress_execution_log_shipping", False) is False
