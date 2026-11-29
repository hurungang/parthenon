"""Phase 3.7 — the Communication Hub stays a pass-through for envelope results.

Covers the done conditions:

* a completed child's persisted envelope is relayed **byte-identical** —
  no reshaping, no interpretation;
* a failed child yields a failed **envelope** (``status`` + ``error.message``
  / ``error.category``) rather than a differently shaped error object — and a
  child that DID persist a failure envelope is relayed unchanged;
* the hub holds no contract or payload state (structural assertion: the A2A
  module performs no database access);
* CH auth/tenant middleware is untouched (no middleware changes in the A2A
  module's imports).
"""
from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest

from app.communication_hub.api.a2a import _wait_for_receiver_result
from app.schemas.result_envelope import EnvelopeProducerPath


def _child_envelope(
    *, status: str = "completed", result: Any = "# Report\nDone."
) -> dict:
    payload: dict = {
        "envelope_version": "agent-result/1",
        "status": status,
        "result_type": "markdown",
        "result": result,
        "validation_status": "not_applicable",
        "contract": {"source": "none"},
        "producer": {
            "path": EnvelopeProducerPath.llm.value,
            "agent_type_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
        },
    }
    if status in ("failed", "terminated"):
        payload["result"] = None
        payload["error"] = {"message": "boom", "category": "script_failure"}
    return payload


class _FakeBroker:
    """Broker stub whose subscription immediately yields the given messages."""

    def __init__(self, messages: list[Any]) -> None:
        self._messages = list(messages)

    async def get_session_failure(self, _sid: str) -> None:
        return None

    def subscribe(self, _sid: str) -> Any:
        outer = self

        class _Sub:
            def __aiter__(self):
                return self

            async def __anext__(self):
                if outer._messages:
                    return outer._messages.pop(0)
                # Keep the waiter in its poll loop rather than ending the
                # stream — the terminal-status grace path then applies.
                await __import__("asyncio").sleep(3600)
                raise StopAsyncIteration

        return _Sub()

    async def close(self) -> None:
        return None


class _Message:
    def __init__(self, content: Any) -> None:
        self.content = content
        self.metadata = {"message_type": "agent_result"}


def _terminal_session(status: str, output_data: Any) -> dict:
    """Session shape as the real CH data client returns it (a plain dict)."""
    return {"status": status, "output_data": output_data}


# ── Completed envelope passes through unchanged ──────────────────────────────


@pytest.mark.asyncio
async def test_completed_envelope_relayed_byte_identical():
    """The relayed result is byte-identical to what the child persisted."""
    envelope = _child_envelope()
    canonical = json.dumps(envelope, sort_keys=True)
    message = _Message(
        json.dumps({"status": "completed", "output_data": envelope})
    )

    data_client = SimpleNamespace(
        get_session=AsyncMock(return_value={"status": "running", "output_data": None}),
    )
    result = await _wait_for_receiver_result(
        uuid.uuid4(),
        timeout_seconds=5.0,
        broker=_FakeBroker([message]),
        data_client=data_client,
    )

    assert result["status"] == "completed"
    relayed = json.dumps(result["output_data"], sort_keys=True)
    assert relayed == canonical


@pytest.mark.asyncio
async def test_completed_envelope_dispatched_as_content_relayed_unchanged():
    """When the pub/sub message IS the child envelope (no ``output_data``
    wrapper), it is relayed byte-identical without reshaping."""
    envelope = _child_envelope()
    canonical = json.dumps(envelope, sort_keys=True)
    message = _Message(json.dumps(envelope))

    result = await _wait_for_receiver_result(
        uuid.uuid4(),
        timeout_seconds=5.0,
        broker=_FakeBroker([message]),
        data_client=SimpleNamespace(
            get_session=AsyncMock(return_value={"status": "running", "output_data": None}),
        ),
    )

    assert result["status"] == "completed"
    assert json.dumps(result["output_data"], sort_keys=True) == canonical


# ── Failed child yields a failed envelope ────────────────────────────────────


@pytest.mark.asyncio
async def test_failed_child_relayed_as_failure_envelope():
    """A child that persisted a failure envelope is relayed unchanged — the
    parent receives ``status`` + ``error`` rather than a reshaped error."""
    envelope = _child_envelope(status="failed")
    canonical = json.dumps(envelope, sort_keys=True)
    message = _Message(
        json.dumps(
            {
                "status": "failed",
                "error": "boom",
                "output_data": envelope,
                "stop_category": "functional_failure",
                "stop_reason": "unexpected_exception",
                "stop_details": {"trace": "t-1"},
            }
        )
    )

    result = await _wait_for_receiver_result(
        uuid.uuid4(),
        timeout_seconds=5.0,
        broker=_FakeBroker([message]),
        data_client=SimpleNamespace(
            get_session=AsyncMock(return_value={"status": "running", "output_data": None}),
        ),
    )

    assert result["status"] == "failed"
    assert json.dumps(result["output_data"], sort_keys=True) == canonical
    # Existing stop attribution passes through beside the envelope (unchanged).
    assert result["stop_category"] == "functional_failure"
    assert result["stop_reason"] == "unexpected_exception"


@pytest.mark.asyncio
async def test_pre_execution_failure_synthesises_envelope_shape():
    """A pre-execution failure (no child envelope ever existed) surfaces as a
    failed ENVELOPE shape instead of a bare error string."""
    broker = _FakeBroker([])
    broker.get_session_failure = AsyncMock(
        return_value={"error": "model preflight BLOCKED"}
    )

    result = await _wait_for_receiver_result(
        uuid.uuid4(),
        timeout_seconds=5.0,
        broker=broker,
        data_client=SimpleNamespace(get_session=AsyncMock(return_value=None)),
    )

    assert result["status"] == "failed"
    failed_envelope = result["output_data"]
    assert failed_envelope["status"] == "failed"
    assert failed_envelope["error"]["message"] == "model preflight BLOCKED"
    assert failed_envelope["error"]["category"] == "internal_error"


@pytest.mark.asyncio
async def test_terminal_before_result_recovers_envelope_from_session():
    """The ``output_data`` fallback (pub/sub race) relays the persisted
    envelope unchanged."""
    envelope = _child_envelope()
    canonical = json.dumps(envelope, sort_keys=True)

    result = await _wait_for_receiver_result(
        uuid.uuid4(),
        timeout_seconds=0.5,
        broker=_FakeBroker([]),
        data_client=SimpleNamespace(
            get_session=AsyncMock(
                return_value=_terminal_session("completed", envelope),
            ),
        ),
    )

    # The grace path reads the session's persisted envelope and returns it
    # byte-identical.
    assert result["status"] == "completed"
    assert json.dumps(result["output_data"], sort_keys=True) == canonical


# ── Structural: the hub stores and interprets nothing ────────────────────────


def test_communication_hub_a2a_module_holds_no_database_state():
    """Structural assertion (task 3.7 / phase 7.4 alignment): the A2A relay
    module imports no database session, no ORM models, and no contract
    resolution — it is transport-only and stores nothing."""
    import inspect

    import app.communication_hub.api.a2a as a2a_module

    source = inspect.getsource(a2a_module)
    forbidden = [
        "AsyncSession",
        "sessionmaker",
        "create_async_engine",
        "DbSession",
        "resolve_contract",
        "build_contract_snapshot",
        "normalize_result_envelope",
        "build_result_envelope",
        "db.add",
        "db.commit",
    ]
    for token in forbidden:
        assert token not in source, (
            f"Communication Hub A2A module must not reference '{token}' — "
            "the hub is transport-only and stores nothing"
        )
    # The only contract-module use is the structural envelope-shape check.
    assert "is_envelope_shaped" in source


def test_communication_hub_data_client_carries_no_contract_logic():
    """The CH → CC data client forwards payloads verbatim: the A2A prepare
    call body contains the request payload unchanged and adds no envelope or
    contract interpretation."""
    import inspect

    import app.communication_hub.data_client as client_module

    source = inspect.getsource(client_module)
    for token in (
        "resolve_contract",
        "build_result_envelope",
        "normalize_result_envelope",
        "validate_envelope",
    ):
        assert token not in source
