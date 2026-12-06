"""Intervene API router — endpoints for agent-initiated human intervene requests."""
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from app.api.deps import require_permission
from app.core.resource_types import RT_AGENT_HUMAN_INTERVENTION
from app.core.tenant_context import TenantContext
from app.db.models.identity import Identity
from app.db.models.intervene import (
    InterveneRequest,
    InterveneRequestStatus,
    InterventionType,
)
from app.db.session import DbSession
from app.schemas.intervene import (
    InterveneMetrics,
    InterveneRequestRead,
    InterveneResponseRead,
    InterveneResponseSubmit,
)
from app.services.agents.intervene_service import InterveneRequestStore

logger = logging.getLogger(__name__)

InterveneRouter = APIRouter(prefix="/intervene", tags=["Intervene"])

_store = InterveneRequestStore()


# ── Helper: resume agent execution via Agent Runtime ──────────────────────


async def _resume_agent_session(
    session_id: uuid.UUID,
    response_value: dict,
    tenant_context: "TenantContext | None" = None,
    *,
    resume_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
) -> str | None:
    """Notify Agent Runtime that this session can resume after intervention.

    Returns the dispatch status (``"resumed"``, ``"already_resolved"``,
    ``"unresumable"``, ``"not_awaiting"``, ``"in_flight"``, …), or ``None`` when
    the resume call itself failed.  Failures are logged but do NOT propagate —
    the response has already been committed and the operator sees success
    regardless of the resume call.

    ``resume_id`` / ``request_id`` carry the durable resume identity so
    Communication Hub can de-duplicate a repeated answer and the confirmed
    write can be applied exactly once.
    """
    try:
        from app.services.control_center.agent_runtime_client import (
            AgentRuntimeClient,
        )
        client = AgentRuntimeClient()
        result = await client.resume_session(
            session_id,
            response_value,
            tenant_context=tenant_context,
            resume_id=resume_id,
            request_id=request_id,
        )
        status = str((result or {}).get("status") or "resumed")
        if status == "not_awaiting":
            logger.warning(
                "Resume dispatch reports session %s is not awaiting resume "
                "(no live durable resume record for this turn)",
                session_id,
            )
        else:
            logger.info(
                "Session %s resumed on Agent Runtime after human intervention",
                session_id,
            )
        return status
    except Exception as exc:
        logger.warning(
            "Agent Runtime resume call failed for session %s: %s "
            "(operator response already committed — execution may not resume)",
            session_id,
            exc,
        )
        return None


@InterveneRouter.get("/requests", response_model=list[InterveneRequestRead])
async def list_intervene_requests(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_HUMAN_INTERVENTION, "view")),
    status: InterveneRequestStatus | None = None,
    intervention_type: InterventionType | None = None,
    agent_session_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list:
    return await _store.list_requests(
        db=db,
        status=status,
        intervention_type=intervention_type,
        agent_session_id=agent_session_id,
        limit=limit,
        offset=offset,
    )


@InterveneRouter.get("/requests/{request_id}", response_model=InterveneRequestRead)
async def get_intervene_request(
    request_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_HUMAN_INTERVENTION, "view")),
):
    request = await _store.get_request(db=db, request_id=request_id)
    if not request:
        raise HTTPException(status_code=404, detail="Intervene request not found")
    return request


@InterveneRouter.post("/requests/{request_id}/respond", response_model=InterveneResponseRead)
async def respond_to_intervene_request(
    request_id: uuid.UUID,
    body: InterveneResponseSubmit,
    db: DbSession,
    http_request: Request,
    claims: dict = Depends(require_permission(RT_AGENT_HUMAN_INTERVENTION, "respond")),
):
    # Validate request_id in path matches body
    if body.request_id != request_id:
        raise HTTPException(
            status_code=422,
            detail="Path request_id does not match body request_id",
        )
    # Resolve operator user from the authenticated caller's identity
    # (identity plane — tenant-scope-exempt, FIX-20260929-221449: the
    # operator's Identity row may live in another tenant than the
    # resolved workspace).
    sub = claims.get("sub")
    from app.db.tenant_scoping import execute_unscoped

    result = await execute_unscoped(
        db, select(Identity).where(Identity.subject == sub)
    )
    identity = result.scalar_one_or_none()
    if identity is None:
        raise HTTPException(status_code=403, detail="User identity not found")
    try:
        orm_response = await _store.submit_response(
            db=db,
            request_id=request_id,
            operator_user_id=identity.id,
            approval_value=body.approval_value,
            selected_choice=body.selected_choice,
            text_value=body.text_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Capture the session ID and response_value BEFORE commit so the ORM
    # objects are still attached to the session.  We query the request
    # directly (identity-map hit, no extra DB round-trip) instead of
    # accessing orm_response.request (a lazy relationship that would
    # trigger greenlet_spawn in an async context).
    req = await db.get(InterveneRequest, request_id)
    # FIX-20261031-133253: conversation-scoped requests (conversational
    # assistant, no agent_jobs row) resume through the durable resume record.
    agent_session_id = req.agent_session_id if req else None
    response_value: dict = {}
    if body.approval_value is not None:
        response_value["approval_value"] = body.approval_value
    if body.selected_choice is not None:
        response_value["selected_choice"] = body.selected_choice
    if body.text_value is not None:
        response_value["text_value"] = body.text_value

    # Same transaction as the stored answer: advance the durable resume record
    # (conversation-scoped pauses only).  Terminal records return the stored
    # outcome; an elapsed window settles as `unresumable/expired`.
    from app.services.conversations.turn_resolution import (
        advance_answered_intervention,
        dispatch_answered_conversation_turn,
    )

    advance = await advance_answered_intervention(
        db, req, operator_user_id=identity.id
    )

    # Convert to Pydantic model before commit to avoid serializing an
    # expired ORM object after commit() expires all tracked instances.
    response_data = InterveneResponseRead.model_validate(orm_response)
    await db.commit()

    if req.conversation_session_id is not None:
        # Multi-tenancy: sign the request-resolved tenant onto the resume call
        # so the resumed turn stays tenant-bound. Resolved from the REQUEST
        # (never the module contextvar — the internal WS answer path resolves
        # its tenant from signed headers and never binds the contextvar).
        # Switch off → None → no headers, single-tenant behaviour unchanged.
        from app.core.tenant_context import optional_tenant_context

        if advance.dispatch or advance.expired:
            await dispatch_answered_conversation_turn(
                db,
                req,
                advance,
                response_value,
                tenant_context=optional_tenant_context(http_request),
            )
        else:
            logger.info(
                "Answered intervention %s is already terminal (%s) — returning "
                "the stored outcome without re-dispatching",
                request_id,
                advance.reason_code,
            )
    elif agent_session_id is not None:
        # Multi-tenancy: sign the resolved tenant onto the resume call so
        # the resumed run stays tenant-bound (switch off → no headers,
        # single-tenant behaviour unchanged).
        _tenant_context = None
        from app.core.tenant_context import get_tenant_context, is_tenancy_enabled

        if is_tenancy_enabled(http_request):
            _ctx = get_tenant_context(http_request)
            if _ctx.is_set:
                _tenant_context = _ctx
        await _resume_agent_session(
            agent_session_id, response_value, tenant_context=_tenant_context
        )
    else:
        logger.warning(
            "Could not determine agent_session_id or conversation_session_id "
            "for request %s — agent execution will not resume",
            request_id,
        )

    return response_data


@InterveneRouter.post("/requests/{request_id}/cancel", response_model=InterveneRequestRead)
async def cancel_intervene_request(
    request_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_HUMAN_INTERVENTION, "respond")),
):
    try:
        request = await _store.cancel_request(db=db, request_id=request_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # A cancelled confirmation must also end the paused turn: otherwise the
    # persisted activity stays `waiting_for_human` and the chat stays blocked.
    # Idempotent when the turn is already terminal (expired/failed).
    if request.conversation_session_id is not None:
        from app.services.conversations.turn_resolution import (
            REASON_CANCELLED,
            resolve_unresumable_turn,
        )

        await resolve_unresumable_turn(
            db,
            request.conversation_session_id,
            reason_code=REASON_CANCELLED,
            intervene_request_id=request.id,
        )
    await db.commit()
    # Refresh with eager-loaded response to avoid MissingGreenlet during serialization
    await db.refresh(request, attribute_names=["response"])
    return request


@InterveneRouter.get("/metrics", response_model=InterveneMetrics)
async def get_intervene_metrics(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_HUMAN_INTERVENTION, "view")),
):
    metrics = await _store.get_metrics(db=db)
    return InterveneMetrics(**metrics)
