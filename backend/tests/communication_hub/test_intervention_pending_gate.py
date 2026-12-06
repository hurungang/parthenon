"""Self-healing pending-intervention gate for the conversation WebSocket.

A confirmation that expires in Control Center never clears Communication
Hub's process-local active flag. The chat handler must re-check the persisted
activity so an expired card can never permanently block new messages.
"""
from __future__ import annotations

import uuid

import pytest

from app.api.ws.chat import ActiveSessionTracker, _intervention_still_pending


def test_active_session_tracker_exposes_send_to_session() -> None:
    """The InterventionRouter wiring depends on this classmethod.

    Regression: a misplaced helper nested ``send_to_session`` inside another
    function, so Communication Hub logged "Intervention Router initialization
    failed: type object 'ActiveSessionTracker' has no attribute 'send_to_session'"
    and approval cards were never delivered to connected chats.
    """
    assert hasattr(ActiveSessionTracker, "send_to_session")
    assert callable(ActiveSessionTracker.send_to_session)
    assert hasattr(ActiveSessionTracker, "has_pending_intervention")


class _FakeDataClient:
    def __init__(self, activity, *, raises: bool = False) -> None:
        self.activity = activity
        self.raises = raises
        self.calls: list[uuid.UUID] = []

    async def get_conversation_activity(self, conv_session_id):  # noqa: ANN001
        self.calls.append(conv_session_id)
        if self.raises:
            raise RuntimeError("cc unavailable")
        return self.activity


@pytest.mark.asyncio
async def test_no_data_client_keeps_the_gate() -> None:
    assert await _intervention_still_pending(None, str(uuid.uuid4())) is True


@pytest.mark.asyncio
async def test_idle_session_is_not_pending() -> None:
    client = _FakeDataClient(None)
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is False


@pytest.mark.asyncio
async def test_terminal_activity_is_not_pending() -> None:
    client = _FakeDataClient(
        {
            "state": "waiting_for_human",
            "active_resume_id": "resume-1",
            "is_terminal": True,
        }
    )
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is False


@pytest.mark.asyncio
async def test_live_waiting_activity_is_pending() -> None:
    client = _FakeDataClient(
        {
            "state": "waiting_for_human",
            "active_resume_id": "resume-1",
            "is_terminal": False,
        }
    )
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is True


@pytest.mark.asyncio
async def test_waiting_without_a_live_resume_is_not_pending() -> None:
    client = _FakeDataClient(
        {
            "state": "waiting_for_human",
            "active_resume_id": None,
            "is_terminal": False,
        }
    )
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is False


@pytest.mark.asyncio
async def test_non_waiting_state_is_not_pending() -> None:
    client = _FakeDataClient(
        {"state": "timed_out", "active_resume_id": None, "is_terminal": True}
    )
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is False


@pytest.mark.asyncio
async def test_read_failure_keeps_the_gate_closed() -> None:
    client = _FakeDataClient(None, raises=True)
    assert await _intervention_still_pending(client, str(uuid.uuid4())) is True
