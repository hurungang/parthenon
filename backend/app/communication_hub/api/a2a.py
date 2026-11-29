"""A2A (Agent-to-Agent) Communication Hub API.

Handles A2A requests from SopOrchestrator, resolving receiver agents,
provisioning dynamic receivers when needed, and managing session links.
"""
import asyncio
import json
from datetime import datetime, timezone
import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.schemas.agents import A2ARequest, A2AResponse
from app.services.agents.io_contract import is_envelope_shaped
from app.services.comm_hub.broker import MessageBroker
from app.communication_hub.data_client import ControlCenterDataClient, ControlCenterDataError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/a2a", tags=["a2a"])


def _failed_envelope_shaped(message: str, category: str = "internal_error") -> dict[str, Any]:
    """Return a failed result in envelope shape (task 3.7).

    A failed child yields ``status`` + ``error.message`` / ``error.category``
    rather than a differently shaped error object. This synthesises only the
    transport-level failure (a pre-execution failure never produced a child
    envelope); a child that DID persist an envelope is relayed byte-identical.
    """
    return {
        "status": "failed",
        "error": {"message": message, "category": category},
    }


async def _wait_for_receiver_result(
    receiver_session_id: uuid.UUID,
    timeout_seconds: float,
    broker: MessageBroker | None = None,
    data_client: Any | None = None,
) -> dict[str, Any]:
    """Wait for a receiver result message on Redis pub/sub until timeout.

    Only messages with metadata.message_type == "agent_result" are processed.
    When a data_client is provided, the session status is periodically checked
    and the deadline is extended while the session is ``waiting_for_human``,
    ensuring human-in-the-loop interventions do not trigger a timeout.

    When the session reaches a terminal status (completed/failed/terminated)
    a short grace period (10s) is started.  If no result message arrives
    within the grace window, the function falls back to reading the result
    directly from the session's ``output_data`` — this handles the race
    where the ``agent_result`` pub/sub message was sent before this
    subscriber was registered (``(0 subscribers)`` in logs).
    """
    base_deadline = asyncio.get_running_loop().time() + max(0.5, timeout_seconds)
    deadline = base_deadline
    active_broker = broker or MessageBroker()
    owns_broker = broker is None
    status_check_interval = 5.0
    grace_period = 10.0

    logger.info(
        "A2A wait starting for session %s (timeout=%.1fs, deadline+%.1fs)",
        receiver_session_id, timeout_seconds, base_deadline - asyncio.get_running_loop().time(),
    )

    try:
        subscription = active_broker.subscribe(str(receiver_session_id))
        is_waiting = False
        _terminal_status: str | None = None
        _terminal_at: float | None = None

        while True:
            # Fail fast: a pre-execution failure (e.g. token preflight
            # BLOCKED) is recorded before the execution ever started, so the
            # waiter may not have been subscribed when the pub/sub failure
            # message was published. The sticky Redis record covers that race.
            _get_failure = getattr(active_broker, "get_session_failure", None)
            failure = (
                await _get_failure(str(receiver_session_id)) if _get_failure else None
            )
            if failure:
                logger.info(
                    "A2A session %s: pre-execution failure surfaced: %s",
                    receiver_session_id,
                    failure.get("error"),
                )
                _message = failure.get("error") or "Receiver session failed"
                return {
                    "status": "failed",
                    "error": _message,
                    # Task 3.7: the parent always receives envelope shape for a
                    # failed child — synthesised here (transport-level failure,
                    # no child envelope existed to relay).
                    "output_data": _failed_envelope_shaped(_message),
                }

            prev_is_waiting = is_waiting
            is_waiting = False
            if data_client is not None:
                try:
                    session_data = await data_client.get_session(receiver_session_id)
                    if session_data:
                        status = session_data.get("status")
                        if status == "waiting_for_human":
                            is_waiting = True
                        elif status in ("completed", "failed", "terminated"):
                            if _terminal_status is None:
                                _terminal_status = status
                                _terminal_at = asyncio.get_running_loop().time()
                                logger.info(
                                    "A2A session %s -> %s "
                                    "(grace=%.1fs, data_client available=%s)",
                                    receiver_session_id, status,
                                    grace_period, data_client is not None,
                                )
                except Exception as exc:
                    logger.warning(
                        "A2A session status poll failed for %s: %s",
                        receiver_session_id, exc,
                    )

            if prev_is_waiting and not is_waiting:
                deadline = asyncio.get_running_loop().time() + max(timeout_seconds, 30.0)
                logger.info(
                    "A2A session %s resumed from waiting_for_human, "
                    "deadline extended to +%.1fs",
                    receiver_session_id,
                    deadline - asyncio.get_running_loop().time(),
                )

            effective_deadline = deadline
            if _terminal_status is not None and _terminal_at is not None:
                terminal_grace_deadline = _terminal_at + grace_period
                effective_deadline = min(deadline, terminal_grace_deadline)

            remaining = effective_deadline - asyncio.get_running_loop().time()

            if remaining <= 0 and not is_waiting:
                if _terminal_status and data_client is not None:
                    try:
                        session_data = await data_client.get_session(receiver_session_id)
                        output_data = (session_data or {}).get("output_data")
                        if output_data:
                            logger.info(
                                "A2A session %s: recovered %s result "
                                "from session output_data (pub/sub message missed)",
                                receiver_session_id, _terminal_status,
                            )
                            return {
                                "status": _terminal_status,
                                "output_data": output_data,
                            }
                    except Exception as exc:
                        logger.warning(
                            "A2A session %s: fallback get_session failed: %s",
                            receiver_session_id, exc,
                        )
                    return {
                        "status": "expired",
                        "error": f"Session {_terminal_status} before result received",
                    }
                if _terminal_status:
                    return {
                        "status": "expired",
                        "error": f"Session {_terminal_status} before result received",
                    }
                return {
                    "status": "timeout",
                    "error": "Timed out waiting for receiver response",
                }

            poll_timeout = min(max(remaining, 5.0), status_check_interval) if is_waiting else min(remaining, status_check_interval)

            try:
                message = await asyncio.wait_for(subscription.__anext__(), timeout=poll_timeout)
            except asyncio.TimeoutError:
                continue
            except StopAsyncIteration:
                logger.debug("A2A session %s: resubscribing", receiver_session_id)
                subscription = active_broker.subscribe(str(receiver_session_id))
                continue

            metadata = message.metadata if isinstance(message.metadata, dict) else {}
            if metadata.get("message_type") != "agent_result":
                continue

            logger.info(
                "A2A session %s: received agent_result via pub/sub",
                receiver_session_id,
            )

            content: Any = message.content
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    content = {"output_data": content}

            if isinstance(content, dict):
                payload_status = content.get("status")
                if payload_status == "completed":
                    logger.info(
                        "A2A session %s: completed via pub/sub",
                        receiver_session_id,
                    )
                    _output = content.get("output_data", {})
                    if not _output and is_envelope_shaped(content):
                        # The dispatched content itself IS the child envelope:
                        # relay it byte-identical, no reshaping (task 3.7).
                        _output = content
                    return {
                        "status": "completed",
                        # The child's persisted envelope (payload) passes
                        # through unchanged — byte-identical relay, no
                        # interpretation (task 3.7).
                        "output_data": _output,
                    }
                if payload_status == "failed":
                    logger.info(
                        "A2A session %s: failed via pub/sub",
                        receiver_session_id,
                    )
                    _failed_output = content.get("output_data") or {}
                    if not _failed_output and is_envelope_shaped(content):
                        _failed_output = content
                    if is_envelope_shaped(_failed_output):
                        # The child persisted a failure envelope: relay it
                        # unchanged rather than reshaping the error (3.7).
                        return {
                            "status": "failed",
                            "error": (
                                (_failed_output.get("error") or {}).get("message")
                                if isinstance(_failed_output.get("error"), dict)
                                else content.get("error")
                            )
                            or "Receiver session failed",
                            "output_data": _failed_output,
                            "stop_category": content.get("stop_category"),
                            "stop_reason": content.get("stop_reason"),
                            "stop_details": content.get("stop_details"),
                        }
                    return {
                        "status": "failed",
                        "error": content.get("error") or "Receiver session failed",
                        "output_data": _failed_output,
                        "stop_category": content.get("stop_category"),
                        "stop_reason": content.get("stop_reason"),
                        "stop_details": content.get("stop_details"),
                    }
                if payload_status == "timeout":
                    logger.info(
                        "A2A session %s: timeout via pub/sub",
                        receiver_session_id,
                    )
                    return {
                        "status": "timeout",
                        "error": "Timed out waiting for receiver response",
                    }

                logger.info(
                    "A2A session %s: completed (backward-compat) via pub/sub",
                    receiver_session_id,
                )
                return {
                    "status": "completed",
                    "output_data": content,
                }

            logger.info(
                "A2A session %s: completed (non-dict) via pub/sub",
                receiver_session_id,
            )
            return {
                "status": "completed",
                "output_data": content,
            }
    finally:
        if owns_broker:
            await active_broker.close()


@router.post("/request", response_model=A2AResponse)
async def request_a2a(
    request: A2ARequest,
    http_request: Request,
) -> A2AResponse:
    """Handle A2A request from SopOrchestrator to delegate to another agent.
    
    This endpoint:
    1. Validates that target_agent_type_slug exists and is active.
    2. Checks permission (derived from SOP allowed_agent_type_slugs) — Phase 2.2.
    3. Attempts to resolve active receiver by agent type.
    4. If no active receiver: requests Agent Runtime Service to provision dynamic receiver.
    5. Creates and persists A2A session link.
    
    Args:
        request: A2ARequest with target slug, metadata, and payload.
        db: Database session.
    
    Returns:
        A2AResponse with receiver_instance_id and session_link_id.
    
    Raises:
        HTTPException: If target agent type not found (404), unauthorized (403),
                      or receiver provisioning fails (500).
    """
    data_client: ControlCenterDataClient | None = getattr(http_request.app.state, "data_client", None)
    if data_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Control Center data client is not initialized",
        )

    target_slug = request.target_agent_type_slug
    requester_instance_id = request.conversation_metadata.get(
        "requester_instance_id", f"requester_{uuid.uuid4()}"
    )
    requester_role_id = request.conversation_metadata.get("requester_role_id")
    if requester_role_id:
        try:
            uuid.UUID(str(requester_role_id))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid requester_role_id '{requester_role_id}'",
            ) from exc

    # Request preparation is fully delegated to Control Center (DB owner).
    session_link_id = request.conversation_metadata.get("session_link_id")
    conv_session_id_raw = request.conversation_metadata.get("conv_session_id")
    active_receiver_instance_id = request.conversation_metadata.get(
        "active_receiver_instance_id"
    )
    try:
        prepared = await data_client.prepare_a2a_request(
            target_agent_type_slug=target_slug,
            requester_instance_id=requester_instance_id,
            requester_role_id=str(requester_role_id) if requester_role_id else None,
            request_payload=request.request_payload,
            session_link_id=str(session_link_id) if session_link_id else None,
            active_receiver_instance_id=(
                str(active_receiver_instance_id) if active_receiver_instance_id else None
            ),
            conv_session_id=str(conv_session_id_raw) if conv_session_id_raw else None,
        )
    except ControlCenterDataError as exc:
        detail = str(exc)
        if "returned 404" in detail:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
        if "returned 403" in detail:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail) from exc
        if "returned 400" in detail:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail) from exc
        if "returned 422" in detail:
            # Task 3.6: Control Center refused the delegated input against the
            # child's input contract. Relay the structured body (field-level
            # errors) unchanged — the Communication Hub interprets nothing.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(exc.detail if exc.detail is not None else detail),
            ) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail) from exc

    receiver_instance_id = str(prepared.get("receiver_instance_id"))
    resolved_session_link_id = str(prepared.get("session_link_id"))
    receiver_session_id_raw = prepared.get("receiver_session_id")
    receiver_session_id = uuid.UUID(str(receiver_session_id_raw)) if receiver_session_id_raw else None

    response_payload: dict[str, Any] | None = None
    wait_flag = bool(request.conversation_metadata.get("wait_for_response"))
    if wait_flag and receiver_session_id is not None:
        timeout_raw = request.conversation_metadata.get("wait_timeout_seconds", 20)
        try:
            timeout_seconds = float(timeout_raw)
        except (TypeError, ValueError):
            timeout_seconds = 20.0
        timeout_seconds = min(max(timeout_seconds, 1.0), 120.0)
        response_payload = await _wait_for_receiver_result(
            receiver_session_id, timeout_seconds, data_client=data_client,
        )
    
    return A2AResponse(
        receiver_instance_id=receiver_instance_id,
        session_link_id=resolved_session_link_id,
        status="accepted",
        receiver_session_id=(str(receiver_session_id) if receiver_session_id else None),
        response_payload=response_payload,
    )


@router.get("/wait/{receiver_session_id}")
async def wait_for_a2a_response(
    receiver_session_id: uuid.UUID,
    http_request: Request,
    timeout_seconds: float = Query(default=20.0, ge=1.0, le=120.0),
) -> dict[str, Any]:
    """Wait for a delegated receiver session result."""
    dc: ControlCenterDataClient | None = getattr(http_request.app.state, "data_client", None)
    return await _wait_for_receiver_result(receiver_session_id, timeout_seconds, data_client=dc)


@router.post("/disconnect/{session_link_id}")
async def disconnect_a2a(
    session_link_id: str,
    http_request: Request,
) -> dict[str, str]:
    """Handle A2A session disconnect and cleanup.
    
    This endpoint:
    1. Marks A2A session as completed.
    2. If receiver is dynamic, requests Agent Runtime Service to clean up.
    
    Args:
        session_link_id: The A2A session link ID.
        db: Database session.
    
    Returns:
        Status message.
    
    Raises:
        HTTPException: If session not found (404).
    """
    data_client: ControlCenterDataClient | None = getattr(http_request.app.state, "data_client", None)
    if data_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Control Center data client is not initialized",
        )

    try:
        result = await data_client.disconnect_a2a_session(session_link_id)
    except ControlCenterDataError as exc:
        detail = str(exc)
        if "returned 404" in detail:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail) from exc

    return {
        "status": str(result.get("status", "disconnected")),
        "session_link_id": str(result.get("session_link_id", session_link_id)),
    }
