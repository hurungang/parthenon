"""Phase 3.6 — the envelope and declared result type through delegation hand-offs.

Covers the done conditions:

* a delegated **markdown** child reaches the parent as the child's envelope
  with ``result_type=markdown`` (not a bare dump of ``output_data``);
* a delegated **typed** child carries the data-type identity in the envelope
  contract;
* the ``tool_response`` delegation log event carries ``result_type`` /
  ``declared_type`` so parents and the optimizer can classify the boundary
  without payload inspection;
* a failed child relays its failure envelope (task 3.7 alignment);
* an input that violates the child's resolved input contract is rejected by
  Control Center with field-level errors BEFORE any child session is created
  or executed;
* existing delegation logging events (``delegation_started`` /
  ``delegation_waiting`` / ``delegation_resumed``) are unchanged.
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

from app.schemas.result_envelope import EnvelopeProducerPath
from app.services.agents.langchain_tool_wrapper import (
    build_langchain_tools_for_ar_path,
)
from app.services.agents.runtime_executor import AgentRuntimeExecutor


def _child_envelope(
    *,
    result: Any = "# Child report\nDone.",
    result_type: str = "markdown",
    data_type: dict | None = None,
    status: str = "completed",
) -> dict:
    contract: dict = {"source": "none"}
    if data_type is not None:
        contract = {"source": "data_type", **data_type}
    payload: dict = {
        "envelope_version": "agent-result/1",
        "status": status,
        "result_type": result_type,
        "result": result,
        "validation_status": (
            "valid" if result_type == "typed" else "not_applicable"
        ),
        "contract": contract,
        "producer": {
            "path": EnvelopeProducerPath.llm.value,
            "agent_type_id": str(uuid.uuid4()),
            "session_id": str(uuid.uuid4()),
        },
    }
    if status == "failed":
        payload["result"] = None
        payload["error"] = {"message": "child exploded", "category": "internal_error"}
    return payload


def _delegation_tool_definition(slug: str = "child") -> dict:
    return {
        "type": "function",
        "function": {
            "name": f"agent__{slug}",
            "description": "Delegate work to the child agent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "request_payload": {
                        "type": "object",
                        "description": "Payload for the delegated agent",
                    },
                    "session_link_id": {"type": "string"},
                },
            },
        },
    }


def _build_delegation_tool(comm_hub_client: Any, data_client: Any) -> Any:
    tools = build_langchain_tools_for_ar_path(
        tool_definitions=[_delegation_tool_definition()],
        comm_hub_client=comm_hub_client,
        data_client=data_client,
        session_id=str(uuid.uuid4()),
        agent_type_id=str(uuid.uuid4()),
        role_id="",
        guardrail_state=None,
    )
    delegation = [t for t in tools if t.name.startswith("agent__")]
    assert delegation, "delegation tool not built"
    return delegation[0]


def _delegation_events(data_client: Any) -> dict[str, list[dict]]:
    events: dict[str, list[dict]] = {}
    for call in data_client.log_execution_event.await_args_list:
        kwargs = call.kwargs
        events.setdefault(kwargs.get("event_type"), []).append(kwargs)
    return events


# ── The parent receives the child envelope ────────────────────────────────────


@pytest.mark.asyncio
async def test_delegated_markdown_child_returns_envelope_with_declared_type():
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": str(uuid.uuid4())}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={
                "status": "completed",
                "output_data": _child_envelope(result_type="markdown"),
            }
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())
    tool = _build_delegation_tool(comm_hub_client, data_client)

    response = await tool.coroutine(request_payload={"task": "write a summary"})

    delivered = json.loads(response)
    # The parent sees the child's ENVELOPE — status, declared result type,
    # result, contract and producer — not a bare payload dump.
    assert delivered["envelope_version"] == "agent-result/1"
    assert delivered["result_type"] == "markdown"
    assert delivered["result"] == "# Child report\nDone."
    assert delivered["producer"]["path"] == EnvelopeProducerPath.llm.value


@pytest.mark.asyncio
async def test_delegated_typed_child_carries_data_type_identity():
    data_type_id = str(uuid.uuid4())
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": str(uuid.uuid4())}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={
                "status": "completed",
                "output_data": _child_envelope(
                    result={"invoice_total": 42},
                    result_type="typed",
                    data_type={
                        "data_type_id": data_type_id,
                        "data_type_slug": "invoice-summary",
                        "data_type_name": "Invoice Summary",
                    },
                ),
            }
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())
    tool = _build_delegation_tool(comm_hub_client, data_client)

    response = await tool.coroutine(request_payload={"task": "summarise"})

    delivered = json.loads(response)
    assert delivered["result_type"] == "typed"
    assert delivered["validation_status"] == "valid"
    assert delivered["contract"]["data_type_id"] == data_type_id
    assert delivered["contract"]["data_type_slug"] == "invoice-summary"


@pytest.mark.asyncio
async def test_failed_child_relays_failure_envelope_shape():
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": str(uuid.uuid4())}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={
                "status": "failed",
                "output_data": _child_envelope(status="failed"),
            }
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())
    tool = _build_delegation_tool(comm_hub_client, data_client)

    response = await tool.coroutine(request_payload={"task": "fail"})

    delivered = json.loads(response)
    # A failed child yields the failed envelope (status + error block), not a
    # differently shaped error object.
    assert delivered["status"] == "failed"
    assert delivered["error"]["message"] == "child exploded"
    assert delivered["error"]["category"] == "internal_error"
    assert delivered["result"] is None


@pytest.mark.asyncio
async def test_tool_response_log_event_carries_declared_type():
    """The ``tool_response`` event data carries ``result_type`` and
    ``declared_type`` — boundary classification without payload inspection."""
    data_type_id = str(uuid.uuid4())
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": str(uuid.uuid4())}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={
                "status": "completed",
                "output_data": _child_envelope(
                    result={"answer": 1},
                    result_type="typed",
                    data_type={
                        "data_type_id": data_type_id,
                        "data_type_slug": "answer-v1",
                        "data_type_name": "Answer",
                    },
                ),
            }
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())
    tool = _build_delegation_tool(comm_hub_client, data_client)

    await tool.coroutine(request_payload={"task": "go"})

    events = _delegation_events(data_client)
    tool_response = events["tool_response"][0]
    assert tool_response["data"]["result_type"] == "typed"
    assert tool_response["data"]["declared_type"] == "Answer"


@pytest.mark.asyncio
async def test_existing_delegation_logging_events_unchanged():
    """``delegation_started`` / ``delegation_waiting`` / ``delegation_resumed``
    keep their event types and payloads (existing logging + token accounting
    paths are untouched)."""
    receiver_session = str(uuid.uuid4())
    envelope = _child_envelope(result_type="markdown")
    envelope["producer"]["telemetry"] = {
        "guardrail_usage": {"token_usage_current_session": 1250}
    }
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": receiver_session}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={"status": "completed", "output_data": envelope}
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())

    guardrail_state = SimpleNamespace(
        delegated_steps=0,
        tree_depth=0,
        delegation_depth=0,
        token_usage_current_session=0,
    )
    tools = build_langchain_tools_for_ar_path(
        tool_definitions=[_delegation_tool_definition()],
        comm_hub_client=comm_hub_client,
        data_client=data_client,
        session_id=str(uuid.uuid4()),
        agent_type_id=str(uuid.uuid4()),
        role_id="",
        guardrail_state=guardrail_state,
    )
    tool = [t for t in tools if t.name.startswith("agent__")][0]
    await tool.coroutine(request_payload={"task": "log me"})

    events = _delegation_events(data_client)
    assert set(events) == {
        "delegation_started",
        "delegation_waiting",
        "delegation_resumed",
        "tool_response",
    }
    assert events["delegation_started"][0]["data"]["delegation_target"] == "child"
    assert (
        events["delegation_waiting"][0]["data"]["receiver_session_id"]
        == receiver_session
    )
    # Child token usage still accumulates into the parent's guardrail state.
    assert guardrail_state.delegated_steps == 1
    assert guardrail_state.token_usage_current_session == 1250


@pytest.mark.asyncio
async def test_legacy_child_payload_keeps_old_shape():
    """A pre-envelope child (bare payload in ``output_data``) keeps the old
    behaviour — the raw payload is returned unchanged."""
    comm_hub_client = SimpleNamespace(
        call_a2a_request=AsyncMock(
            return_value={"receiver_session_id": str(uuid.uuid4())}
        ),
        wait_for_a2a_response=AsyncMock(
            return_value={
                "status": "completed",
                "output_data": {"result": "old child body", "extra": 1},
            }
        ),
    )
    data_client = SimpleNamespace(log_execution_event=AsyncMock())
    tool = _build_delegation_tool(comm_hub_client, data_client)

    response = await tool.coroutine(request_payload={"task": "legacy"})

    delivered = json.loads(response)
    assert delivered == {"result": "old child body", "extra": 1}
    tool_response = _delegation_events(data_client)["tool_response"][0]
    assert tool_response["data"]["result_type"] is None
    assert tool_response["data"]["declared_type"] is None


# ── CC rejects a delegated input violating the child's input contract ────────


@pytest.mark.asyncio
async def test_invalid_delegated_input_starts_no_child_session():
    """Control Center validates the delegated input against the child's
    resolved input contract BEFORE creating the child session — the rejection
    names the offending field and no child execution is started."""
    from fastapi import HTTPException

    from app.api.v1.internal.session_data import (
        A2ADataRequest,
        prepare_a2a_request,
    )
    from app.core.tenant_context import TenantContext

    tenant_id = uuid.uuid4()
    input_data_type_id = uuid.uuid4()
    child_agent_type = SimpleNamespace(
        id=uuid.uuid4(),
        name="invoice-child",
        is_active=True,
        input_data_type_id=input_data_type_id,
    )
    input_row = SimpleNamespace(
        id=input_data_type_id,
        tenant_id=tenant_id,
        fields=[
            {"name": "invoice_total", "type": "number", "required": True},
        ],
    )

    db = AsyncMock()

    async def _execute(_stmt):
        result = SimpleNamespace(
            scalar_one_or_none=lambda: child_agent_type,
        )
        return result

    db.execute = AsyncMock(side_effect=_execute)
    db.get = AsyncMock(return_value=input_row)

    tenant_ctx = TenantContext(tenant_id=tenant_id, slug="test", name="Test")

    with patch(
        "app.api.v1.internal.session_data._permission_manager"
    ) as permission_manager:
        permission_manager.calculate_allowed_agent_types = AsyncMock(
            return_value=["invoice-child"]
        )
        with pytest.raises(HTTPException) as exc_info:
            await prepare_a2a_request(
                body=A2ADataRequest(
                    target_agent_type_slug="invoice-child",
                    requester_instance_id=str(uuid.uuid4()),
                    request_payload={"invoice_total": "not-a-number"},
                ),
                tenant_ctx=tenant_ctx,
                db=db,
            )

    assert exc_info.value.status_code == 422
    detail = exc_info.value.detail
    assert detail["error"] == "invalid_delegation_input"
    fields = {entry["field"]: entry["message"] for entry in detail["fields"]}
    assert "invoice_total" in fields
    # No child session was created and no child execution started.
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_delegated_input_without_contract_is_not_blocked():
    """A child without an enforced input contract accepts the payloads it
    always accepted (the legacy adapter keeps non-enforcing behaviour)."""
    from app.api.v1.internal.session_data import (
        A2ADataRequest,
        prepare_a2a_request,
    )
    from app.core.tenant_context import TenantContext

    tenant_id = uuid.uuid4()
    child_agent_type = SimpleNamespace(
        id=uuid.uuid4(),
        name="free-child",
        is_active=True,
        input_data_type_id=None,
    )
    db = AsyncMock()

    async def _execute(_stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: child_agent_type)

    db.execute = AsyncMock(side_effect=_execute)
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.add = lambda _row: None

    tenant_ctx = TenantContext(tenant_id=tenant_id, slug="test", name="Test")

    with patch(
        "app.api.v1.internal.session_data._permission_manager"
    ) as permission_manager, patch(
        "app.services.agents.session_service.AgentSessionService"
    ) as session_service_cls, patch(
        "app.services.control_center.comm_hub_client.CommunicationHubClient"
    ) as hub_client_cls:
        permission_manager.calculate_allowed_agent_types = AsyncMock(
            return_value=["free-child"]
        )
        session_service_cls.return_value.enqueue = AsyncMock(
            return_value=SimpleNamespace(id=uuid.uuid4())
        )
        hub_client_cls.return_value.trigger_execution = AsyncMock()

        response = await prepare_a2a_request(
            body=A2ADataRequest(
                target_agent_type_slug="free-child",
                requester_instance_id=str(uuid.uuid4()),
                request_payload={"anything": "goes"},
            ),
            tenant_ctx=tenant_ctx,
            db=db,
        )

    assert response.status == "accepted"
    assert session_service_cls.return_value.enqueue.await_count == 1
