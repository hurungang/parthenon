"""Phase 3.8/3.9 — envelope facts persisted on session completion in CC.

Covers the done conditions:

* a completed session row carries the declared result type and validation
  status (explicit request fields and envelope-shaped payloads both work);
* a legacy payload-only client still completes with NULL facts (the type is
  derived at read time through the adapter, task 3.13);
* the operator-termination guard still refuses a late completion while
  recording the output and its envelope facts;
* a failed run with a (partial) failure envelope persists its facts;
* the result repository record derives ONE content type from the declared
  result type (typed/JSON → application/json, markdown → text/markdown,
  text → text/plain).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest

from app.db.models.agents import (
    AgentJobStatus,
    AgentType,
    AgentOutputType,
    AgentResultValidationStatus,
    AgentTerminationCategory,
)
from app.schemas.result_envelope import EnvelopeProducerPath


def _envelope_payload(
    *,
    result: object = "Hello world",
    result_type: str = "markdown",
    validation_status: str = "not_applicable",
    status: str = "completed",
    error: dict | None = None,
) -> dict:
    """A minimal serialised envelope as Agent Runtime persists it."""
    payload: dict = {
        "envelope_version": "agent-result/1",
        "status": status,
        "result_type": result_type,
        "result": result,
        "validation_status": validation_status,
        "contract": {"source": "none"},
        "producer": {
            "path": EnvelopeProducerPath.llm.value,
            "agent_type_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
        },
    }
    if error is not None:
        payload["error"] = error
    return payload


def _make_job(
    *,
    status: AgentJobStatus = AgentJobStatus.running,
    output_data: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        agent_type_id=uuid.uuid4(),
        status=status,
        started_at=datetime.now(timezone.utc),
        completed_at=None,
        error_message=None,
        output_data=output_data,
        termination_category=AgentTerminationCategory.none,
        stop_category=None,
        stop_reason=None,
        stop_details=None,
        result_type=None,
        result_validation_status=None,
        output_id=None,
        intervene_request_id=None,
        conversation_history=None,
    )


# ── Task 3.8 — post_session_result persists envelope facts ────────────────────


@pytest.mark.asyncio
async def test_result_endpoint_persists_explicit_envelope_facts():
    """Explicit ``result_type`` / ``validation_status`` request fields are
    persisted on the session row alongside the envelope payload."""
    from app.api.v1.internal.session_data import (
        SessionResultRequest,
        post_session_result,
    )

    job = _make_job()
    agent_type = SimpleNamespace(output_type=AgentOutputType.auto)
    db = AsyncMock()
    db.get = AsyncMock(
        side_effect=lambda model, key: agent_type if model is AgentType else job
    )
    envelope = _envelope_payload(result_type="markdown")

    with patch(
        "app.services.results.store.ResultStore.save", AsyncMock()
    ) as fake_save, patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        response = await post_session_result(
            session_id=job.id,
            body=SessionResultRequest(
                output_data=envelope,
                result_type="markdown",
                validation_status="not_applicable",
            ),
            db=db,
        )

    assert response.status == "completed"
    assert job.status == AgentJobStatus.completed
    assert job.result_type == AgentOutputType.markdown
    assert job.result_validation_status == AgentResultValidationStatus.not_applicable


@pytest.mark.asyncio
async def test_result_endpoint_reads_facts_from_envelope_payload():
    """A payload-only client that ships the serialised envelope (no explicit
    facts) still records the declared type — the envelope IS the payload."""
    from app.api.v1.internal.session_data import (
        SessionResultRequest,
        post_session_result,
    )

    job = _make_job()
    db = AsyncMock()
    db.get = AsyncMock(return_value=job)
    envelope = _envelope_payload(result_type="json", validation_status="not_applicable")

    with patch(
        "app.services.results.store.ResultStore.save", AsyncMock()
    ) as fake_save, patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        await post_session_result(
            session_id=job.id,
            body=SessionResultRequest(output_data=envelope),
            db=db,
        )

    assert job.result_type == AgentOutputType.json
    assert job.result_validation_status == AgentResultValidationStatus.not_applicable


@pytest.mark.asyncio
async def test_result_endpoint_legacy_payload_only_client_completes():
    """A legacy client sending only a business payload still completes; the
    row keeps NULL facts (the type is resolved at read time — task 3.13)."""
    from app.api.v1.internal.session_data import (
        SessionResultRequest,
        post_session_result,
    )

    job = _make_job()
    agent_type = SimpleNamespace(output_type=AgentOutputType.auto)
    db = AsyncMock()
    db.get = AsyncMock(
        side_effect=lambda model, key: agent_type if model is AgentType else job
    )

    with patch(
        "app.services.results.store.ResultStore.save", AsyncMock()
    ) as fake_save, patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        response = await post_session_result(
            session_id=job.id,
            body=SessionResultRequest(output_data={"result": "legacy body"}),
            db=db,
        )

    assert response.status == "completed"
    assert job.status == AgentJobStatus.completed
    assert job.output_data == {"result": "legacy body"}
    assert job.result_type is None
    assert job.result_validation_status is None


# ── Task 3.9 — one content type per result in the repository ─────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result_type", "expected_content_type"),
    [
        # Simplified vocabulary: typed is the only JSON-bearing declared type;
        # legacy json/markdown normalise to text (Phase 8 operator amendment).
        ("typed", "application/json"),
        ("json", "text/plain"),
        ("markdown", "text/plain"),
        ("text", "text/plain"),
    ],
)
async def test_repository_content_type_derived_from_declared_type(
    result_type: str, expected_content_type: str
):
    """The repository record's content type follows the envelope's declared
    result type — not the agent type's stored output type."""
    from app.api.v1.internal.session_data import (
        SessionResultRequest,
        post_session_result,
    )

    job = _make_job()
    agent_type = SimpleNamespace(output_type=AgentOutputType.auto)
    db = AsyncMock()
    db.get = AsyncMock(
        side_effect=lambda model, key: agent_type if model is AgentType else job
    )
    envelope = _envelope_payload(
        result={"field": "value"} if result_type in ("typed", "json") else "body text",
        result_type=result_type,
    )

    with patch(
        "app.services.results.store.ResultStore.save", AsyncMock()
    ) as fake_save, patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        await post_session_result(
            session_id=job.id,
            body=SessionResultRequest(output_data=envelope),
            db=db,
        )

    save_kwargs = fake_save.await_args.kwargs
    assert save_kwargs["content_type"] == expected_content_type
    # The repository is populated from the envelope's ``result`` (task 3.9).
    assert save_kwargs["payload"] == {"content": envelope["result"]}


@pytest.mark.asyncio
async def test_repository_content_type_falls_back_for_legacy_row():
    """A legacy payload-only client falls back to the agent type's stored
    output type for the content type (legacy rows only)."""
    from app.api.v1.internal.session_data import (
        SessionResultRequest,
        post_session_result,
    )

    job = _make_job()
    db = AsyncMock()
    # First get() → the job; second get() → the agent type (auto output type).
    agent_type = SimpleNamespace(output_type=AgentOutputType.auto)
    db.get = AsyncMock(
        side_effect=lambda model, key: agent_type if model is AgentType else job
    )

    with patch(
        "app.services.results.store.ResultStore.save", AsyncMock()
    ) as fake_save, patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        await post_session_result(
            session_id=job.id,
            body=SessionResultRequest(output_data={"result": "legacy text"}),
            db=db,
        )

    save_kwargs = fake_save.await_args.kwargs
    # Legacy auto resolves to text through the adapter.
    assert save_kwargs["content_type"] == "text/plain"


# ── Task 3.8 — update_session_status persists envelope facts ─────────────────


@pytest.mark.asyncio
async def test_status_completed_persists_envelope_facts():
    from app.api.v1.internal.session_data import (
        SessionStatusUpdateRequest,
        update_session_status,
    )

    job = _make_job()
    agent_type = SimpleNamespace(output_type=AgentOutputType.auto)
    db = AsyncMock()
    db.get = AsyncMock(
        side_effect=lambda model, key: agent_type if model is AgentType else job
    )
    envelope = _envelope_payload(result_type="markdown")

    with patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        response = await update_session_status(
            session_id=job.id,
            body=SessionStatusUpdateRequest(
                status="completed",
                output_data=envelope,
                result_type="markdown",
                validation_status="not_applicable",
            ),
            db=db,
        )

    assert response.status == "completed"
    assert job.result_type == AgentOutputType.markdown
    assert job.result_validation_status == AgentResultValidationStatus.not_applicable
    assert job.status == AgentJobStatus.completed


@pytest.mark.asyncio
async def test_status_failed_persists_failure_envelope_facts():
    """A failed run with a failure envelope records its declared type and
    verdict while the existing stop-field handling is unchanged."""
    from app.api.v1.internal.session_data import (
        SessionStatusUpdateRequest,
        update_session_status,
    )

    job = _make_job()
    db = AsyncMock()
    db.get = AsyncMock(return_value=job)
    failure = _envelope_payload(
        status="failed",
        result=None,
        result_type="typed",
        validation_status="not_applicable",
        error={"message": "boom", "category": "internal_error"},
    )

    with patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        await update_session_status(
            session_id=job.id,
            body=SessionStatusUpdateRequest(
                status="failed",
                output_data=failure,
                error_message="boom",
                stop_category="functional_failure",
                stop_reason="unexpected_exception",
                result_type="typed",
                validation_status="not_applicable",
            ),
            db=db,
        )

    assert job.status == AgentJobStatus.failed
    assert job.result_type == AgentOutputType.typed
    assert job.result_validation_status == AgentResultValidationStatus.not_applicable
    assert job.stop_category == "functional_failure"
    assert job.stop_reason == "unexpected_exception"


@pytest.mark.asyncio
async def test_termination_guard_refuses_late_completion_but_records_facts():
    """The operator-termination guard still refuses a late completion: the
    status and stop attribution stay untouched, the output AND its envelope
    facts are recorded."""
    from app.api.v1.internal.session_data import (
        SessionStatusUpdateRequest,
        update_session_status,
    )

    job = _make_job(
        status=AgentJobStatus.terminated,
    )
    job.termination_category = AgentTerminationCategory.user_requested
    job.stop_category = "user_action"
    job.stop_reason = "terminated_by_operator"
    job.stop_details = {"requested_by": "user-1"}
    db = AsyncMock()
    db.get = AsyncMock(return_value=job)
    envelope = _envelope_payload(result_type="markdown")

    with patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        response = await update_session_status(
            session_id=job.id,
            body=SessionStatusUpdateRequest(
                status="completed",
                output_data=envelope,
                result_type="markdown",
                validation_status="not_applicable",
            ),
            db=db,
        )

    assert response.status == "terminated"
    assert job.status == AgentJobStatus.terminated
    assert job.termination_category == AgentTerminationCategory.user_requested
    assert job.stop_category == "user_action"
    assert job.stop_reason == "terminated_by_operator"
    # The would-have-been output and its declared type are recorded.
    assert job.output_data == envelope
    assert job.result_type == AgentOutputType.markdown
    assert job.result_validation_status == AgentResultValidationStatus.not_applicable


@pytest.mark.asyncio
async def test_status_completed_legacy_payload_only_client():
    """A legacy client completing through the status endpoint with only a
    payload still completes; the row keeps NULL facts."""
    from app.api.v1.internal.session_data import (
        SessionStatusUpdateRequest,
        update_session_status,
    )

    job = _make_job()
    db = AsyncMock()
    db.get = AsyncMock(return_value=job)

    with patch(
        "app.api.v1.internal.session_data._dispatch_result_to_comm_hub",
        AsyncMock(),
    ):
        response = await update_session_status(
            session_id=job.id,
            body=SessionStatusUpdateRequest(
                status="completed",
                output_data={"result": "legacy"},
            ),
            db=db,
        )

    assert response.status == "completed"
    assert job.result_type is None
    assert job.result_validation_status is None
