"""Internal management tool endpoints for the Control Center Assistant.

Exposes the tenant-scoped management operations (create / update / read /
revoke across the Agents, Integrations, System and Tenant Admin families) as
Control Center-side handlers for the management MCP tools registered in
``SystemToolRegistry``.

These are reached over mTLS by the Communication Hub (forward-only).  Every
call is authorized against the authenticated *user* (resolved by ``user_sub``)
using the permission engine, so the assistant and external MCP clients can
never perform an action the user's own REST scope would deny.  There is no
delete verb and no elevated path.  Sensitive material (identity tokens,
decrypted MCP/provider credentials) is never echoed.

Endpoints:
- ``POST /internal/management-tools/resolve``          → resolve an OAuth
  user's identity, tenant and permitted management tools (session creation).
- ``POST /internal/management-tools/{tool_name}``      → execute one
  management tool (create / update / list / get / revoke).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as _SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, inspect as sa_inspect, or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import authorize_identity, require_internal_tenant_context, require_service_certificate
from app.core.tenant_context import TenantContext
from app.db.session import get_db
from app.services.agents.management_payload import (
    ManagementValidationError,
    PayloadValidator,
    ReferenceNotFoundError,
    is_uuid_shaped,
    structured_error,
)

logger = logging.getLogger(__name__)

#: Data-plane execution router — consumes the signed tenant header set CH
#: forwards after a successful ``/resolve``.
router = APIRouter(
    prefix="/internal/management-tools",
    tags=["Internal - Management Tools"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)

#: Control-plane ``/resolve`` router — ESTABLISHES tenant context from the
#: OAuth identity CH already validated.  CH calls ``/resolve`` presenting only
#: the OIDC-validated ``sub`` + ``tenant`` slug (no signed headers — CH is
#: forward-only and must never sign), so the ONLY entry guard here is mTLS
#: (``require_service_certificate``); ``require_internal_tenant_context`` is
#: deliberately absent.  Included before ``router`` so the literal ``/resolve``
#: matches before the ``/{tool_name}`` dynamic route.
resolve_router = APIRouter(
    prefix="/internal/management-tools",
    tags=["Internal - Management Tools"],
    dependencies=[Depends(require_service_certificate)],
)


# ── Request / response models ──────────────────────────────────────────────


class ManagementToolRequest(BaseModel):
    """Request to execute a management tool on behalf of an authenticated user."""

    session_id: str
    user_sub: str
    tool_args: dict[str, Any] = {}
    conversation_session_id: str | None = None
    agent_type_id: str | None = None


class ManagementToolResponse(BaseModel):
    """Response envelope for a management tool execution."""

    result: dict[str, Any]


class ManagementResolveRequest(BaseModel):
    """Request to resolve an OAuth user's identity / tenant / permitted tools."""

    sub: str
    tenant: str | None = None


class ManagementResolveResponse(BaseModel):
    """Resolved OAuth context for an MCP session (identity held server-side)."""

    platform_user_id: str
    user_sub: str
    tenant_id: str | None = None
    permitted_tools: list[str] = []
    tenant_headers: dict[str, str] | None = None


# ── Assistant meta tools (progressive tool disclosure) ─────────────────────
#
# CC handlers for the ``invoke_management_tool`` /
# ``get_management_tool_schema`` / ``list_management_tools`` /
# ``search_assistant_knowledge`` system tools — the conversational assistant
# carries ONLY these constant meta definitions in context instead of all ~36
# management execution schemas.  Declared on a separate router included
# BEFORE the dynamic ``/{tool_name}`` router so the literal single-segment
# paths match.
meta_router = APIRouter(
    prefix="/internal/management-tools",
    tags=["Internal - Management Tools"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)


class ManagementMetaInvokeRequest(BaseModel):
    """Request body for the ``invoke_management_tool`` wrapper dispatch."""

    session_id: str
    user_sub: str
    tool_args: dict[str, Any] = {}
    conversation_session_id: str | None = None
    agent_type_id: str | None = None


# ── Exactly-once applied marker (paused conversational turn) ────────────────
#
# A confirmed management-tool write dispatched from a resumed turn carries the
# paused turn's opaque ``X-Turn-Idempotency-Key``.  This is the single
# chokepoint that stamps the resume record's applied marker **in the same
# transaction as the write**, so:
#   * a crash before commit leaves neither the write nor the marker;
#   * a crash after commit leaves both, and a retried dispatch returns the
#     stored summary instead of applying the write a second time;
#   * a denial/expiry never reaches this path at all, so it can never set
#     ``write_applied``.
#
# The marker is PER CALL, not per turn: one paused turn may approve a batch of
# management writes (e.g. create_sop + update_agent_role + update_skill).  Each
# write is identified by a stable effect key derived from the target tool and a
# canonical rendering of its arguments, and its summary is stored under
# ``applied_effect_summary["effects"][effect_key]``.  A true retry (same tool,
# same args) replays that call's own summary; reads never touch this path.


#: Truncated SHA-256 keeps persisted effect keys compact while remaining
#: collision-free in practice.
_EFFECT_HASH_LENGTH = 32


def _is_write_tool(tool_name: str, action: str) -> bool:
    """Is this dispatch a write (deduped per call) rather than a read?

    Reads bypass the applied-marker path entirely.  Every write verb is
    ``create_*`` / ``update_*`` / ``revoke_*``; SOP tools report the broader
    ``manage`` parity action rather than ``create``/``update``, so the verb is
    authoritative once the action is not the explicit ``read`` sentinel.
    ``revoke`` is a NON-DESTRUCTIVE state change and is treated as a write so a
    replayed approval applies exactly once.
    """
    if action == "read":
        return False
    verb, _, _ = tool_name.partition("_")
    return verb in ("create", "update", "revoke")


def compute_effect_key(tool_name: str, args: dict[str, Any] | None) -> str:
    """Stable per-call identity for a management write dispatch.

    Keyed on the target tool name plus a canonical JSON rendering of the tool
    arguments (sorted keys, compact separators, ``default=str``).  The same
    tool with different arguments is a *different* call; an identical retry
    yields the identical key and therefore dedupes.
    """
    canonical = json.dumps(
        args or {}, sort_keys=True, separators=(",", ":"), default=str
    )
    digest = hashlib.sha256(
        f"{tool_name}\x1f{canonical}".encode("utf-8")
    ).hexdigest()
    return f"{tool_name}:{digest[:_EFFECT_HASH_LENGTH]}"


@dataclass
class _AppliedMarker:
    """Pending applied marker for one confirmed write on the paused turn."""

    resume_id: uuid.UUID
    tool_name: str
    applied_by_user_id: uuid.UUID | None = None
    effect_key: str | None = None

    def summary_for(
        self, *, verb: str, resource: str, record: Any
    ) -> dict[str, Any]:
        """Effect summary stored on the record (state context, never secrets)."""
        return {
            "tool": self.tool_name,
            "verb": verb,
            "resource": resource,
            "record_id": str(getattr(record, "id", "") or ""),
            "name": getattr(record, "name", None) or getattr(record, "slug", None),
        }


def _duplicate_payload(
    record: Any,
    summary: dict[str, Any],
    *,
    effect_key: str | None,
) -> dict[str, Any]:
    """Replay envelope for an already-applied call (its OWN summary)."""
    return {
        "duplicate_dispatch": True,
        "write_applied": True,
        "resume_id": str(record.id),
        "applied_at": record.applied_at.isoformat() if record.applied_at else None,
        "applied_effect_summary": summary,
        "effect_key": effect_key,
    }


def _find_duplicate_effect(
    applied_summary: dict[str, Any] | None,
    *,
    tool_name: str,
    effect_key: str | None,
) -> dict[str, Any] | None:
    """Return the stored summary for this call when it was already applied.

    Resolution order:

    1. exact per-call key match in the ``effects`` map;
    2. an adopted legacy effect (``legacy:`` key) whose tool matches — preserves
       the old exactly-once contract for a same-tool retry;
    3. a legacy record with ``write_applied`` but no effects map whose stored
       top-level ``tool`` matches — same-tool retry of the pre-map write.
    """
    from app.services.conversations.turn_resume_store import (
        LEGACY_EFFECT_KEY_PREFIX,
        effect_entries,
    )

    effects = effect_entries(applied_summary)
    if effect_key is not None:
        entry = effects.get(effect_key)
        if isinstance(entry, dict):
            return entry
    for key, entry in effects.items():
        if (
            isinstance(key, str)
            and key.startswith(LEGACY_EFFECT_KEY_PREFIX)
            and isinstance(entry, dict)
            and entry.get("tool") == tool_name
        ):
            return entry
    if not effects and isinstance(applied_summary, dict):
        if applied_summary.get("tool") == tool_name:
            return {
                key: value
                for key, value in applied_summary.items()
                if key != "effects"
            }
    return None


async def _prepare_applied_marker(
    db: AsyncSession,
    turn_idempotency_key: str | None,
    tool_name: str,
    *,
    user_sub: str | None = None,
    is_write: bool = False,
    effect_key: str | None = None,
) -> tuple[_AppliedMarker | None, dict[str, Any] | None]:
    """Resolve the paused turn for a confirmed dispatch.

    Reads (``is_write=False``) bypass this path entirely: they never dedupe and
    never return a stored write summary, so a read after a write in the same
    paused turn always sees current data.

    For writes, returns ``(marker, duplicate_result)``.  ``duplicate_result`` is
    set only when THIS call (same ``effect_key``) — or a legacy same-tool write —
    was already applied: the caller returns that call's own stored summary
    instead of re-applying it.  A DIFFERENT write in a non-terminal resume is
    allowed to apply.  The record is read under a row lock so concurrent
    duplicates serialise (the loser sees the committed marker).
    """
    if not is_write:
        return None, None
    if not turn_idempotency_key:
        return None, None

    from app.services.conversations.turn_resume_store import (
        ConversationTurnResumeStore,
    )

    store = ConversationTurnResumeStore()
    record = await store.lock_for_applied_check(turn_idempotency_key, db)
    if record is None:
        logger.warning(
            "Management tool %s dispatched with unknown paused-turn key %s — "
            "applying without an applied marker",
            tool_name,
            turn_idempotency_key,
        )
        return None, None

    applied_summary = (
        record.applied_effect_summary
        if isinstance(record.applied_effect_summary, dict)
        else {}
    )
    if record.write_applied:
        if effect_key is None:
            # Defensive legacy fallback: a write dispatched without a per-call
            # key obeys the old turn-wide contract.
            logger.info(
                "Duplicate confirmed dispatch for resume %s (tool=%s) — "
                "returning the stored applied summary",
                record.id,
                tool_name,
            )
            return None, _duplicate_payload(
                record, applied_summary, effect_key=effect_key
            )
        duplicate_summary = _find_duplicate_effect(
            applied_summary, tool_name=tool_name, effect_key=effect_key
        )
        if duplicate_summary is not None:
            logger.info(
                "Duplicate confirmed dispatch for resume %s (tool=%s, "
                "effect_key=%s) — returning that call's stored summary",
                record.id,
                tool_name,
                effect_key,
            )
            return None, _duplicate_payload(
                record, duplicate_summary, effect_key=effect_key
            )
        # A legacy record (no effects map) whose stored tool differs is a
        # DIFFERENT call in the same paused turn: allowed below when the resume
        # is still live (the store adopts the legacy summary under a legacy key).

    if record.is_terminal:
        # A denied / cancelled / expired / superseded pause must never apply a
        # management change — not even when a stale or duplicated dispatch still
        # carries its idempotency key.  Refusing here (before the handler runs)
        # keeps the "denial never writes" guarantee true under any retry; an
        # *applied* terminal call was already short-circuited above.
        state = getattr(record.state, "value", record.state)
        outcome = getattr(record.resume_outcome, "value", record.resume_outcome)
        logger.warning(
            "Confirmed dispatch for terminal resume %s (tool=%s, state=%s, "
            "outcome=%s) refused — nothing is written",
            record.id,
            tool_name,
            state,
            outcome,
        )
        raise HTTPException(
            status_code=409,
            detail={
                "error": "resume_terminal_no_write",
                "resume_id": str(record.id),
                "state": state,
                "resume_outcome": outcome,
                "write_applied": False,
            },
        )

    applied_by_user_id: uuid.UUID | None = record.applied_by_user_id
    if applied_by_user_id is None and user_sub:
        try:
            from app.db.models.identity import Identity
            from app.db.tenant_scoping import execute_unscoped

            identity_result = await execute_unscoped(
                db, select(Identity).where(Identity.subject == user_sub)
            )
            identity = identity_result.scalar_one_or_none()
            if identity is not None:
                applied_by_user_id = identity.id
        except Exception:  # noqa: BLE001 - identity resolution is best effort
            logger.debug(
                "Could not resolve operator identity for resume %s", record.id
            )
    return _AppliedMarker(
        resume_id=record.id,
        tool_name=tool_name,
        applied_by_user_id=applied_by_user_id,
        effect_key=effect_key,
    ), None


async def _commit_with_applied_marker(
    db: AsyncSession,
    marker: _AppliedMarker | None,
    *,
    verb: str,
    resource: str,
    record: Any,
) -> None:
    """Commit the write together with its applied marker (one transaction)."""
    if marker is not None:
        from app.services.conversations.turn_resume_store import (
            ConversationTurnResumeStore,
        )

        await ConversationTurnResumeStore().mark_write_applied(
            marker.resume_id,
            db,
            applied_effect_summary=marker.summary_for(
                verb=verb, resource=resource, record=record
            ),
            applied_by_user_id=marker.applied_by_user_id,
            effect_key=marker.effect_key,
        )
    await db.commit()


@meta_router.post("/invoke_management_tool", response_model=ManagementToolResponse)
async def invoke_management_tool_meta(
    body: ManagementMetaInvokeRequest,
    tenant_ctx: Annotated[TenantContext, Depends(require_internal_tenant_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    turn_idempotency_key: str | None = Header(
        default=None, alias="X-Turn-Idempotency-Key"
    ),
) -> ManagementToolResponse:
    """Dispatch any registered management tool through the existing dispatch.

    Permission parity is re-enforced HERE per actual (resource_type, action)
    against the signed-in user's own scope — exactly like the per-tool
    ``/{tool_name}`` endpoint.  No delete verb exists in the registry, so a
    delete-shaped request is declined as an unknown verb/tool; an unknown
    target tool returns a structured 404.

    ``X-Turn-Idempotency-Key`` is accepted for the paused-turn exactly-once
    path (same contract as the per-tool endpoint).
    """
    from app.services.agents.system_tool_registry import SystemToolRegistry

    args = body.tool_args or {}
    target = str(args.get("tool_name") or "").strip()
    inner_args = args.get("args") if isinstance(args.get("args"), dict) else {}
    if not target:
        raise HTTPException(status_code=400, detail="tool_name is required")

    tool = SystemToolRegistry.get(target)
    if tool is None or tool.parity is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Unknown management tool: {target}. Use list_management_tools "
                f"to see the available management tools."
            ),
        )

    # Structural fail-closed check BEFORE the permission evaluation.
    _assert_dispatchable_tool(target)

    resource_type, action = tool.parity
    # Permission parity per wrapped invocation — the same _authorize the
    # per-tool endpoint uses (no elevation through the wrapper).
    await _authorize(db, body.user_sub, resource_type, action, tenant_ctx.tenant_id)

    inner = ManagementToolRequest(
        session_id=body.session_id,
        user_sub=body.user_sub,
        tool_args=inner_args,
        conversation_session_id=body.conversation_session_id,
        agent_type_id=body.agent_type_id,
    )
    # The wrapper carries the OUTER turn key but the INNER tool's identity: the
    # per-call effect key must come from the wrapped tool + its own arguments.
    is_write = _is_write_tool(target, action)
    marker, duplicate = await _prepare_applied_marker(
        db,
        turn_idempotency_key,
        target,
        user_sub=body.user_sub,
        is_write=is_write,
        effect_key=compute_effect_key(target, inner_args) if is_write else None,
    )
    if duplicate is not None:
        return ManagementToolResponse(result=duplicate)
    result = await _dispatch(
        db, target, inner, tenant_ctx.tenant_id, applied_marker=marker
    )
    return ManagementToolResponse(result=result)


@meta_router.post("/get_management_tool_schema", response_model=ManagementToolResponse)
async def get_management_tool_schema_meta(
    body: ManagementToolRequest,
) -> ManagementToolResponse:
    """Return the full OpenAI schema for one management tool, on demand."""
    from app.services.agents.system_tool_registry import SystemToolRegistry

    target = str((body.tool_args or {}).get("tool_name") or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="tool_name is required")
    tool = SystemToolRegistry.get(target)
    if tool is None or tool.parity is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Unknown management tool: {target}. Use list_management_tools "
                f"to see the available management tools."
            ),
        )
    return ManagementToolResponse(result={"tool_name": target, "schema": tool.openai_schema})


def _filter_management_catalogue(
    tools: list[dict[str, Any]], keyword: str
) -> list[dict[str, Any]]:
    """Keyword filter shared by the catalogue meta tool.

    Every whitespace-separated keyword token must appear (case-insensitive
    substring) in the tool's matching haystack: tool name, description,
    resource family and the permission string.  A blank keyword returns the
    list unchanged, so the catalogue stays a full listing unless a filter is
    actually requested.
    """
    tokens = [t for t in keyword.strip().lower().split() if t]
    if not tokens:
        return tools
    filtered: list[dict[str, Any]] = []
    for entry in tools:
        haystack = " ".join(
            str(entry.get(key) or "")
            for key in ("name", "description", "family", "requires_permission")
        ).lower()
        if all(token in haystack for token in tokens):
            filtered.append(entry)
    return filtered


def _tool_family(tool_name: str) -> str:
    """The resource family a management tool name refers to (singular)."""
    verb, _, resource = tool_name.partition("_")
    if verb == "list":
        return _singular(resource)
    return _singular(resource)


@meta_router.post("/list_management_tools", response_model=ManagementToolResponse)
async def list_management_tools_meta(
    body: ManagementToolRequest,
) -> ManagementToolResponse:
    """Return the cheap catalog: name + one-line description + permission.

    ``keyword`` (optional) narrows the catalogue to the tools whose name,
    description, resource family or permission string matches every token —
    the meta tool set itself never changes, only the payload does.
    """
    from app.services.agents.system_tool_registry import SystemToolRegistry

    tools = [
        {
            "name": name,
            "description": SystemToolRegistry.get(name).description if SystemToolRegistry.get(name) else "",
            "family": _tool_family(name),
            "requires_permission": f"{resource_type}:{action}",
        }
        for name, (resource_type, action) in sorted(SystemToolRegistry.get_parity_map().items())
    ]
    keyword = str((body.tool_args or {}).get("keyword") or "").strip()
    if keyword:
        tools = _filter_management_catalogue(tools, keyword)
    result: dict[str, Any] = {"tools": tools, "count": len(tools)}
    if keyword:
        result["keyword"] = keyword
    return ManagementToolResponse(result=result)


@meta_router.post("/search_assistant_knowledge", response_model=ManagementToolResponse)
async def search_assistant_knowledge_meta(
    body: ManagementToolRequest,
) -> ManagementToolResponse:
    """Keyword search over the platform knowledge corpus.

    Tenant-agnostic and read-only: the corpus contains PLATFORM rules only,
    never tenant data, so nothing sensitive can leak across tenants.
    """
    from app.services.agents.assistant_knowledge import search_knowledge

    args = body.tool_args or {}
    query = str(args.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query is required")
    try:
        top_k = int(args.get("top_k") or 3)
    except (TypeError, ValueError):
        top_k = 3
    results = search_knowledge(query, top_k=top_k)
    return ManagementToolResponse(result={"query": query, "results": results})


# ── Helpers ────────────────────────────────────────────────────────────────


def _validation_error(exc: ManagementValidationError) -> HTTPException:
    """Render a structured validation failure as a 400 with a dict detail.

    Shape: ``{"error": "validation_failed", "problems": [{field, problem, remedy}]}``
    so the assistant can self-correct from the per-field problems.
    """
    return HTTPException(status_code=400, detail=exc.payload())


def _reference_error(exc: ReferenceNotFoundError) -> HTTPException:
    """Render an unknown referenced resource as a structured 404."""
    return HTTPException(status_code=404, detail={"error": "reference_not_found", "message": exc.message})


def _parse_uuid(raw: Any) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


async def _resolve_user_id(db: AsyncSession, user_sub: str) -> uuid.UUID:
    """Resolve a PlatformUser id by ``sub`` (identity plane, unscoped)."""
    from app.db.models.platform_user import PlatformUser
    from app.db.tenant_scoping import execute_unscoped

    result = await execute_unscoped(db, select(PlatformUser).where(PlatformUser.sub == user_sub))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=403,
            detail="User not found in platform. Please re-authenticate.",
        )
    return user.id


async def _authorize(db: AsyncSession, user_sub: str, resource_type: str, action: str, tenant_id: Any) -> None:
    """Authorize the user for ``(resource_type, action)`` (raises 403 on denial)."""
    await authorize_identity(
        db,
        {"sub": user_sub},
        resource_type,
        action,
        tenant_id=tenant_id,
    )


async def _cc_permitted(
    db: AsyncSession, user_sub: str, tenant_id: Any, action: str
) -> bool:
    """Does the TRIGGERING USER hold integration::control_center:* action?

    FIX-20261101-014511: the per-tenant Control Center entity (slug ``cc``)
    is a protected integration — toolset reads must hide it (or 404) for
    users without the entity-view grant.  Best-effort: any authorization
    failure means "not permitted".
    """
    from app.core.resource_types import RT_INTEGRATION_CONTROL_CENTER

    try:
        await _authorize(db, user_sub, RT_INTEGRATION_CONTROL_CENTER, action, tenant_id)
        return True
    except HTTPException:
        return False


def _row_dict(*, id: Any = None, **fields: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if id is not None:
        out["id"] = str(id)
    out.update(fields)
    return out


async def _check_duplicate_name(
    db: AsyncSession, model: Any, name_field: str, name: str, tenant_id: Any
) -> None:
    """Reject a duplicate tenant-scoped name (409)."""
    existing = (
        await db.execute(
            select(model).where(
                getattr(model, name_field) == name,
                model.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A {model.__tablename__} with {name_field} '{name}' already exists.",
        )


# ── Resolve (OAuth session creation) ───────────────────────────────────────


@resolve_router.post("/resolve", response_model=ManagementResolveResponse)
async def resolve_management_session(
    body: ManagementResolveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ManagementResolveResponse:
    """Resolve an OAuth user's identity, tenant and permitted management tools.

    Called by the Communication Hub after it validates the user's OIDC Bearer
    token.  The ``sub`` claim (already signature-verified by CH) is resolved
    to a ``PlatformUser``; the tenant is derived AUTHORITATIVELY from the
    OAuth identity (the ``tenant`` slug claim CH forwarded) — not from signed
    internal headers, which CH neither receives nor mints for this call.  The
    derived tenant context is signed here and returned so CH can bind and
    forward it verbatim on subsequent ``/{tool_name}`` executions.

    The permitted-tool set is the management parity map evaluated against the
    user's own permission scope in the DERIVED tenant — resolving a tenant the
    user has no active membership in yields an empty tool set (never elevated).
    """
    from app.core.tenant_signature import sign_context_for_authenticated_session
    from app.services.agents.system_tool_registry import SystemToolRegistry
    from app.services.tenancy.platform_settings_service import get_platform_settings_service
    from app.services.tenancy.root_tenant import get_root_tenant_context
    from app.services.tenancy.tenant_resolution_service import (
        TenantResolutionError,
        TenantResolutionService,
    )

    user_id = await _resolve_user_id(db, body.sub)

    multi_tenancy_enabled = await get_platform_settings_service().is_multi_tenancy_enabled(db)
    tenant_slug = (body.tenant or "").strip()

    if multi_tenancy_enabled and tenant_slug:
        # Multi-tenant: resolve the slug claim forwarded by CH (mirrors
        # ws/chat.py).  Unknown/suspended/deleted → fail closed (403).
        try:
            tenant_context = await TenantResolutionService().resolve_slug(db, tenant_slug)
        except TenantResolutionError as exc:
            raise HTTPException(
                status_code=403,
                detail=f"Unknown tenant: {tenant_slug}",
            ) from exc
    else:
        # Single-tenant (or no tenant claim): bind the ROOT tenant — the same
        # fallback require_internal_tenant_context applies.
        tenant_context = await get_root_tenant_context(db)
        if tenant_context is None:
            raise HTTPException(
                status_code=503,
                detail="Root tenant not provisioned — cannot resolve management session",
            )

    tenant_id = tenant_context.tenant_id
    permitted: list[str] = []
    for bare, (resource_type, action) in sorted(SystemToolRegistry.get_parity_map().items()):
        try:
            await _authorize(db, body.sub, resource_type, action, tenant_id)
            tool = SystemToolRegistry.get(bare)
            if tool is not None:
                permitted.append(tool.canonical_name)
        except HTTPException:
            continue

    tenant_headers: dict[str, str] | None = None
    if multi_tenancy_enabled:
        tenant_headers = sign_context_for_authenticated_session(tenant_context)

    logger.info(
        "Management resolve: sub=%s user=%s tenant=%s permitted=%d",
        body.sub, user_id, tenant_id, len(permitted),
    )
    return ManagementResolveResponse(
        platform_user_id=str(user_id),
        user_sub=body.sub,
        tenant_id=str(tenant_id) if tenant_id else None,
        permitted_tools=permitted,
        tenant_headers=tenant_headers,
    )


# ── Tool dispatch ──────────────────────────────────────────────────────────


@router.post("/{tool_name}", response_model=ManagementToolResponse)
async def execute_management_tool(
    tool_name: str,
    body: ManagementToolRequest,
    tenant_ctx: Annotated[TenantContext, Depends(require_internal_tenant_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    turn_idempotency_key: str | None = Header(
        default=None, alias="X-Turn-Idempotency-Key"
    ),
) -> ManagementToolResponse:
    """Execute a single management tool on behalf of the authenticated user.

    ``X-Turn-Idempotency-Key`` carries the paused conversational turn's opaque
    key when this dispatch continues a confirmed turn.  It is accepted here as
    the exactly-once chokepoint for the applied marker (the resumed turn must
    apply the confirmed write at most once); calls outside a paused turn carry
    no key.
    """
    from app.services.agents.system_tool_registry import SystemToolRegistry

    tool = SystemToolRegistry.get(tool_name)
    if tool is None or tool.parity is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown or out-of-scope management tool: {tool_name}",
        )

    # Structural fail-closed check BEFORE the permission evaluation: an unknown
    # verb/resource can never reach (let alone pass) an authorization shortcut.
    _assert_dispatchable_tool(tool_name)

    resource_type, action = tool.parity
    # Defense-in-depth re-authorization against the user's own scope.
    await _authorize(db, body.user_sub, resource_type, action, tenant_ctx.tenant_id)

    if turn_idempotency_key:
        logger.info(
            "Management tool %s dispatched under paused-turn key %s",
            tool_name,
            turn_idempotency_key,
        )
    is_write = _is_write_tool(tool_name, action)
    marker, duplicate = await _prepare_applied_marker(
        db,
        turn_idempotency_key,
        tool_name,
        user_sub=body.user_sub,
        is_write=is_write,
        effect_key=(
            compute_effect_key(tool_name, body.tool_args) if is_write else None
        ),
    )
    if duplicate is not None:
        return ManagementToolResponse(result=duplicate)
    result = await _dispatch(
        db, tool_name, body, tenant_ctx.tenant_id, applied_marker=marker
    )
    return ManagementToolResponse(result=result)


async def _dispatch(
    db: AsyncSession,
    tool_name: str,
    body: ManagementToolRequest,
    tenant_id: Any,
    *,
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    """Route a management tool to its resource-specific handler.

    Write verbs receive the pending applied marker so they can commit it in the
    same transaction as the write (exactly-once confirmed dispatch).

    Fail-closed ordering: an unknown verb, an unknown resource and a write
    against a READ-ONLY observation family are refused BEFORE any handler (and
    therefore before any write-capable code path) runs.  An unknown referenced
    entity is always rendered as the structured 404, so a parent/child
    resolution failure can never surface as an unhandled error.
    """
    verb, _, resource = tool_name.partition("_")
    resource = _canonical_resource(resource)
    args = body.tool_args or {}

    if verb not in ("create", "update", "list", "get", "revoke"):
        raise HTTPException(status_code=404, detail=f"Unknown management verb: {verb}")
    if resource not in _KNOWN_MANAGEMENT_PLURALS:
        raise HTTPException(status_code=404, detail=f"Unknown management resource: {resource}")
    if verb in ("create", "update", "revoke") and resource in _READ_ONLY_FAMILY_PLURALS:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "read_only_resource",
                "message": (
                    f"'{_singular(resource)}' is a read-only observation family — "
                    "no create, update or revoke operation exists for it."
                ),
            },
        )

    try:
        # Read verbs share a list/get path (aggregate families have dedicated ones).
        if verb == "list":
            return await _list_resource(db, resource, args, tenant_id, user_sub=body.user_sub)
        if verb == "get":
            return await _get_resource(db, resource, args, tenant_id, user_sub=body.user_sub)
        if verb == "create":
            return await _create_resource(
                db, resource, args, tenant_id, body.user_sub, applied_marker=applied_marker
            )
        if verb == "update":
            return await _update_resource(
                db,
                resource,
                args,
                tenant_id,
                user_sub=body.user_sub,
                applied_marker=applied_marker,
            )
        return await _revoke_resource(
            db,
            resource,
            args,
            tenant_id,
            user_sub=body.user_sub,
            applied_marker=applied_marker,
        )
    except ReferenceNotFoundError as exc:
        # A parent/child reference that does not exist IN THIS TENANT is the
        # same answer everywhere: a structured 404 with no partial write.
        raise _reference_error(exc) from exc
    except ManagementValidationError as exc:
        raise _validation_error(exc) from exc


# ── Serializers (never echo credentials / tokens) ──────────────────────────


def _serialize_skill(s) -> dict[str, Any]:
    return _row_dict(
        id=s.id, name=s.name, description=s.description,
        instructions=s.instructions, is_active=s.is_active, is_system=s.is_system,
    )


#: Non-fatal warning carried in create/update_skill results when the skill
#: ends up with ZERO tool bindings (FIX-20261101-223511).  Tool-less skills
#: are technically allowed, so this is a warning — not an error — but the
#: assistant's knowledge instructs it to self-correct immediately.
ZERO_BINDING_WARNING = (
    "This skill has no tools bound — it cannot invoke anything. Bind tools "
    "via update_skill tool_ids/tool_names (discover them first with "
    "get_mcp_server)."
)


async def _attach_skill_tool_bindings(
    db: AsyncSession, records: list[dict[str, Any]], tenant_id: Any
) -> None:
    """Attach ``tool_bindings`` (name + owning server) to skill records.

    FIX-20261101-223511: skills read through the management toolset now carry
    their bound tools so the assistant (and the user) can SEE what a skill
    invokes.  One joined query for the whole batch; bindings to virtual tools
    (no ``mcp_tools`` row, e.g. decision tools) degrade gracefully to the
    bare tool id.
    """
    from app.db.models.mcp_hub import McpServer, McpTool
    from app.db.models.skills import SkillToolBinding
    from app.services.agents.system_tool_registry import SystemToolRegistry

    system_tool_ids = SystemToolRegistry.get_mcp_hub_ids()

    skill_ids = [r.get("id") for r in records if r.get("id")]
    if not skill_ids:
        return
    parsed = [_parse_uuid(sid) for sid in skill_ids]
    parsed = [p for p in parsed if p is not None]
    if not parsed:
        return
    rows = (
        await db.execute(
            select(SkillToolBinding, McpTool, McpServer)
            .outerjoin(McpTool, SkillToolBinding.tool_id == McpTool.id)
            .outerjoin(McpServer, McpTool.server_id == McpServer.id)
            .where(SkillToolBinding.skill_id.in_(parsed))
            .order_by(SkillToolBinding.skill_id, SkillToolBinding.order)
        )
    ).all()
    by_skill: dict[str, list[dict[str, Any]]] = {}
    for binding, tool, server in rows:
        key = str(binding.skill_id)
        if tool is not None:
            name = tool.name
            original_name = tool.original_name
            server_slug = server.slug if server else None
            server_name = server.name if server else None
        elif binding.tool_id in system_tool_ids:
            # Virtual built-in system tool (no mcp_tools row) — keep the
            # historical bare-id fallback.
            name = str(binding.tool_id)
            original_name = None
            server_slug = None
            server_name = None
        else:
            # Virtual tool (e.g. a decision tool): resolve its friendly name
            # instead of echoing the opaque id back to the assistant.
            from app.services.agents.tool_naming import build_tool_name
            from app.services.system_one.decision_tool_service import (
                resolve_virtual_tool_id,
            )

            decision = await resolve_virtual_tool_id(db, binding.tool_id, tenant_id)
            name = (
                build_tool_name("decision", decision.name)
                if decision is not None
                else str(binding.tool_id)
            )
            original_name = decision.name if decision is not None else None
            server_slug = "decision" if decision is not None else None
            server_name = "Decision Tools" if decision is not None else None
        by_skill.setdefault(key, []).append(
            {
                "tool_id": str(binding.tool_id),
                "name": name,
                "original_name": original_name,
                "server_slug": server_slug,
                "server_name": server_name,
            }
        )
    for record in records:
        record["tool_bindings"] = by_skill.get(str(record.get("id")), [])


async def _count_skill_bindings(db: AsyncSession, skill_id: Any) -> int:
    """Count a skill's tool bindings (skills are already tenant-scoped)."""
    from app.db.models.skills import SkillToolBinding

    return len(
        (
            await db.execute(
                select(SkillToolBinding.id).where(SkillToolBinding.skill_id == skill_id)
            )
        ).scalars()
        .all()
    )


def _serialize_sop(s) -> dict[str, Any]:
    record = _row_dict(
        id=s.id, name=s.name, description=s.description,
        instructions=s.instructions, is_active=s.is_active,
    )
    # UI-detail parity (task 2.7): the ordered step list the UI step editor
    # shows.  Kept lean: identity/type/reference/name/description per step,
    # step_config only when present.  Steps are eagerly loaded for the
    # get/list tools via _eager_load_options; the unloaded-relationship guard
    # keeps direct serializer reuse safe (async sessions never lazy-load).
    steps: list[Any] = []
    try:
        if "steps" not in sa_inspect(s).unloaded:
            steps = list(s.steps)
    except Exception:  # noqa: BLE001 — inspection is best-effort
        steps = []
    record["steps"] = [
        {
            "order": step.order,
            "step_type": (
                step.step_type.value if hasattr(step.step_type, "value") else str(step.step_type)
            ),
            "skill_id": str(step.skill_id) if step.skill_id else None,
            "target_agent_type_id": (
                str(step.target_agent_type_id) if step.target_agent_type_id else None
            ),
            "name": step.name,
            "description": step.description,
            **({"step_config": step.step_config} if step.step_config else {}),
        }
        for step in sorted(steps, key=lambda st: st.order)
    ]
    return record


def _serialize_agent_type(a) -> dict[str, Any]:
    record = _row_dict(
        id=a.id, name=a.name, description=a.description,
        identity_id=str(a.identity_id) if a.identity_id else None,
        role_id=str(a.role_id) if a.role_id else None,
        model_id=a.model_id, system_instruction=a.system_instruction,
        input_type=a.input_type.value if hasattr(a.input_type, "value") else str(a.input_type),
        output_type=a.output_type.value if hasattr(a.output_type, "value") else str(a.output_type),
        input_schema=a.input_schema, output_schema=a.output_schema,
        output_data_type_id=str(a.output_data_type_id) if a.output_data_type_id else None,
        # UI-detail parity: guardrail configuration (all eight fields).
        guardrail_max_iterations=a.guardrail_max_iterations,
        guardrail_max_delegation_depth=a.guardrail_max_delegation_depth,
        guardrail_max_delegated_steps=a.guardrail_max_delegated_steps,
        guardrail_execution_timeout_seconds=a.guardrail_execution_timeout_seconds,
        guardrail_token_budget=a.guardrail_token_budget,
        guardrail_token_enforcement_mode=(
            a.guardrail_token_enforcement_mode.value
            if hasattr(a.guardrail_token_enforcement_mode, "value")
            else str(a.guardrail_token_enforcement_mode)
        ),
        guardrail_token_fallback_mode=(
            a.guardrail_token_fallback_mode.value
            if hasattr(a.guardrail_token_fallback_mode, "value")
            else str(a.guardrail_token_fallback_mode)
        ),
        guardrail_conversational_token_visibility_mode=(
            a.guardrail_conversational_token_visibility_mode.value
            if hasattr(a.guardrail_conversational_token_visibility_mode, "value")
            else str(a.guardrail_conversational_token_visibility_mode)
        ),
        guardrail_conversational_continuation_policy=(
            a.guardrail_conversational_continuation_policy.value
            if hasattr(a.guardrail_conversational_continuation_policy, "value")
            else str(a.guardrail_conversational_continuation_policy)
        ),
        is_active=a.is_active, is_system=a.is_system,
    )
    # UI-detail parity: the resolved contract — declared result type, both
    # data-type identities, guided representability and legacy markers. Read
    # only from eagerly loaded relationships (async sessions never lazy-load).
    from app.services.agents.io_contract import describe_agent_contract

    input_data_type = None
    output_data_type = None
    try:
        sa_inspect_a = sa_inspect(a)
        if "input_data_type" not in sa_inspect_a.unloaded:
            input_data_type = a.input_data_type
        if "output_data_type" not in sa_inspect_a.unloaded:
            output_data_type = a.output_data_type
    except Exception:  # noqa: BLE001 — inspection is best-effort
        input_data_type = None
        output_data_type = None

    view = describe_agent_contract(
        stored_result_type=a.output_type,
        input_type=a.input_type,
        input_schema=a.input_schema,
        output_schema=a.output_schema,
        input_data_type=input_data_type,
        output_data_type=output_data_type,
    )
    record.update(
        {
            "output_data_type_name": view.output_data_type.name,
            "output_data_type_slug": view.output_data_type.slug,
            "input_data_type_id": (
                str(a.input_data_type_id) if a.input_data_type_id else None
            ),
            "input_data_type_name": view.input_data_type.name,
            "input_data_type_slug": view.input_data_type.slug,
            "declared_result_type": view.declared_result_type.value,
            "is_conversational": view.conversational,
            "legacy_contract": view.legacy,
            "legacy_reasons": list(view.legacy_reasons),
            "legacy_auto": view.legacy_auto,
            "typed_without_data_type": view.typed_without_data_type,
            "legacy_input_schema": view.legacy_input_schema,
            "legacy_output_schema": view.legacy_output_schema,
            "input_data_type_guided_representable": (
                view.input_data_type.guided_representable
            ),
            "output_data_type_guided_representable": (
                view.output_data_type.guided_representable
            ),
        }
    )
    return record


def _serialize_agent_role(r) -> dict[str, Any]:
    record = _row_dict(id=r.id, name=r.name, description=r.description)
    # UI-detail parity: the role's granted skill/SOP ids (same relationship
    # guard as AgentRoleRead.model_validate — never trigger a lazy load in an
    # async session).
    skill_ids: list[str] = []
    sop_ids: list[str] = []
    try:
        insp = sa_inspect(r)
        if "skill_assignments" not in insp.unloaded:
            skill_ids = [str(a.skill_id) for a in r.skill_assignments]
        if "sop_assignments" not in insp.unloaded:
            sop_ids = [str(a.sop_id) for a in r.sop_assignments]
    except Exception:  # noqa: BLE001 — inspection is best-effort
        pass
    record["skill_ids"] = skill_ids
    record["sop_ids"] = sop_ids
    # MCP session mappings (parity with the role editor): one session per
    # server per role — server/session names and the auth TYPE only, never
    # any credential material.  Relationship guard as above (no lazy load).
    mcp_mappings: list[dict[str, Any]] = []
    try:
        insp = sa_inspect(r)
        if "mcp_session_assignments" not in insp.unloaded:
            for a in r.mcp_session_assignments:
                entry: dict[str, Any] = {
                    "server_id": str(a.server_id),
                    "session_id": str(a.mcp_session_id),
                    "server_name": None,
                    "session_name": None,
                    "auth_type": None,
                }
                a_insp = sa_inspect(a)
                if "server" not in a_insp.unloaded and a.server is not None:
                    entry["server_name"] = a.server.name
                if "mcp_session" not in a_insp.unloaded and a.mcp_session is not None:
                    entry["session_name"] = a.mcp_session.name
                    entry["auth_type"] = (
                        a.mcp_session.auth_type.value
                        if hasattr(a.mcp_session.auth_type, "value")
                        else str(a.mcp_session.auth_type)
                    )
                mcp_mappings.append(entry)
    except Exception:  # noqa: BLE001 — inspection is best-effort
        pass
    record["mcp_session_mappings"] = mcp_mappings
    return record


def _serialize_agent_identity(i) -> dict[str, Any]:
    record = _row_dict(
        id=i.id, name=i.name,
        identity_type=i.identity_type.value if hasattr(i.identity_type, "value") else str(i.identity_type),
        realm_name=i.realm_name, realm_username=i.realm_username,
        status=i.status.value if hasattr(i.status, "value") else str(i.status),
        # Non-sensitive token POSTURE (never the token material itself).
        token_expires_at=i.token_expires_at.isoformat() if i.token_expires_at else None,
        has_refresh_token=bool(i.refresh_token),
    )
    # UI-detail parity: assigned role ids (relationship guard — never lazy-load).
    role_ids: list[str] = []
    try:
        insp = sa_inspect(i)
        if "role_assignments" not in insp.unloaded:
            role_ids = [str(a.role_id) for a in i.role_assignments]
    except Exception:  # noqa: BLE001 — inspection is best-effort
        pass
    record["role_ids"] = role_ids
    return record


def _serialize_model_config(m) -> dict[str, Any]:
    return _row_dict(
        id=m.id, display_name=m.display_name,
        provider_type=m.provider_type.value if hasattr(m.provider_type, "value") else str(m.provider_type),
        api_base_url=m.api_base_url, enabled_models=m.enabled_models, is_disabled=m.is_disabled,
        # Non-sensitive credential POSTURE — never the key material itself.
        has_credentials=bool(getattr(m, "encrypted_api_key", None)),
    )


def _serialize_schedule(j) -> dict[str, Any]:
    return _row_dict(
        id=j.id, name=j.name, description=j.description, cron_expression=j.cron_expression,
        target_type=j.target_type.value if hasattr(j.target_type, "value") else str(j.target_type),
        target_id=str(j.target_id), payload=j.payload,
        status=j.status.value if hasattr(j.status, "value") else str(j.status),
        scheduler_job_id=j.scheduler_job_id,
    )


def _serialize_data_type(d) -> dict[str, Any]:
    # Task 6.6 — parity with the REST read path: the canonical definition,
    # its dialect marker and guided representability are exposed alongside
    # the guided projection.
    return _row_dict(
        id=d.id, name=d.name, slug=d.slug, description=d.description,
        fields=d.fields,
        schema=d.schema,
        schema_version=d.schema_version,
        is_guided_representable=d.is_guided_representable,
    )


def _serialize_mcp_server(s) -> dict[str, Any]:
    return _row_dict(
        id=s.id, name=s.name, slug=s.slug, description=s.description,
        base_url=s.base_url,
        status=s.status.value if hasattr(s.status, "value") else str(s.status),
    )


def _serialize_decision_tool(d) -> dict[str, Any]:
    """Serialize a decision tool (definition + questions; no credentials)."""

    def _data_type_summary(dt: Any) -> dict[str, Any] | None:
        if dt is None:
            return None
        return {
            "id": str(dt.id),
            "name": dt.name,
            "slug": dt.slug,
        }

    availability = getattr(d, "decision_model_availability", None)
    questions = [
        {
            "id": str(q.id) if q.id else None,
            "ordering": q.ordering,
            "question_key": q.question_key,
            "question_type": (
                q.question_type.value
                if hasattr(q.question_type, "value")
                else str(q.question_type)
            ),
            "instructions": q.instructions,
            "criteria_options": q.criteria_options,
            "is_required": q.is_required,
        }
        for q in sorted(getattr(d, "questions", []) or [], key=lambda q: q.ordering)
    ]
    return _row_dict(
        id=d.id,
        name=d.name,
        purpose=d.purpose,
        description=d.description,
        input_data_type_id=str(d.input_data_type_id) if d.input_data_type_id else None,
        output_data_type_id=str(d.output_data_type_id) if d.output_data_type_id else None,
        input_data_type=_data_type_summary(getattr(d, "input_data_type", None)),
        output_data_type=_data_type_summary(getattr(d, "output_data_type", None)),
        contract=getattr(d, "contract", None),
        input_signature=getattr(d, "input_signature", None),
        state_preset=d.state_preset,
        act_threshold=d.act_threshold,
        confirm_threshold=d.confirm_threshold,
        decision_model_availability_id=(
            str(d.decision_model_availability_id)
            if d.decision_model_availability_id
            else None
        ),
        model_name=getattr(availability, "model_name", None),
        enabled=d.enabled,
        ready=(
            d.input_data_type_id is not None and d.output_data_type_id is not None
        ),
        is_system=d.is_system,
        questions=questions,
    )


_SERIALIZERS = {
    "skills": _serialize_skill,
    "sops": _serialize_sop,
    "agent_types": _serialize_agent_type,
    "agent_roles": _serialize_agent_role,
    "agent_identities": _serialize_agent_identity,
    "model_configs": _serialize_model_config,
    "schedules": _serialize_schedule,
    "data_types": _serialize_data_type,
    "mcp_servers": _serialize_mcp_server,
    "decision_tools": _serialize_decision_tool,
}

_MODELS = {
    "skills": ("Skill", "name"),
    "sops": ("Sop", "name"),
    "agent_types": ("AgentType", "name"),
    "agent_roles": ("AgentRole", "name"),
    "agent_identities": ("AgentIdentity", "name"),
    "model_configs": ("ModelConfig", "display_name"),
    "schedules": ("ScheduledJob", "name"),
    "data_types": ("AgentDataType", "name"),
    "mcp_servers": ("McpServer", "slug"),
    "decision_tools": ("DecisionTool", "name"),
    # ── Integrations / System / Tenant Admin families ──────────────────────
    "notification_channels": ("NotificationChannel", "name"),
    "notification_recipient_groups": ("RecipientGroup", "name"),
    "notification_logs": ("NotificationLog", "id"),
    "mcp_sessions": ("McpSession", "name"),
    "mcp_tools": ("McpTool", "name"),
    "agent_clients": ("AgentClient", "name"),
    "agent_api_keys": ("AgentApiKey", "name"),
    "user_roles": ("Role", "name"),
    "permission_policies": ("PolicyStatement", "id"),
    "decision_model_providers": ("SystemOneProviderConfig", "display_name"),
    "decision_model_availabilities": ("DecisionModelAvailability", "model_name"),
    "tenant_settings": ("TenantSetting", "key"),
    "tenant_members": ("TenantUserMembership", "id"),
    "tenant_invitations": ("TenantInvitation", "id"),
    "tenant_identity_providers": ("IdentityProviderConfig", "display_name"),
    # ── Integrations: API integrations & their shared sessions ─────────────
    "api_integrations": ("McpServer", "slug"),
    "api_sessions": ("McpSession", "name"),
}

#: Singular → plural resource key. The registry registers create/update/get
#: tools under the SINGULAR family name (``create_skill``) and list tools under
#: the PLURAL (``list_skills``); ``_MODELS`` / ``_SERIALIZERS`` are keyed by the
#: plural, so dispatch canonicalizes the parsed resource before lookup.
_SINGULAR_TO_PLURAL = {
    "skill": "skills",
    "sop": "sops",
    "agent_type": "agent_types",
    "agent_role": "agent_roles",
    "agent_identity": "agent_identities",
    "model_config": "model_configs",
    "schedule": "schedules",
    "data_type": "data_types",
    "mcp_server": "mcp_servers",
    "decision_tool": "decision_tools",
    # ── Integrations / System / Tenant Admin families ──────────────────────
    "notification_channel": "notification_channels",
    "notification_recipient_group": "notification_recipient_groups",
    "notification_log": "notification_logs",
    "mcp_session": "mcp_sessions",
    "mcp_tool": "mcp_tools",
    "agent_client": "agent_clients",
    "agent_api_key": "agent_api_keys",
    "user_role": "user_roles",
    "permission_policy": "permission_policies",
    "system_configuration": "system_configurations",
    "dashboard_metrics": "dashboard_metrics",
    "execution_history": "execution_history",
    "decision_model_provider": "decision_model_providers",
    "decision_model_availability": "decision_model_availabilities",
    "tenant_setting": "tenant_settings",
    "tenant_member": "tenant_members",
    "tenant_invitation": "tenant_invitations",
    "tenant_identity_provider": "tenant_identity_providers",
    # ── Integrations: API integrations & their shared sessions ─────────────
    "api_integration": "api_integrations",
    "api_session": "api_sessions",
}


def _canonical_resource(resource: str) -> str:
    """Map a singular resource name to its plural registry key (idempotent)."""
    return _SINGULAR_TO_PLURAL.get(resource, resource)


def _assert_dispatchable_tool(tool_name: str) -> None:
    """Fail closed on an unknown verb / resource BEFORE any permission check.

    Tools are registry-derived, so this can only trip on a registry/dispatch
    drift — exactly the case that must never fall through to a handler.
    """
    verb, _, resource = tool_name.partition("_")
    if verb not in ("create", "update", "list", "get", "revoke") or (
        _canonical_resource(resource) not in _KNOWN_MANAGEMENT_PLURALS
    ):
        raise HTTPException(
            status_code=404,
            detail=f"Unknown management tool: {tool_name}",
        )


def _import_model(resource: str) -> tuple[Any, str]:
    model_name, name_field = _MODELS[resource]
    if resource in ("skills", "sops"):
        from app.db.models.skills import Skill, Sop

        return (Skill if resource == "skills" else Sop), name_field
    if resource == "agent_types":
        from app.db.models.agents import AgentType

        return AgentType, name_field
    if resource == "agent_roles":
        from app.db.models.agents import AgentRole

        return AgentRole, name_field
    if resource == "agent_identities":
        from app.db.models.agents import AgentIdentity

        return AgentIdentity, name_field
    if resource == "model_configs":
        from app.db.models.agents import ModelConfig

        return ModelConfig, name_field
    if resource == "schedules":
        from app.db.models.scheduling import ScheduledJob

        return ScheduledJob, name_field
    if resource == "data_types":
        from app.db.models.agent_data_type import AgentDataType

        return AgentDataType, name_field
    if resource == "mcp_servers":
        from app.db.models.mcp_hub import McpServer

        return McpServer, name_field
    if resource == "decision_tools":
        from app.db.models.decision_tools import DecisionTool

        return DecisionTool, name_field
    if resource == "notification_channels":
        from app.db.models.notifications import NotificationChannel

        return NotificationChannel, name_field
    if resource == "notification_recipient_groups":
        from app.db.models.notifications import RecipientGroup

        return RecipientGroup, name_field
    if resource == "notification_logs":
        from app.db.models.notifications import NotificationLog

        return NotificationLog, name_field
    if resource == "mcp_sessions":
        from app.db.models.mcp_hub import McpSession

        return McpSession, name_field
    if resource == "mcp_tools":
        from app.db.models.mcp_hub import McpTool

        return McpTool, name_field
    if resource == "agent_clients":
        from app.db.models.agent_client import AgentClient

        return AgentClient, name_field
    if resource == "agent_api_keys":
        from app.db.models.agent_api_key import AgentApiKey

        return AgentApiKey, name_field
    if resource == "user_roles":
        from app.db.models.identity import Role

        return Role, name_field
    if resource == "permission_policies":
        from app.db.models.policy_statement import PolicyStatement

        return PolicyStatement, name_field
    if resource == "decision_model_providers":
        from app.db.models.system_one_provider_config import SystemOneProviderConfig

        return SystemOneProviderConfig, name_field
    if resource == "decision_model_availabilities":
        from app.db.models.decision_model_availability import DecisionModelAvailability

        return DecisionModelAvailability, name_field
    if resource == "tenant_settings":
        from app.db.models.tenant_setting import TenantSetting

        return TenantSetting, name_field
    if resource == "tenant_members":
        from app.db.models.tenant_membership import TenantUserMembership

        return TenantUserMembership, name_field
    if resource == "tenant_invitations":
        from app.db.models.tenant_invitation import TenantInvitation

        return TenantInvitation, name_field
    if resource == "tenant_identity_providers":
        from app.db.models.identity_provider_config import IdentityProviderConfig

        return IdentityProviderConfig, name_field
    if resource == "api_integrations":
        from app.db.models.mcp_hub import McpServer

        return McpServer, name_field
    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpSession

        return McpSession, name_field
    raise HTTPException(status_code=404, detail=f"Unknown management resource: {resource}")


def _eager_load_options(resource: str) -> list[Any]:
    """Relationships the UI-detail serializers need (eagerly loaded so async
    sessions never hit a lazy-load)."""
    from app.db.models.agents import AgentIdentity, AgentRole, AgentType

    if resource == "agent_types":
        return [
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.input_data_type),
        ]
    if resource == "agent_roles":
        from app.db.models.agents import AgentRoleMcpSession

        return [
            selectinload(AgentRole.skill_assignments),
            selectinload(AgentRole.sop_assignments),
            selectinload(AgentRole.mcp_session_assignments).selectinload(
                AgentRoleMcpSession.mcp_session
            ),
            selectinload(AgentRole.mcp_session_assignments).selectinload(
                AgentRoleMcpSession.server
            ),
        ]
    if resource == "agent_identities":
        return [selectinload(AgentIdentity.role_assignments)]
    if resource == "sops":
        from app.db.models.skills import Sop

        return [selectinload(Sop.steps)]
    if resource == "decision_tools":
        from app.db.models.decision_tools import DecisionTool

        return [
            selectinload(DecisionTool.questions),
            selectinload(DecisionTool.input_data_type),
            selectinload(DecisionTool.output_data_type),
            selectinload(DecisionTool.decision_model_availability),
        ]
    if resource == "notification_channels":
        from app.db.models.notifications import NotificationChannel

        return [selectinload(NotificationChannel.properties)]
    if resource == "notification_recipient_groups":
        from app.db.models.notifications import GroupChannelMapping, RecipientGroup

        return [
            selectinload(RecipientGroup.channel_mappings).selectinload(
                GroupChannelMapping.channel
            )
        ]
    if resource == "notification_logs":
        from app.db.models.notifications import NotificationLog

        return [
            selectinload(NotificationLog.channel),
            selectinload(NotificationLog.group),
        ]
    if resource == "mcp_sessions":
        from app.db.models.mcp_hub import McpSession

        return [selectinload(McpSession.server)]
    if resource == "mcp_tools":
        from app.db.models.mcp_hub import McpTool

        return [selectinload(McpTool.server)]
    if resource == "agent_clients":
        from app.db.models.agent_client import AgentClient

        return [selectinload(AgentClient.agent_type)]
    if resource == "agent_api_keys":
        from app.db.models.agent_api_key import AgentApiKey

        return [
            selectinload(AgentApiKey.identity),
            selectinload(AgentApiKey.role),
        ]
    if resource == "user_roles":
        from app.db.models.identity import Role
        from app.db.models.policy_statement import PolicyStatement

        return [
            selectinload(Role.policy_statements).selectinload(PolicyStatement.actions),
            selectinload(Role.policy_statements).selectinload(PolicyStatement.resources),
        ]
    if resource == "permission_policies":
        from app.db.models.policy_statement import PolicyStatement

        return [
            selectinload(PolicyStatement.actions),
            selectinload(PolicyStatement.resources),
            selectinload(PolicyStatement.tag_conditions),
            selectinload(PolicyStatement.role),
        ]
    if resource == "decision_model_providers":
        # No relationship is declared on the provider model; the model count is
        # derived in the serializer/post-processor instead.
        return []
    if resource == "decision_model_availabilities":
        # Provider display name is resolved in the post-processor (batched).
        return []
    if resource == "tenant_members":
        from app.db.models.tenant_membership import TenantUserMembership

        return [selectinload(TenantUserMembership.user)]
    if resource == "api_integrations":
        from app.db.models.api_integration import (
            ApiIntegrationProfile,
            ApiIntegrationVersion,
        )
        from app.db.models.mcp_hub import McpServer

        return [
            selectinload(McpServer.profile)
            .selectinload(ApiIntegrationProfile.versions)
            .selectinload(ApiIntegrationVersion.operations),
            selectinload(McpServer.sessions),
        ]
    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpSession

        return [selectinload(McpSession.server)]
    return []


# ── Read handlers ──────────────────────────────────────────────────────────


async def _list_resource(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
) -> dict[str, Any]:
    if resource in _SPECIAL_READ_HANDLERS:
        return await _SPECIAL_READ_HANDLERS[resource](
            db, args, tenant_id, user_sub=user_sub, single=False
        )
    model, _ = _import_model(resource)
    serializer = _SERIALIZERS[resource]
    limit = int(args.get("limit", 50) or 50)
    offset = int(args.get("offset", 0) or 0)
    limit = max(1, min(limit, 100))
    stmt = _scoped_select(model, resource, tenant_id)
    for criterion in await _parent_filter_criteria(db, resource, args, tenant_id):
        stmt = stmt.where(criterion)
    stmt = await _apply_family_list_filters(db, resource, model, stmt, args, tenant_id)
    # Soft-deleted schedules are hidden (matches the REST list).
    if resource == "schedules":
        from app.db.models.scheduling import JobStatus

        stmt = stmt.where(model.status != JobStatus.deleted)
    stmt = (
        stmt.order_by(_list_order_column(resource, model))
        .offset(offset)
        .limit(limit)
    )
    for option in _eager_load_options(resource):
        stmt = stmt.options(option)
    rows = (await db.execute(stmt)).scalars().all()
    if resource == "mcp_servers":
        # FIX-20261101-014511: the cc entity is only visible to users with
        # integration::control_center:read — omit it otherwise.
        if not await _cc_permitted(db, user_sub, tenant_id, "read"):
            rows = [r for r in rows if getattr(r, "slug", None) != "cc"]
    records = [serializer(r) for r in rows]
    await _post_process_records(db, resource, records, tenant_id)
    if resource == "skills":
        # FIX-20261101-223511: skills list carries its bound tools.
        await _attach_skill_tool_bindings(db, records, tenant_id)
    payload: dict[str, Any] = {"records": records, "count": len(records)}
    if resource == "decision_tools":
        # Discovery for authoring: a decision tool must reference an enabled
        # decision model (provider + model both enabled).  Reusing the list
        # read keeps the assistant from needing a separate family/tool.
        from app.services.system_one.decision_model_availability_service import (
            DecisionModelCatalogueService,
        )

        enabled = await DecisionModelCatalogueService().list_enabled_models(
            db, tenant_id
        )
        payload["enabled_models"] = [
            {
                "availability_id": str(model.availability_id),
                "provider_id": str(model.provider_id),
                "provider_type": (
                    model.provider_type.value
                    if hasattr(model.provider_type, "value")
                    else str(model.provider_type)
                ),
                "provider_display_name": model.provider_display_name,
                "model_name": model.model_name,
            }
            for model in enabled
        ]
    return payload


async def _get_resource(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
) -> dict[str, Any]:
    if resource in _SPECIAL_READ_HANDLERS:
        return await _SPECIAL_READ_HANDLERS[resource](
            db, args, tenant_id, user_sub=user_sub, single=True
        )
    model, name_field = _import_model(resource)
    serializer = _SERIALIZERS[resource]
    obj_id = _parse_uuid(args.get("id"))
    name = args.get("name")
    stmt = _scoped_select(model, resource, tenant_id)
    for criterion in await _parent_filter_criteria(db, resource, args, tenant_id):
        stmt = stmt.where(criterion)
    if obj_id is not None:
        stmt = stmt.where(model.id == obj_id)
    elif name and name_field != "id":
        stmt = stmt.where(getattr(model, name_field) == name)
    elif name and name_field == "id":
        parsed_name = _parse_uuid(name)
        if parsed_name is None:
            raise _validation_error(
                structured_error(
                    "id",
                    "is required for this family",
                    "This record has no name — pass its id (use the list tool to find it).",
                )
            )
        stmt = stmt.where(model.id == parsed_name)
    else:
        raise _validation_error(
            structured_error(
                "id",
                "or name is required",
                "Provide the record id or exact name (use the list tool to find it).",
            )
        )
    for option in _eager_load_options(resource):
        stmt = stmt.options(option)
    result = await db.execute(stmt)
    row = (
        result.scalars().first()
        if resource in _NEW_FAMILY_PLURALS
        else result.scalar_one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail=f"{resource[:-1]} not found")
    if resource == "mcp_servers" and getattr(row, "slug", None) == "cc":
        # FIX-20261101-014511: 404-without-leak for users without the
        # integration::control_center:read entity-view grant.
        if not await _cc_permitted(db, user_sub, tenant_id, "read"):
            raise HTTPException(status_code=404, detail=f"{resource[:-1]} not found")
    record = serializer(row)
    if resource == "mcp_servers":
        # Tool discovery (FIX-20261101-000319): return the server's synced
        # tools (canonical server____tool names) so the assistant can find
        # e.g. the supabase server's tool names before creating a skill.
        from app.db.models.mcp_hub import McpTool
        from app.services.agents.tool_naming import build_tool_name

        tools = (
            (
                await db.execute(
                    select(McpTool)
                    .where(
                        McpTool.server_id == row.id,
                        McpTool.tenant_id == tenant_id,
                        McpTool.is_active.is_(True),
                    )
                    .order_by(McpTool.name)
                )
            )
            .scalars()
            .all()
        )
        record["tools"] = [
            {
                "id": str(t.id),
                "name": t.name
                or build_tool_name(row.slug, t.original_name or ""),
                "original_name": t.original_name,
                "description": t.description,
            }
            for t in tools
        ]
    if resource == "skills":
        # FIX-20261101-223511: skills get carries its bound tools.
        await _attach_skill_tool_bindings(db, [record], tenant_id)
    await _post_process_records(db, resource, [record], tenant_id)
    return {"record": record}


# ── Write handlers ─────────────────────────────────────────────────────────


async def _enforce_agent_type_identity_guard(
    db: AsyncSession,
    obj: Any,
    data: dict[str, Any],
    tenant_id: Any,
    *,
    identity_selected: bool,
) -> None:
    """Apply the shared save-time identity-binding guard (assistant parity).

    Delegates resolution + refusal to ``enforce_agent_type_binding_guard`` so
    the management path and the REST path share one implementation.
    """
    from app.db.models.agents import AgentTypeSkillBinding
    from app.services.agents.binding_validation import enforce_agent_type_binding_guard

    skill_ids: set[uuid.UUID] = set()
    if "skill_ids" in data:
        skill_ids.update(
            await _resolve_capability_ids(db, tenant_id, data["skill_ids"], "skill")
        )
    if getattr(obj, "id", None) is not None:
        existing = await db.execute(
            select(AgentTypeSkillBinding.skill_id).where(
                AgentTypeSkillBinding.agent_type_id == obj.id
            )
        )
        skill_ids.update(row[0] for row in existing.all())

    await enforce_agent_type_binding_guard(
        db,
        identity_id=getattr(obj, "identity_id", None),
        role_id=getattr(obj, "role_id", None),
        skill_ids=list(skill_ids),
        check_retired=identity_selected,
    )


async def _create_resource(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
    user_sub: str,
    *,
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    model, name_field = _import_model(resource)
    serializer = _SERIALIZERS[resource]
    data = args.get("data") if isinstance(args.get("data"), dict) else {}
    name = str(args.get("name") or data.get("name") or data.get("display_name") or "").strip()
    if name_field != "id" and not name:
        raise _validation_error(structured_error("name", "is required", "Provide the resource name."))
    PayloadValidator.reject_unknown(
        data, _ALLOWED_CREATE_FIELDS.get(resource, set()), f"create_{_singular(resource)}"
    )

    # Tenant-scoped uniqueness check.  Most resources are unique by display
    # name; MCP servers are unique by slug (business identity = (tenant, slug)),
    # so the duplicate probe uses the slug value there.  The new families run
    # their own (parent-aware) uniqueness checks inside their builders.
    if resource not in _NEW_FAMILY_PLURALS:
        unique_value = name
        if resource == "mcp_servers":
            unique_value = str(data.get("slug") or "").strip() or name
        await _check_duplicate_name(db, model, name_field, unique_value, tenant_id)

    try:
        obj = await _build_create(
            db, resource, model, name, data, tenant_id, user_sub, args=args
        )
    except ManagementValidationError as exc:
        raise _validation_error(exc) from exc
    except ReferenceNotFoundError as exc:
        raise _reference_error(exc) from exc
    if resource == "agent_types":
        await _enforce_agent_type_identity_guard(
            db, obj, data, tenant_id, identity_selected=True
        )
    db.add(obj)
    try:
        await db.flush()
    except Exception as exc:  # noqa: BLE001 — duplicate / constraint races
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"Create failed: {exc}") from exc

    # Agent types may bind skills/SOPs at create time (skill_ids / sop_ids
    # in data).  All identifiers are resolved and validated BEFORE rows are
    # added, so an unknown id/name fails the whole call with no partial write.
    if resource == "agent_types":
        await _bind_agent_type_capabilities(db, obj, data, tenant_id)
        # A brand-new agent type has no plan yet — nothing to invalidate. Plan
        # staleness for EXISTING agents is push-stamped by the update paths.

    # Roles may be granted skills/SOPs at create time (skill_ids / sop_ids in
    # data, FIX-20261031-131030) — the same resolution-before-write discipline.
    if resource == "agent_roles":
        await _bind_agent_role_capabilities(db, obj, data, tenant_id)

    # Roles: MCP session mappings + the default-mapping rules (task 2.8).
    # All resolution/validation happens BEFORE rows are added (no partial
    # write); ambiguity warnings are returned to the assistant in the result.
    role_mcp_warnings: list[str] = []
    role_auto_mapped: list[str] = []
    if resource == "agent_roles":
        try:
            role_mcp_warnings, role_auto_mapped = await _bind_agent_role_mcp_sessions(
                db, obj, data, tenant_id
            )
        except ManagementValidationError as exc:
            raise _validation_error(exc) from exc
        except ReferenceNotFoundError as exc:
            raise _reference_error(exc) from exc

    # Best-effort side effects (e.g. scheduler registration for schedules).
    if resource == "skills":
        # Skill ↔ tool association (FIX-20261101-000319): tool_ids /
        # tool_names in data create SkillToolBinding rows.  Resolution
        # happens BEFORE any binding row is added (unknown → 404, no
        # partial write).
        await _bind_skill_tools(db, obj, data, tenant_id)

    # SOPs may carry their ordered step list at create time ("steps" in
    # data).  The whole list validates and resolves BEFORE the SOP row is
    # flushed, so an unknown skill/agent-type reference fails the whole call
    # with no partial write.
    resolved_sop_steps: list[dict[str, Any]] = []
    if resource == "sops" and "steps" in data:
        try:
            resolved_sop_steps = await _validate_sop_steps(
                db, data["steps"], tenant_id, PayloadValidator(db, tenant_id)
            )
        except ManagementValidationError as exc:
            raise _validation_error(exc) from exc
        except ReferenceNotFoundError as exc:
            raise _reference_error(exc) from exc

    await _post_create_side_effects(db, resource, obj)
    if resolved_sop_steps:
        await _write_sop_steps(db, obj.id, resolved_sop_steps)
    # Exactly-once: the confirmed write and its applied marker commit together.
    await _commit_with_applied_marker(
        db, applied_marker, verb="create", resource=resource, record=obj
    )

    refreshed_stmt = (
        select(model)
        .where(model.id == obj.id)
        .execution_options(populate_existing=True)
    )
    for option in _eager_load_options(resource):
        refreshed_stmt = refreshed_stmt.options(option)
    refreshed = (await db.execute(refreshed_stmt)).scalar_one()
    record = serializer(refreshed)
    result: dict[str, Any] = {"record": record}
    if resource == "agent_roles":
        if role_mcp_warnings:
            result["warnings"] = result.get("warnings", []) + role_mcp_warnings
        if role_auto_mapped:
            result["auto_mapped_mcp_sessions"] = role_auto_mapped
    if resource == "skills":
        # FIX-20261101-223511: show the bound tools + guard against zero
        # bindings (non-fatal warning — the assistant self-corrects).
        await _attach_skill_tool_bindings(db, [record], tenant_id)
        if await _count_skill_bindings(db, obj.id) == 0:
            result["warnings"] = [ZERO_BINDING_WARNING]
    await _post_process_records(db, resource, [record], tenant_id)
    _attach_new_family_result_extras(resource, obj, record, result)
    return result


def _coerce(enum_cls: Any, raw: Any, field: str) -> Any:
    """Coerce a raw string to a SQLAlchemy enum member (structured 400 on invalid).

    Kept as a thin shim over the shared validator so legacy call sites get the
    structured (field / problem / remedy) error shape for free.
    """
    return PayloadValidator.coerce_enum(enum_cls, raw, field)


#: Per-family allowed ``data`` keys (unknown fields are rejected with a
#: structured problem naming the accepted set — the assistant self-corrects).
_ALLOWED_CREATE_FIELDS: dict[str, set[str]] = {
    "skills": {"name", "description", "instructions", "is_active", "tool_ids", "tool_names"},
    "sops": {"name", "description", "instructions", "is_active", "steps"},
    "agent_types": {
        "name", "description", "identity_id", "role_id", "model_id", "is_active",
        "system_instruction", "input_type", "input_schema", "output_type",
        "output_schema", "output_data_type_id", "input_data_type_id", "skill_ids", "sop_ids",
        "guardrail_max_iterations", "guardrail_max_delegation_depth",
        "guardrail_max_delegated_steps", "guardrail_execution_timeout_seconds",
        "guardrail_token_budget", "guardrail_token_enforcement_mode",
        "guardrail_token_fallback_mode", "guardrail_conversational_token_visibility_mode",
        "guardrail_conversational_continuation_policy",
    },
    "agent_roles": {"name", "description", "skill_ids", "sop_ids", "mcp_session_mappings"},
    "agent_identities": {"name", "identity_type", "realm_name", "realm_username", "status"},
    "model_configs": {"name", "display_name", "provider_type", "api_base_url", "api_key", "enabled_models", "is_disabled"},
    "schedules": {"name", "description", "cron_expression", "cron", "payload", "target_type", "target_id", "agent_type_id"},
    "data_types": {"name", "slug", "description", "fields", "schema"},
    "mcp_servers": {"name", "slug", "description", "base_url"},
    "decision_tools": {
        "purpose", "input_data_type_id", "output_data_type_id", "state_preset",
        "act_threshold", "confirm_threshold", "decision_model_availability_id",
        "status", "enabled", "questions",
    },
}

_ALLOWED_UPDATE_FIELDS: dict[str, set[str]] = {
    "skills": {"name", "description", "instructions", "is_active", "tool_ids", "tool_names"},
    "sops": {"name", "description", "instructions", "is_active", "steps"},
    "agent_types": {
        "name", "description", "identity_id", "role_id", "model_id", "is_active",
        "system_instruction", "input_type", "input_schema", "output_type",
        "output_schema", "output_data_type_id", "input_data_type_id", "skill_ids", "sop_ids",
        "guardrail_max_iterations", "guardrail_max_delegation_depth",
        "guardrail_max_delegated_steps", "guardrail_execution_timeout_seconds",
        "guardrail_token_budget", "guardrail_token_enforcement_mode",
        "guardrail_token_fallback_mode", "guardrail_conversational_token_visibility_mode",
        "guardrail_conversational_continuation_policy",
    },
    "agent_roles": {"name", "description", "skill_ids", "sop_ids", "mcp_session_mappings"},
    "agent_identities": {"name", "realm_name", "realm_username", "status", "role_ids"},
    "model_configs": {"name", "display_name", "provider_type", "api_base_url", "api_key", "enabled_models", "is_disabled"},
    "schedules": {"name", "description", "cron_expression", "payload"},
    "data_types": {"name", "description", "fields", "schema"},
    "mcp_servers": {"name", "description", "base_url"},
    "decision_tools": {
        "purpose", "input_data_type_id", "output_data_type_id", "state_preset",
        "act_threshold", "confirm_threshold", "decision_model_availability_id",
        "status", "enabled", "questions",
    },
}

_SLUG_PATTERN_RESOURCES = {"skills", "sops", "agent_types", "agent_identities", "mcp_servers"}


# ── Decision-tool write helpers ─────────────────────────────────────────────
# Decision tools carry typed questions, readiness rules and an auto-generated
# description, so they are created/updated through the canonical
# DecisionToolService instead of the generic field setter.  The management
# toolset exposes the same fields the Decision Tools UI does (see
# _ALLOWED_CREATE_FIELDS / _ALLOWED_UPDATE_FIELDS) and maps service/pydantic
# failures onto the same structured, self-correctable error shape.


def _decision_http_error(exc: Exception) -> HTTPException:
    """Map a decision-tool validation/conflict onto a structured HTTP error."""
    from app.services.system_one.decision_tool_service import (
        DecisionToolNameConflictError,
    )

    if isinstance(exc, DecisionToolNameConflictError):
        return HTTPException(
            status_code=409,
            detail={"error": "conflict", "message": str(exc)},
        )
    messages = getattr(exc, "errors", None) or [str(exc)]
    problems = [
        {
            "field": "decision_tool",
            "problem": str(message),
            "remedy": "Correct the decision-tool definition and retry.",
        }
        for message in messages
    ]
    return HTTPException(
        status_code=400,
        detail={"error": "validation_failed", "problems": problems},
    )


def _decision_payload_error(exc: Exception) -> HTTPException:
    """Map a pydantic validation failure onto structured problems."""
    problems = []
    for error in getattr(exc, "errors", lambda: [])():
        loc = ".".join(str(part) for part in error.get("loc", ())) or "payload"
        problems.append(
            {
                "field": loc,
                "problem": error.get("msg", "invalid value"),
                "remedy": "Correct this field and retry.",
            }
        )
    if not problems:
        problems = [
            {
                "field": "payload",
                "problem": str(exc),
                "remedy": "Correct the decision-tool definition and retry.",
            }
        ]
    return HTTPException(
        status_code=400,
        detail={"error": "validation_failed", "problems": problems},
    )


async def _resolve_decision_availability(
    db: AsyncSession, tenant_id: Any, raw: Any
) -> uuid.UUID | None:
    """Resolve a decision model reference to an enabled availability id.

    Accepts the availability UUID (validated downstream by the service) or an
    enabled model name / ``provider:model`` label from the
    ``list_decision_tools`` ``enabled_models`` catalogue.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    parsed = _parse_uuid(raw)
    if parsed is not None:
        return parsed

    from app.services.system_one.decision_model_availability_service import (
        DecisionModelCatalogueService,
    )

    enabled = await DecisionModelCatalogueService().list_enabled_models(db, tenant_id)
    wanted = str(raw).strip().lower()
    matches = [m for m in enabled if m.model_name.lower() == wanted]
    if not matches:
        matches = [
            m
            for m in enabled
            if f"{m.provider_display_name}:{m.model_name}".lower() == wanted
        ]
    if len(matches) == 1:
        return matches[0].availability_id
    if not matches:
        raise structured_error(
            "decision_model_availability_id",
            f"'{raw}' is not an enabled decision model",
            "Call list_decision_tools first and use an availability_id from its "
            "'enabled_models' list (or an exact enabled model_name). If the list "
            "is empty, no Decision Model Provider/model is enabled for this tenant.",
        )
    raise structured_error(
        "decision_model_availability_id",
        f"'{raw}' matches several enabled models",
        "Use the exact availability_id from list_decision_tools 'enabled_models'.",
    )


async def _normalize_decision_tool_data(
    db: AsyncSession, tenant_id: Any, data: dict[str, Any]
) -> dict[str, Any]:
    """Resolve id-or-name references in a decision-tool payload."""
    from app.db.models.agent_data_type import AgentDataType

    validator = PayloadValidator(db, tenant_id)
    out = dict(data)
    for field_name in ("input_data_type_id", "output_data_type_id"):
        if field_name in out:
            out[field_name] = await validator.resolve_fk(
                AgentDataType, out[field_name], field_name, "data type"
            )
    if "decision_model_availability_id" in out:
        out["decision_model_availability_id"] = (
            await _resolve_decision_availability(
                db, tenant_id, out["decision_model_availability_id"]
            )
        )
    return out


async def _create_decision_tool(
    db: AsyncSession, name: str, data: dict[str, Any], tenant_id: Any
) -> Any:
    """Create a decision tool through the canonical service."""
    from app.schemas.decision_tools import DecisionToolCreate
    from app.services.system_one.decision_tool_service import (
        DecisionToolService,
        DecisionToolValidationError,
    )

    normalized = await _normalize_decision_tool_data(db, tenant_id, data)
    try:
        payload = DecisionToolCreate.model_validate({"name": name, **normalized})
    except Exception as exc:  # pydantic.ValidationError
        raise _decision_payload_error(exc) from exc
    try:
        return await DecisionToolService().create(db, payload, tenant_id)
    except DecisionToolValidationError as exc:
        raise _decision_http_error(exc) from exc


async def _update_decision_tool(
    db: AsyncSession, tool_id: Any, data: dict[str, Any], tenant_id: Any
) -> None:
    """Update a decision tool through the canonical service."""
    from app.schemas.decision_tools import DecisionToolUpdate
    from app.services.system_one.decision_tool_service import (
        DecisionToolService,
        DecisionToolValidationError,
    )

    normalized = await _normalize_decision_tool_data(db, tenant_id, data)
    try:
        payload = DecisionToolUpdate.model_validate(normalized)
    except Exception as exc:  # pydantic.ValidationError
        raise _decision_payload_error(exc) from exc
    try:
        await DecisionToolService().update(db, tool_id, payload, tenant_id)
    except DecisionToolValidationError as exc:
        raise _decision_http_error(exc) from exc

_MIN_MAX_ITERATIONS = 1
_MAX_MAX_ITERATIONS = 1000
_MIN_MAX_DELEGATION_DEPTH = 0
_MIN_MAX_DELEGATED_STEPS = 0
_MAX_MAX_DELEGATED_STEPS = 5000
_MIN_EXECUTION_TIMEOUT_SECONDS = 1
_MAX_EXECUTION_TIMEOUT_SECONDS = 86400
_MIN_TOKEN_BUDGET = 1
_MAX_TOKEN_BUDGET = 10_000_000


def _validate_guardrails_structured(
    *,
    input_type: Any,
    guardrail_max_iterations: int,
    guardrail_max_delegation_depth: int,
    guardrail_max_delegated_steps: int,
    guardrail_execution_timeout_seconds: int,
    guardrail_token_budget: int | None,
    guardrail_token_enforcement_mode: Any,
) -> None:
    """Mirror the REST guardrail contract (`_validate_guardrail_contract`) with
    structured per-field errors (same bounds, same conversational rule).

    A bound with ``high=None`` has no platform upper limit — only the
    non-negative floor applies (Max Delegation Depth is the sole depth limit).
    """
    from app.db.models.agents import AgentInputType, GuardrailTokenEnforcementMode

    bounds: tuple[tuple[str, int, int, int | None], ...] = (
        ("guardrail_max_iterations", guardrail_max_iterations, _MIN_MAX_ITERATIONS, _MAX_MAX_ITERATIONS),
        ("guardrail_max_delegation_depth", guardrail_max_delegation_depth, _MIN_MAX_DELEGATION_DEPTH, None),
        ("guardrail_max_delegated_steps", guardrail_max_delegated_steps, _MIN_MAX_DELEGATED_STEPS, _MAX_MAX_DELEGATED_STEPS),
        (
            "guardrail_execution_timeout_seconds",
            guardrail_execution_timeout_seconds,
            _MIN_EXECUTION_TIMEOUT_SECONDS,
            _MAX_EXECUTION_TIMEOUT_SECONDS,
        ),
    )
    err = ManagementValidationError()
    for name, value, low, high in bounds:
        if high is None:
            if value < low:
                err.add(name, f"must be >= {low}", f"Provide a value of {low} or greater.")
            continue
        if not (low <= value <= high):
            err.add(name, f"must be between {low} and {high}", f"Provide a value between {low} and {high}.")
    if guardrail_token_budget is not None and not (_MIN_TOKEN_BUDGET <= guardrail_token_budget <= _MAX_TOKEN_BUDGET):
        err.add(
            "guardrail_token_budget",
            f"must be between {_MIN_TOKEN_BUDGET} and {_MAX_TOKEN_BUDGET} when provided",
            f"Provide a value between {_MIN_TOKEN_BUDGET} and {_MAX_TOKEN_BUDGET}, or omit it.",
        )
    input_is_conversation = (input_type == AgentInputType.conversation) or (
        getattr(input_type, "value", input_type) == "conversation"
    )
    mode = getattr(guardrail_token_enforcement_mode, "value", guardrail_token_enforcement_mode)
    if input_is_conversation and mode == GuardrailTokenEnforcementMode.enforce.value:
        err.add(
            "guardrail_token_enforcement_mode",
            "conversational agent types cannot use hard token enforcement",
            "Use 'observe' mode for conversational input types.",
        )
    if err.problems:
        raise err


def _validate_conversational_output_conflict(input_type: Any, output_data_type_id: Any) -> None:
    """Deprecated shim — use :func:`_validate_agent_contract`.

    Kept so any older call site still routes through the shared invariants
    rather than re-implementing the conversational rule.
    """
    _validate_agent_contract(
        input_type=input_type,
        result_type=None,
        output_data_type_id=output_data_type_id,
    )


def _validate_agent_contract(
    *,
    input_type: Any,
    result_type: Any,
    input_data_type_id: Any = None,
    output_data_type_id: Any = None,
    input_schema: Any = None,
    output_schema: Any = None,
    input_description: Any = None,
) -> None:
    """Enforce the shared agent I/O contract invariants (task 2.6).

    Identical rules to the REST write path — the management/assistant path
    calls the same pure ``assert_contract_invariants`` and renders every
    problem as a structured, correctable field error. References passed here
    were already resolved by ``PayloadValidator.resolve_fk`` (tenant-scoped),
    so existence and same-tenant hold by construction.
    """
    from app.services.agents.io_contract import assert_contract_invariants

    problems = assert_contract_invariants(
        input_type=input_type,
        result_type=result_type,
        input_data_type_id=input_data_type_id,
        output_data_type_id=output_data_type_id,
        input_schema=input_schema,
        output_schema=output_schema,
        input_description=input_description,
    )
    if not problems:
        return
    err = ManagementValidationError()
    for problem in problems:
        err.add(
            problem.field,
            problem.message,
            "Correct this field and retry — the resolved contract preview will "
            "show the declared result type and both contracts before writing.",
        )
    raise err


def _validate_data_type_fields(fields: Any, field_name: str = "fields") -> None:
    """Mirror the REST DataTypeCreate/Update field contract: ≥1 field, no
    duplicate field names — structured errors."""
    if not isinstance(fields, list) or len(fields) == 0:
        raise structured_error(
            field_name,
            "at least one field definition is required",
            "Provide a non-empty JSON array of {name, type, ...} field definitions "
            "(type is one of: string, number, boolean, date, enum).",
        )
    names = [str(f.get("name", "")).strip() if isinstance(f, dict) else str(getattr(f, "name", "")).strip() for f in fields]
    duplicates = sorted({n for n in names if names.count(n) > 1 and n})
    if duplicates:
        raise structured_error(
            field_name,
            f"duplicate field names not allowed: {', '.join(duplicates)}",
            "Give every field definition a unique name.",
        )


async def _resolve_data_type_write_definition(
    db: AsyncSession,
    data: dict[str, Any],
    tenant_id: Any,
    *,
    obj: Any = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], bool, list[Any]]:
    """Resolve the authoritative data-type definition for a management
    create/update (task 6.6 — assistant parity with the REST write path).

    Accepts the canonical definition (``schema``), the guided projection
    (``fields``), or both (``schema`` wins). Returns
    ``(definition, projection, representable, child_specs)`` and validates the
    child-reference rules (same-tenant, one-level, no self-reference) with
    field-specific, correctable structured errors — nothing is written on a
    rejection.

    When ``obj`` is supplied (update path) the child rules are checked against
    the existing row's identity.
    """
    from app.services.agents.management_payload import Problem
    from app.services.data_types import schema_canonicalizer as canonical
    from app.services.data_types.child_references import (
        ChildReferenceError,
        ChildReferenceService,
    )
    from app.services.data_types.service import (
        DataTypeService,
        DataTypeValidationError,
    )

    schema = data.get("schema")
    fields = data.get("fields")
    if schema is not None and not isinstance(schema, dict):
        raise structured_error(
            "schema",
            "must be a JSON object (JSON Schema)",
            "Provide the canonical definition as a JSON object "
            "(properties/required, x-parthenon-child-id child references), "
            "or omit it and supply guided fields.",
        )
    if schema is None and not isinstance(fields, list):
        raise structured_error(
            "fields",
            "at least one field definition is required",
            "Provide a non-empty fields array or a canonical 'schema' object.",
        )
    if schema is None:
        _validate_data_type_fields(fields)

    try:
        definition, projection, representable = (
            DataTypeService._resolve_write_definition(schema, fields)
        )
    except DataTypeValidationError as exc:
        # Field-specific, correctable errors (SchemaProblem: field + message).
        raise ManagementValidationError(
            [
                Problem(
                    field=p.field or "schema",
                    problem=p.message,
                    remedy="Fix the definition and retry — nothing was saved.",
                )
                for p in exc.problems
            ]
        ) from exc

    specs = canonical.extract_child_references(definition)
    if specs:
        parent_shim = obj if obj is not None else _SimpleNamespace(id=None, tenant_id=tenant_id)
        try:
            await ChildReferenceService().assert_insertable(
                db, parent_shim, specs, tenant_id
            )
        except ChildReferenceError as exc:
            raise ManagementValidationError(
                [
                    Problem(
                        field=p.field or "schema",
                        problem=p.message,
                        remedy=(
                            "Reference a data type in this workspace, keep "
                            "references one level deep, and avoid "
                            "self-references — nothing was saved."
                        ),
                    )
                    for p in exc.problems
                ]
            ) from exc
    return definition, projection, representable, specs


async def _validate_sop_steps(
    db: AsyncSession, steps_raw: Any, tenant_id: Any, validator: PayloadValidator
) -> list[dict[str, Any]]:
    """Validate + resolve a typed SOP ``steps`` array (resolve-before-write).

    Mirrors the REST ``SopStepCreate`` contract (``PUT /sops/{id}/steps``):
    each step carries an integer ``order``, a ``step_type`` enum
    (skill_invocation | agent_delegation) and per-type required references —
    ``skill_id`` (id-or-name, tenant-scoped) for skill_invocation steps,
    ``target_agent_type_id`` (id-or-name) for agent_delegation steps.  The
    skill_id-XOR-target invariant is enforced with a structured error naming
    the requirement; unknown per-step fields are rejected.  The whole list
    resolves before any row is written, so an unknown reference aborts the
    call with no partial write.
    """
    from app.db.models.agents import AgentType
    from app.db.models.skills import SopStepType, Skill

    if not isinstance(steps_raw, list):
        raise structured_error(
            "steps",
            "must be a list of step objects",
            "Provide a JSON array of {order, step_type, ...} step definitions "
            "(step_type is one of: skill_invocation, agent_delegation).",
        )
    step_allowed = {"order", "step_type", "skill_id", "target_agent_type_id", "step_config", "name", "description"}
    resolved: list[dict[str, Any]] = []
    for idx, raw in enumerate(steps_raw):
        field = f"steps[{idx}]"
        if not isinstance(raw, dict):
            raise structured_error(
                field,
                "must be a step object",
                f"Each step accepts: {', '.join(sorted(step_allowed))}.",
            )
        unknown = sorted(k for k in raw if k not in step_allowed)
        if unknown:
            raise structured_error(
                field,
                f"unknown field(s): {', '.join(unknown)}",
                f"Each step accepts: {', '.join(sorted(step_allowed))}.",
            )
        order = validator.coerce_int(raw.get("order"), f"{field}.order")
        if order is None:
            raise structured_error(
                f"{field}.order",
                "is required",
                "Provide the step's integer position in the ordered list.",
            )
        step_type = validator.coerce_enum(
            SopStepType, raw.get("step_type", "skill_invocation"), f"{field}.step_type"
        )
        if step_type == SopStepType.skill_invocation:
            if raw.get("target_agent_type_id") is not None:
                raise structured_error(
                    f"{field}.target_agent_type_id",
                    "is not allowed on a skill_invocation step",
                    "skill_invocation steps require skill_id (skill id or exact name); "
                    "use step_type 'agent_delegation' with target_agent_type_id to delegate to an agent.",
                )
            skill_id = await validator.resolve_fk(
                Skill,
                raw.get("skill_id"),
                f"{field}.skill_id",
                "skill",
                required=True,
                discovery_hint="Create the skill first (create_skill) or reference it by its exact name.",
            )
            resolved.append(
                {
                    "order": order,
                    "step_type": step_type,
                    "skill_id": skill_id,
                    "target_agent_type_id": None,
                    "step_config": raw.get("step_config"),
                    "name": raw.get("name"),
                    "description": raw.get("description"),
                }
            )
        else:  # agent_delegation
            if raw.get("skill_id") is not None:
                raise structured_error(
                    f"{field}.skill_id",
                    "is not allowed on an agent_delegation step",
                    "agent_delegation steps require target_agent_type_id (agent type id or exact name); "
                    "use step_type 'skill_invocation' with skill_id to invoke a skill.",
                )
            target_agent_type_id = await validator.resolve_fk(
                AgentType,
                raw.get("target_agent_type_id"),
                f"{field}.target_agent_type_id",
                "agent type",
                required=True,
                discovery_hint="Delegation steps target an existing agent type by id or exact name.",
            )
            resolved.append(
                {
                    "order": order,
                    "step_type": step_type,
                    "skill_id": None,
                    "target_agent_type_id": target_agent_type_id,
                    "step_config": raw.get("step_config"),
                    "name": raw.get("name"),
                    "description": raw.get("description"),
                }
            )
    return resolved


async def _write_sop_steps(db: AsyncSession, sop_id: Any, resolved_steps: list[dict[str, Any]]) -> None:
    """Replace a SOP's full ordered step list (same semantics as the REST
    ``PUT /sops/{id}/steps``) and invalidate the shared permission manager
    cache for every role bound to the SOP — delegation steps change which
    agent types a role's agents may reach, so cached permission decisions
    must be dropped.
    """
    from app.db.models.agents import AgentRoleSOP
    from app.db.models.skills import SopStep
    from app.services.agents.permission_manager import get_shared_permission_manager

    await db.execute(delete(SopStep).where(SopStep.sop_id == sop_id))
    for step in resolved_steps:
        db.add(SopStep(sop_id=sop_id, **step))
    await db.flush()
    role_rows = await db.execute(
        select(AgentRoleSOP.role_id).where(AgentRoleSOP.sop_id == sop_id)
    )
    pm = get_shared_permission_manager()
    for role_id in role_rows.scalars().all():
        pm.invalidate(role_id)


def _coerce_tenant_uuid(value: Any) -> uuid.UUID | None:
    """Normalise a tenant id to ``uuid.UUID | None`` for secret AAD binding."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _sanitize_base_url_field(value: str, field: str) -> str:
    """Reject credentials embedded in a base address (structured error)."""
    from app.core.url_sanitizer import UnsafeURLError, sanitize_base_url

    try:
        return sanitize_base_url(value)
    except UnsafeURLError as exc:
        raise structured_error(field, "must not embed credentials", str(exc)) from exc


async def _build_create(
    db: AsyncSession,
    resource: str,
    model: Any,
    name: str,
    data: dict[str, Any],
    tenant_id: Any,
    user_sub: str,
    *,
    args: dict[str, Any] | None = None,
) -> Any:
    """Construct the ORM instance for a create (no sensitive fields echoed).

    Runs every payload through the shared payload validator: unknown-field
    rejection, enum coercion with valid values in the error, tenant-scoped
    id-or-name FK resolution (resolve-before-write), and structured errors.
    """
    validator = PayloadValidator(db, tenant_id)
    PayloadValidator.reject_unknown(
        data, _ALLOWED_CREATE_FIELDS.get(resource, set()), f"create_{_singular(resource)}"
    )
    if resource in _NEW_FAMILY_PLURALS:
        # Integrations / System / Tenant Admin families (Phase 3): each has its
        # own builder so it can resolve parent references and reuse the REST
        # service (credential encryption, catalogue seeding, OIDC discovery).
        return await _create_new_family(
            db, resource, name, data, tenant_id, user_sub, args or {}
        )
    if resource == "decision_tools":
        return await _create_decision_tool(db, name, data, tenant_id)
    description = data.get("description")
    is_active_raw = validator.coerce_bool(data.get("is_active", True), "is_active")
    is_active = True if is_active_raw is None else is_active_raw
    name_field = _MODELS[resource][1]
    if resource in _SLUG_PATTERN_RESOURCES and name_field == "name":
        validator.check_slug_pattern(name, "name")

    if resource == "skills":
        return model(
            tenant_id=tenant_id, name=name, description=description,
            instructions=data.get("instructions"), is_active=is_active,
        )
    if resource == "sops":
        return model(
            tenant_id=tenant_id, name=name, description=description,
            instructions=data.get("instructions"), is_active=is_active,
        )
    if resource == "agent_types":
        from app.db.models.agents import (
            AgentIdentity,
            AgentInputType,
            AgentOutputType,
            AgentRole,
            AgentType,
        )
        from app.db.models.agent_data_type import AgentDataType

        identity_id = await validator.resolve_fk(
            AgentIdentity, data.get("identity_id"), "identity_id", "agent identity"
        )
        role_id = await validator.resolve_fk(AgentRole, data.get("role_id"), "role_id", "agent role")
        output_data_type_id = await validator.resolve_fk(
            AgentDataType, data.get("output_data_type_id"), "output_data_type_id", "data type"
        )
        input_data_type_id = await validator.resolve_fk(
            AgentDataType, data.get("input_data_type_id"), "input_data_type_id", "data type"
        )
        input_type = validator.coerce_enum(
            AgentInputType, data.get("input_type", "none"), "input_type", default=AgentInputType.none
        )
        # ``output_type`` is optional: omitted → text (task) / markdown
        # (conversational). Explicit ``auto`` is rejected by the shared
        # invariants; the legacy value is never written by a new config.
        submitted_output_type = (
            validator.coerce_enum(AgentOutputType, data["output_type"], "output_type")
            if data.get("output_type") is not None
            else None
        )
        input_schema = data.get("input_schema")
        output_schema = data.get("output_schema")
        if input_schema is not None and not isinstance(input_schema, dict):
            raise structured_error(
                "input_schema", "must be a JSON object", "Provide a JSON object schema or omit it."
            )
        if output_schema is not None and not isinstance(output_schema, dict):
            raise structured_error(
                "output_schema", "must be a JSON object", "Provide a JSON object schema or omit it."
            )
        _validate_agent_contract(
            input_type=input_type,
            result_type=submitted_output_type,
            input_data_type_id=input_data_type_id,
            output_data_type_id=output_data_type_id,
            input_schema=input_schema,
            output_schema=output_schema,
        )
        conversational = input_type == AgentInputType.conversation
        effective_output_type = (
            AgentOutputType.text
            if conversational
            else (submitted_output_type or AgentOutputType.text)
        )
        guardrails = _coerce_guardrail_fields(validator, data, default_iterations=10)
        _validate_guardrails_structured(
            input_type=input_type,
            guardrail_max_iterations=guardrails["guardrail_max_iterations"],
            guardrail_max_delegation_depth=guardrails["guardrail_max_delegation_depth"],
            guardrail_max_delegated_steps=guardrails["guardrail_max_delegated_steps"],
            guardrail_execution_timeout_seconds=guardrails["guardrail_execution_timeout_seconds"],
            guardrail_token_budget=guardrails["guardrail_token_budget"],
            guardrail_token_enforcement_mode=guardrails["guardrail_token_enforcement_mode"],
        )
        return model(
            tenant_id=tenant_id, name=name, description=description,
            identity_id=identity_id, role_id=role_id,
            model_id=data.get("model_id"), system_instruction=data.get("system_instruction"),
            input_type=input_type, input_schema=input_schema,
            output_type=effective_output_type, output_schema=output_schema,
            output_data_type_id=None if conversational else output_data_type_id,
            input_data_type_id=None if conversational else input_data_type_id,
            is_active=is_active,
            guardrail_max_iterations=guardrails["guardrail_max_iterations"],
            guardrail_max_delegation_depth=guardrails["guardrail_max_delegation_depth"],
            guardrail_max_delegated_steps=guardrails["guardrail_max_delegated_steps"],
            guardrail_execution_timeout_seconds=guardrails["guardrail_execution_timeout_seconds"],
            guardrail_token_budget=guardrails["guardrail_token_budget"],
            guardrail_token_enforcement_mode=guardrails["guardrail_token_enforcement_mode"],
            guardrail_token_fallback_mode=guardrails["guardrail_token_fallback_mode"],
            guardrail_conversational_token_visibility_mode=guardrails["guardrail_conversational_token_visibility_mode"],
            guardrail_conversational_continuation_policy=guardrails["guardrail_conversational_continuation_policy"],
        )
    if resource == "agent_roles":
        return model(tenant_id=tenant_id, name=name, description=description)
    if resource == "agent_identities":
        from app.db.models.agents import AgentIdentityStatus, AgentIdentityType

        status = validator.coerce_enum(
            AgentIdentityStatus, data.get("status", "active"), "status", default=AgentIdentityStatus.active
        )
        return model(
            tenant_id=tenant_id, name=name,
            identity_type=validator.coerce_enum(
                AgentIdentityType, data.get("identity_type", "realm_user"), "identity_type"
            ),
            realm_name=data.get("realm_name"), realm_username=data.get("realm_username"),
            status=status,
        )
    if resource == "model_configs":
        from app.db.models.agents import ModelProvider

        if not data.get("provider_type"):
            raise structured_error(
                "provider_type",
                "is required",
                f"Provide one of: {', '.join(m.value for m in ModelProvider)}.",
            )
        provider_type = validator.coerce_enum(ModelProvider, data.get("provider_type"), "provider_type")
        # api_key is WRITE-ONLY: encrypted at the storage boundary (same scoped
        # envelope shape as ModelConfigService) and never echoed in any result.
        api_key = data.get("api_key")
        config_id = uuid.uuid4()
        encrypted_api_key = None
        if api_key:
            from app.core.credential_vault import get_vault
            from app.core.secret_registry import build_secret_context

            encrypted_api_key = await get_vault().encrypt_scoped(
                json.dumps({"api_key": str(api_key)}),
                build_secret_context(
                    "model_configs",
                    "encrypted_api_key",
                    config_id,
                    _coerce_tenant_uuid(tenant_id),
                ),
                db,
            )
        api_base_url = data.get("api_base_url")
        if api_base_url:
            api_base_url = _sanitize_base_url_field(api_base_url, "api_base_url")
        return model(
            id=config_id, tenant_id=tenant_id, display_name=name,
            provider_type=provider_type,
            api_base_url=api_base_url,
            encrypted_api_key=encrypted_api_key,
            enabled_models=data.get("enabled_models", []),
            is_disabled=bool(data.get("is_disabled", False)),
        )
    if resource == "schedules":
        from app.db.models.agents import AgentType
        from app.db.models.scheduling import JobTargetType

        cron = data.get("cron_expression") or data.get("cron")
        if not cron:
            raise structured_error(
                "cron_expression", "is required", "Provide a cron expression (e.g. '0 9 * * *')."
            )
        target_type = validator.coerce_enum(
            JobTargetType, data.get("target_type", "agent"), "target_type", default=JobTargetType.agent
        )
        target_id = await validator.resolve_fk(
            AgentType,
            data.get("target_id") or data.get("agent_type_id"),
            "target_id",
            "target",
            discovery_hint=" For agent schedules use the agent type id or name.",
        )
        if target_id is None:
            raise structured_error(
                "target_id", "is required", "Provide the target agent type id or exact name."
            )
        if "payload" in data and data["payload"] is not None and not isinstance(data["payload"], dict):
            raise structured_error("payload", "must be a JSON object", "Provide a JSON object payload or omit it.")
        return model(
            tenant_id=tenant_id, name=name, description=description,
            cron_expression=cron,
            target_type=target_type,
            target_id=target_id, payload=data.get("payload"),
            scheduled_by_user_id=_resolve_identity_id_for_user_sub(user_sub),
        )
    if resource == "data_types":
        slug = validator.require(data.get("slug"), "slug", "Provide a URL-safe slug (lowercase letters, digits, hyphens).")
        validator.check_slug_pattern(slug, "slug")
        # Task 6.6 — canonical-definition parity with the REST write path:
        # the definition is authoritative, the projection regenerated from it.
        from app.services.data_types import schema_canonicalizer as canonical

        definition, projection, representable, _specs = (
            await _resolve_data_type_write_definition(db, data, tenant_id)
        )
        return model(
            tenant_id=tenant_id, name=name, slug=slug,
            description=description,
            schema=definition,
            schema_version=(
                canonical.SCHEMA_VERSION_AUTHORED
                if data.get("schema") is not None
                else canonical.SCHEMA_VERSION_BACKFILLED
            ),
            is_guided_representable=representable,
            fields=projection,
        )
    if resource == "mcp_servers":
        slug = validator.require(data.get("slug"), "slug", "Provide a URL-safe slug (lowercase letters, digits, hyphens).")
        validator.check_slug_pattern(slug, "slug")
        base_url = validator.require(
            data.get("base_url"), "base_url", "Provide the MCP server base URL (e.g. https://host/mcp)."
        )
        base_url = _sanitize_base_url_field(base_url, "base_url")
        return model(
            tenant_id=tenant_id, name=name, slug=slug,
            description=description, base_url=base_url,
        )
    raise HTTPException(status_code=404, detail=f"Unknown management resource: {resource}")


def _singular(resource: str) -> str:
    """Plural registry key → singular family name (for messages)."""
    for singular, plural in _SINGULAR_TO_PLURAL.items():
        if plural == resource:
            return singular
    return resource


def _coerce_guardrail_fields(validator: PayloadValidator, data: dict[str, Any], *, default_iterations: int) -> dict[str, Any]:
    """Coerce the eight guardrail fields from tool data (defaults on absent)."""
    from app.db.models.agents import (
        GuardrailConversationalContinuationPolicy,
        GuardrailConversationalTokenVisibilityMode,
        GuardrailTokenEnforcementMode,
        GuardrailTokenFallbackMode,
    )

    return {
        "guardrail_max_iterations": validator.coerce_int(
            data.get("guardrail_max_iterations", default_iterations), "guardrail_max_iterations"
        ),
        "guardrail_max_delegation_depth": validator.coerce_int(
            data.get("guardrail_max_delegation_depth", 3), "guardrail_max_delegation_depth"
        ),
        "guardrail_max_delegated_steps": validator.coerce_int(
            data.get("guardrail_max_delegated_steps", 20), "guardrail_max_delegated_steps"
        ),
        "guardrail_execution_timeout_seconds": validator.coerce_int(
            data.get("guardrail_execution_timeout_seconds", 300), "guardrail_execution_timeout_seconds"
        ),
        "guardrail_token_budget": validator.coerce_int(data.get("guardrail_token_budget"), "guardrail_token_budget"),
        "guardrail_token_enforcement_mode": validator.coerce_enum(
            GuardrailTokenEnforcementMode,
            data.get("guardrail_token_enforcement_mode", "observe"),
            "guardrail_token_enforcement_mode",
            default=GuardrailTokenEnforcementMode.observe,
        ),
        "guardrail_token_fallback_mode": validator.coerce_enum(
            GuardrailTokenFallbackMode,
            data.get("guardrail_token_fallback_mode", "observe_and_log"),
            "guardrail_token_fallback_mode",
            default=GuardrailTokenFallbackMode.observe_and_log,
        ),
        "guardrail_conversational_token_visibility_mode": validator.coerce_enum(
            GuardrailConversationalTokenVisibilityMode,
            data.get("guardrail_conversational_token_visibility_mode", "enabled"),
            "guardrail_conversational_token_visibility_mode",
            default=GuardrailConversationalTokenVisibilityMode.enabled,
        ),
        "guardrail_conversational_continuation_policy": validator.coerce_enum(
            GuardrailConversationalContinuationPolicy,
            data.get("guardrail_conversational_continuation_policy", "allow"),
            "guardrail_conversational_continuation_policy",
            default=GuardrailConversationalContinuationPolicy.allow,
        ),
    }


def _resolve_identity_id_for_user_sub(user_sub: str) -> uuid.UUID | None:
    """Best-effort identity id for schedule provenance (never fatal)."""
    return None


async def _post_create_side_effects(db: AsyncSession, resource: str, obj: Any) -> None:
    """Side effects after a successful create (in the caller's transaction).

    Data types: regenerate the child-reference projection from the canonical
    definition (task 6.6 — parity with the REST write path).
    Schedules: best-effort APScheduler registration.
    """
    if resource == "data_types":
        from app.services.data_types.child_references import ChildReferenceService

        await ChildReferenceService().sync_from_definition(
            db, obj, obj.schema, tenant_id=obj.tenant_id
        )
        return
    if resource == "tenant_identity_providers":
        # The OIDC provider registry hot-reloads for the affected slot; the
        # discovery document was validated BEFORE the row was persisted.
        await _reload_identity_provider_registry(db, getattr(obj, "provider_scope", ""))
        return
    if resource != "schedules":
        return
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.scheduling.scheduler import get_scheduling_engine

        engine = get_scheduling_engine()
        scheduler_job_id = await engine.add_job(obj, AsyncSessionLocal)
        obj.scheduler_job_id = scheduler_job_id
        await db.flush()
    except Exception:  # noqa: BLE001 — schedule persists even if APScheduler is unavailable
        logger.warning("Failed to register schedule %s with the scheduler", obj.id)


async def _update_resource(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    if resource in _SPECIAL_UPDATE_HANDLERS:
        return await _SPECIAL_UPDATE_HANDLERS[resource](
            db, args, tenant_id, user_sub=user_sub, applied_marker=applied_marker
        )
    model, _name_field = _import_model(resource)
    serializer = _SERIALIZERS[resource]
    data = args.get("data") if isinstance(args.get("data"), dict) else {}
    obj = await _resolve_update_row(db, resource, model, args, data, tenant_id)

    try:
        await _apply_update(db, resource, obj, args, data, tenant_id, user_sub=user_sub)
    except ManagementValidationError as exc:
        raise _validation_error(exc) from exc
    except ReferenceNotFoundError as exc:
        raise _reference_error(exc) from exc
    # Agent types: the identity-binding guard runs BEFORE any binding row is
    # written (shared implementation with the REST write path).
    if resource == "agent_types":
        await _enforce_agent_type_identity_guard(
            db,
            obj,
            data,
            tenant_id,
            identity_selected="identity_id" in data,
        )
    # Agent types: skill_ids / sop_ids ADD bindings (additive merge, never a
    # replacement — existing bindings are never silently removed).  Resolution
    # happens before any row is added: unknown id/name → 404, no partial write.
    if resource == "agent_types":
        await _bind_agent_type_capabilities(db, obj, data, tenant_id)
    # Roles: skill_ids / sop_ids ADD grants (additive merge, never a removal
    # — FIX-20261031-131030).  Same resolve-before-write discipline.
    if resource == "agent_roles":
        await _bind_agent_role_capabilities(db, obj, data, tenant_id)
    # Roles: MCP session mappings + default-mapping rules (task 3.6).  Same
    # resolve-before-write discipline; structured 404/400/409 on bad input.
    role_mcp_warnings: list[str] = []
    role_auto_mapped: list[str] = []
    if resource == "agent_roles":
        try:
            role_mcp_warnings, role_auto_mapped = await _bind_agent_role_mcp_sessions(
                db, obj, data, tenant_id
            )
        except ManagementValidationError as exc:
            raise _validation_error(exc) from exc
        except ReferenceNotFoundError as exc:
            raise _reference_error(exc) from exc
    # Skills: tool_ids / tool_names ADD bindings (additive merge, never a
    # removal — FIX-20261101-000319).  Same resolve-before-write discipline.
    if resource == "skills":
        await _bind_skill_tools(db, obj, data, tenant_id)
    await _post_update_side_effects(db, resource, obj)
    await db.flush()
    # Exactly-once: the confirmed update and its applied marker commit together.
    await _commit_with_applied_marker(
        db, applied_marker, verb="update", resource=resource, record=obj
    )
    refreshed_stmt = (
        select(model)
        .where(model.id == obj.id)
        .execution_options(populate_existing=True)
    )
    for option in _eager_load_options(resource):
        refreshed_stmt = refreshed_stmt.options(option)
    refreshed = (await db.execute(refreshed_stmt)).scalar_one()
    record = serializer(refreshed)
    result: dict[str, Any] = {"record": record}
    if resource == "agent_roles":
        if role_mcp_warnings:
            result["warnings"] = result.get("warnings", []) + role_mcp_warnings
        if role_auto_mapped:
            result["auto_mapped_mcp_sessions"] = role_auto_mapped
    if resource == "skills":
        await _attach_skill_tool_bindings(db, [record], tenant_id)
        # FIX-20261101-223511: an update that TOUCHED tools but left the
        # skill with zero bindings is almost certainly a mistake — warn
        # (non-fatal) so the assistant can self-correct.
        if ("tool_ids" in data or "tool_names" in data) and (
            await _count_skill_bindings(db, obj.id) == 0
        ):
            result["warnings"] = [ZERO_BINDING_WARNING]
    await _post_process_records(db, resource, [record], tenant_id)
    _attach_new_family_result_extras(resource, obj, record, result)
    return result


async def _apply_update(
    db: AsyncSession,
    resource: str,
    obj: Any,
    args: dict[str, Any],
    data: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
) -> None:
    """Apply allowed update fields (never sensitive fields are echoed).

    Full UI-parity field sets per the parity matrix; every payload runs
    through the shared validator (unknown-field rejection, enum coercion,
    tenant-scoped id-or-name FK resolution) with structured errors.
    """
    validator = PayloadValidator(db, tenant_id)
    PayloadValidator.reject_unknown(
        data, _ALLOWED_UPDATE_FIELDS.get(resource, set()), f"update_{_singular(resource)}"
    )
    if resource in _NEW_FAMILY_PLURALS:
        await _apply_new_family_update(
            db, resource, obj, args, data, tenant_id, user_sub=user_sub
        )
        return
    if resource == "decision_tools":
        requested_name = args.get("name")
        if (
            requested_name is not None
            and str(requested_name).strip()
            and str(requested_name).strip() != obj.name
        ):
            raise structured_error(
                "name",
                "is immutable after create",
                "Create a new decision tool with the desired name instead.",
            )
        await _update_decision_tool(db, obj.id, data, tenant_id)
        return

    if "description" in data:
        obj.description = data["description"]
    if resource == "skills" or resource == "sops":
        if "instructions" in data:
            obj.instructions = data["instructions"]
        if "is_active" in data:
            obj.is_active = bool(validator.coerce_bool(data["is_active"], "is_active"))
        # SOP steps: presence = FULL REPLACEMENT of the ordered step list
        # (same semantics as REST PUT /sops/{id}/steps); absence leaves the
        # steps untouched.  Resolve-before-write, then delete + recreate, then
        # invalidate the permission cache of every role bound to the SOP.
        if resource == "sops" and "steps" in data:
            resolved = await _validate_sop_steps(db, data["steps"], tenant_id, validator)
            await _write_sop_steps(db, obj.id, resolved)
    elif resource == "agent_types":
        from app.db.models.agents import (
            AgentIdentity,
            AgentInputType,
            AgentOutputType,
            AgentRole,
        )
        from app.db.models.agent_data_type import AgentDataType

        if "identity_id" in data:
            obj.identity_id = await validator.resolve_fk(
                AgentIdentity, data["identity_id"], "identity_id", "agent identity"
            )
        if "role_id" in data:
            obj.role_id = await validator.resolve_fk(AgentRole, data["role_id"], "role_id", "agent role")
        if "output_data_type_id" in data:
            obj.output_data_type_id = await validator.resolve_fk(
                AgentDataType, data["output_data_type_id"], "output_data_type_id", "data type"
            )
        if "input_data_type_id" in data:
            obj.input_data_type_id = await validator.resolve_fk(
                AgentDataType, data["input_data_type_id"], "input_data_type_id", "data type"
            )
        if "model_id" in data:
            obj.model_id = data["model_id"]
        if "system_instruction" in data:
            obj.system_instruction = data["system_instruction"]
        if "input_schema" in data:
            if data["input_schema"] is not None and not isinstance(data["input_schema"], dict):
                raise structured_error(
                    "input_schema", "must be a JSON object", "Provide a JSON object schema or omit it."
                )
            obj.input_schema = data["input_schema"]
        if "output_schema" in data:
            if data["output_schema"] is not None and not isinstance(data["output_schema"], dict):
                raise structured_error(
                    "output_schema", "must be a JSON object", "Provide a JSON object schema or omit it."
                )
            obj.output_schema = data["output_schema"]
        effective_input_type = obj.input_type
        if "input_type" in data:
            obj.input_type = validator.coerce_enum(AgentInputType, data["input_type"], "input_type")
            effective_input_type = obj.input_type

        # ── I/O contract invariants (same rules as the REST write path) ────
        # Enforced only when a contract-relevant field is touched, so a legacy
        # row (stored ``auto`` / ``typed`` without a data type) stays editable
        # for unrelated fields — no retroactive invalidation.
        contract_fields = {
            "input_type",
            "input_data_type_id",
            "output_type",
            "output_data_type_id",
        }
        if contract_fields & set(data.keys()):
            conversational = effective_input_type == AgentInputType.conversation
            submitted_output_type = (
                validator.coerce_enum(AgentOutputType, data["output_type"], "output_type")
                if "output_type" in data
                else None
            )
            if conversational:
                # No result-type selector: force markdown, reject an explicit
                # non-markdown value or data-type assignment, clear leftovers.
                _validate_agent_contract(
                    input_type=effective_input_type,
                    result_type=submitted_output_type,
                    input_data_type_id=(
                        data.get("input_data_type_id")
                        if "input_data_type_id" in data
                        else None
                    ),
                    output_data_type_id=(
                        data.get("output_data_type_id")
                        if "output_data_type_id" in data
                        else None
                    ),
                    input_schema=obj.input_schema,
                    output_schema=obj.output_schema,
                )
                obj.output_type = AgentOutputType.text
                obj.input_data_type_id = None
                obj.output_data_type_id = None
            else:
                effective_output_type = (
                    submitted_output_type
                    if "output_type" in data
                    else obj.output_type
                )
                _validate_agent_contract(
                    input_type=effective_input_type,
                    result_type=effective_output_type,
                    input_data_type_id=obj.input_data_type_id,
                    output_data_type_id=obj.output_data_type_id,
                    input_schema=obj.input_schema,
                    output_schema=obj.output_schema,
                )
                if "output_type" in data:
                    obj.output_type = submitted_output_type
        if "is_active" in data:
            obj.is_active = bool(validator.coerce_bool(data["is_active"], "is_active"))
        # Guardrails: contract validation against the EFFECTIVE configuration
        # (provided values on top of current stored values) — mirrors REST.
        guardrail_keys = [k for k in _ALLOWED_UPDATE_FIELDS["agent_types"] if k.startswith("guardrail_")]
        if any(k in data for k in guardrail_keys):
            provided = {k: data[k] for k in guardrail_keys if k in data}
            coerced = _coerce_guardrail_fields(validator, provided, default_iterations=obj.guardrail_max_iterations)
            effective = {
                "guardrail_max_iterations": coerced["guardrail_max_iterations"] if "guardrail_max_iterations" in provided else obj.guardrail_max_iterations,
                "guardrail_max_delegation_depth": coerced["guardrail_max_delegation_depth"] if "guardrail_max_delegation_depth" in provided else obj.guardrail_max_delegation_depth,
                "guardrail_max_delegated_steps": coerced["guardrail_max_delegated_steps"] if "guardrail_max_delegated_steps" in provided else obj.guardrail_max_delegated_steps,
                "guardrail_execution_timeout_seconds": coerced["guardrail_execution_timeout_seconds"] if "guardrail_execution_timeout_seconds" in provided else obj.guardrail_execution_timeout_seconds,
                "guardrail_token_budget": coerced["guardrail_token_budget"] if "guardrail_token_budget" in provided else obj.guardrail_token_budget,
                "guardrail_token_enforcement_mode": coerced["guardrail_token_enforcement_mode"] if "guardrail_token_enforcement_mode" in provided else obj.guardrail_token_enforcement_mode,
            }
            _validate_guardrails_structured(
                input_type=effective_input_type,
                **effective,
            )
            for key, value in coerced.items():
                if key in provided:
                    setattr(obj, key, value)
    elif resource == "agent_identities":
        from app.db.models.agents import AgentIdentityStatus, AgentRole

        if "realm_name" in data:
            obj.realm_name = data["realm_name"]
        if "realm_username" in data:
            obj.realm_username = data["realm_username"]
        if "status" in data:
            obj.status = validator.coerce_enum(AgentIdentityStatus, data["status"], "status")
        # Role assignment (mapped from the REST /identities/{id}/roles concern):
        # id-or-name, ADDITIVE merge (duplicates skipped, mirrors
        # IdentityService.assign_roles), resolved BEFORE any write.
        if "role_ids" in data:
            resolved = await validator.resolve_fk_list(AgentRole, data["role_ids"], "role_ids", "agent role")
            from app.db.models.agents import AgentRoleIdentity

            existing = set(
                (
                    await db.execute(
                        select(AgentRoleIdentity.role_id).where(AgentRoleIdentity.identity_id == obj.id)
                    )
                ).scalars()
            )
            for role_id in resolved:
                if role_id in existing:  # idempotent no-op
                    continue
                db.add(AgentRoleIdentity(identity_id=obj.id, role_id=role_id))
    elif resource == "model_configs":
        from app.db.models.agents import ModelProvider

        if "display_name" in data and data["display_name"]:
            obj.display_name = str(data["display_name"])
        if "provider_type" in data:
            obj.provider_type = validator.coerce_enum(ModelProvider, data["provider_type"], "provider_type")
        if "api_base_url" in data:
            value = data["api_base_url"]
            if value:
                value = _sanitize_base_url_field(value, "api_base_url")
            obj.api_base_url = value
        if "enabled_models" in data:
            obj.enabled_models = data["enabled_models"]
        if "is_disabled" in data:
            obj.is_disabled = bool(validator.coerce_bool(data["is_disabled"], "is_disabled"))
        # api_key is WRITE-ONLY (omit = unchanged, mirrors ModelConfigUpdate):
        # encrypted at the storage boundary, never echoed.
        if data.get("api_key"):
            from app.core.credential_vault import get_vault
            from app.core.secret_registry import build_secret_context

            obj.encrypted_api_key = await get_vault().encrypt_scoped(
                json.dumps({"api_key": str(data["api_key"])}),
                build_secret_context(
                    "model_configs",
                    "encrypted_api_key",
                    obj.id,
                    _coerce_tenant_uuid(getattr(obj, "tenant_id", tenant_id)),
                ),
                db,
            )
    elif resource == "schedules":
        if "cron_expression" in data:
            cron = data["cron_expression"]
            if not cron or not str(cron).strip():
                raise structured_error(
                    "cron_expression", "must not be empty", "Provide a cron expression (e.g. '0 9 * * *')."
                )
            old_scheduler_job_id = obj.scheduler_job_id
            old_cron = obj.cron_expression
            obj.cron_expression = cron
            # Mark for scheduler re-registration when the cron actually
            # changed (best-effort swap in _post_update_side_effects).
            obj._cron_changed = bool(old_scheduler_job_id) and cron != old_cron
            obj._old_scheduler_job_id = old_scheduler_job_id
        if "payload" in data:
            if data["payload"] is not None and not isinstance(data["payload"], dict):
                raise structured_error("payload", "must be a JSON object", "Provide a JSON object payload or omit it.")
            obj.payload = data["payload"]
    elif resource == "data_types":
        if "schema" in data or "fields" in data:
            from app.services.data_types import schema_canonicalizer as canonical

            definition, projection, representable, _specs = (
                await _resolve_data_type_write_definition(db, data, tenant_id, obj=obj)
            )
            obj.schema = definition
            obj.fields = projection
            obj.is_guided_representable = representable
            if data.get("schema") is not None:
                obj.schema_version = canonical.SCHEMA_VERSION_AUTHORED
            elif getattr(obj, "schema_version", None) is None:
                obj.schema_version = canonical.SCHEMA_VERSION_BACKFILLED
            # Mark for the child-reference re-sync in the side-effects hook.
            obj._definition_changed = True
    elif resource == "mcp_servers":
        if "base_url" in data:
            if not data["base_url"] or not str(data["base_url"]).strip():
                raise structured_error(
                    "base_url", "must not be empty", "Provide the MCP server base URL."
                )
            obj.base_url = _sanitize_base_url_field(data["base_url"], "base_url")
    # Common: allow renaming via the top-level "name" argument (or data.name).
    new_name = args.get("name") or data.get("name")
    if new_name:
        new_name = str(new_name).strip()
        name_field = _MODELS[resource][1]
        if resource in _SLUG_PATTERN_RESOURCES and name_field == "name":
            validator.check_slug_pattern(new_name, "name")
        if name_field == "display_name":
            # Providers / identity providers carry a display name, not a name.
            obj.display_name = new_name
        else:
            setattr(obj, "name", new_name)


async def _post_update_side_effects(db: AsyncSession, resource: str, obj: Any) -> None:
    """Side effects after a successful update (in the caller's transaction).

    Data types: when the definition changed, regenerate the child-reference
    projection from the canonical definition (task 6.6). Schedules: when the
    cron expression changed and the job was registered, swap the APScheduler
    registration (remove old trigger, add the new one).

    Plan staleness: an edit through the management toolset is the same
    impacting change as the REST path, so the agents whose authored plans
    depend on the edited resource are push-stamped here.
    """
    from app.services.agents.config_change_service import AgentConfigChangeService

    if resource == "sops":
        await AgentConfigChangeService.mark_sop_changed(db, obj.id)
    elif resource == "skills":
        await AgentConfigChangeService.mark_skill_changed(db, obj.id)
    elif resource == "agent_roles":
        await AgentConfigChangeService.mark_role_changed(db, obj.id)
    elif resource == "data_types":
        await AgentConfigChangeService.mark_data_type_changed(db, obj.id)
        from app.services.system_one.decision_tool_service import (
            DecisionToolService,
        )

        await DecisionToolService().refresh_descriptions_for_data_type(db, obj.id)
    elif resource == "decision_tools":
        await AgentConfigChangeService.mark_decision_tool_changed(db, obj.id)
    elif resource == "agent_types":
        await AgentConfigChangeService.mark_agents(db, [obj.id])

    if resource == "data_types" and getattr(obj, "_definition_changed", False):
        from app.services.data_types.child_references import ChildReferenceService

        await ChildReferenceService().sync_from_definition(
            db, obj, obj.schema, tenant_id=obj.tenant_id
        )
        delattr(obj, "_definition_changed")
        return
    if resource == "tenant_identity_providers":
        await _reload_identity_provider_registry(db, getattr(obj, "provider_scope", ""))
        return
    if resource != "schedules":
        return
    old_job_id = getattr(obj, "_old_scheduler_job_id", None)
    cron_changed = getattr(obj, "_cron_changed", False)
    if not (cron_changed and old_job_id):
        return
    try:
        from app.db.session import AsyncSessionLocal
        from app.services.scheduling.scheduler import get_scheduling_engine

        engine = get_scheduling_engine()
        try:
            await engine.remove_job(old_job_id)
        except Exception:  # noqa: BLE001 — stale registration is non-fatal
            logger.info("Old scheduler registration %s already gone", old_job_id)
        scheduler_job_id = await engine.add_job(obj, AsyncSessionLocal)
        obj.scheduler_job_id = scheduler_job_id
        await db.flush()
    except Exception:  # noqa: BLE001 — schedule persists even if APScheduler is unavailable
        logger.warning("Failed to re-register schedule %s with the scheduler", obj.id)
    finally:
        # Never leak the transient markers onto the ORM object.
        for marker in ("_cron_changed", "_old_scheduler_job_id"):
            try:
                delattr(obj, marker)
            except AttributeError:
                pass


# ── Agent-type skill/SOP binding helpers (FIX-20261031-071721) ──────────────


async def _resolve_capability_ids(
    db: AsyncSession, tenant_id: Any, values: Any, kind: str
) -> list[uuid.UUID]:
    """Resolve a list of skill/SOP id-or-name values to tenant-scoped UUIDs.

    Accepts raw UUIDs (id lookup) or names (name lookup), mirroring the rest
    of the toolset's id-or-name resolution.  Every value must exist within
    the calling tenant — anything else raises a structured 404 with a clear
    message (the caller resolves the WHOLE set before writing, so an unknown
    value never leaves a partial write behind).
    """
    from app.db.models.skills import Skill, Sop

    model = Skill if kind == "skill" else Sop
    if not isinstance(values, list):
        raise HTTPException(status_code=400, detail=f"{kind}_ids must be a list of ids or names")
    resolved: list[uuid.UUID] = []
    for raw in values:
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        stmt = select(model).where(model.tenant_id == tenant_id)
        obj_id = _parse_uuid(raw_str)
        if obj_id is not None:
            stmt = stmt.where(model.id == obj_id)
        else:
            stmt = stmt.where(model.name == raw_str)
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"{kind} not found in this workspace: '{raw_str}'. Create "
                    f"the {kind} first (create_{kind}) or use its exact id/name."
                ),
            )
        resolved.append(row.id)
    return resolved


async def _bind_agent_type_capabilities(
    db: AsyncSession, agent_type: Any, data: dict[str, Any], tenant_id: Any
) -> None:
    """Apply ``skill_ids`` / ``sop_ids`` from tool data onto an agent type.

    Semantics (ADDITIVE MERGE — documented in the tool schema descriptions):
    the provided skills/SOPs are ADDED to the agent type's existing binding
    set.  Existing bindings are NEVER silently removed — the management
    toolset has no delete verb and stays non-destructive.  Re-binding an
    already-bound pair is an idempotent no-op success.  New bindings follow
    the ``order`` convention (0-based, appended after the current maximum).
    """
    from app.db.models.agents import AgentTypeSkillBinding, AgentTypeSopBinding

    if "skill_ids" not in data and "sop_ids" not in data:
        return

    # Resolve everything FIRST — unknown values abort with 404 before any
    # binding row is added (no partial write).
    skill_ids: list[uuid.UUID] = []
    sop_ids: list[uuid.UUID] = []
    if "skill_ids" in data:
        skill_ids = await _resolve_capability_ids(db, tenant_id, data["skill_ids"], "skill")
    if "sop_ids" in data:
        sop_ids = await _resolve_capability_ids(db, tenant_id, data["sop_ids"], "sop")

    if skill_ids:
        existing = set(
            (
                await db.execute(
                    select(AgentTypeSkillBinding.skill_id).where(
                        AgentTypeSkillBinding.agent_type_id == agent_type.id
                    )
                )
            ).scalars()
        )
        next_order = (
            (
                await db.execute(
                    select(func.max(AgentTypeSkillBinding.order)).where(
                        AgentTypeSkillBinding.agent_type_id == agent_type.id
                    )
                )
            ).scalar()
            or -1
        ) + 1
        for skill_id in skill_ids:
            if skill_id in existing:  # idempotent no-op
                continue
            db.add(
                AgentTypeSkillBinding(
                    agent_type_id=agent_type.id, skill_id=skill_id, order=next_order
                )
            )
            next_order += 1

    if sop_ids:
        existing = set(
            (
                await db.execute(
                    select(AgentTypeSopBinding.sop_id).where(
                        AgentTypeSopBinding.agent_type_id == agent_type.id
                    )
                )
            ).scalars()
        )
        next_order = (
            (
                await db.execute(
                    select(func.max(AgentTypeSopBinding.order)).where(
                        AgentTypeSopBinding.agent_type_id == agent_type.id
                    )
                )
            ).scalar()
            or -1
        ) + 1
        for sop_id in sop_ids:
            if sop_id in existing:  # idempotent no-op
                continue
            db.add(
                AgentTypeSopBinding(
                    agent_type_id=agent_type.id, sop_id=sop_id, order=next_order
                )
            )
            next_order += 1


async def _bind_agent_role_capabilities(
    db: AsyncSession, agent_role: Any, data: dict[str, Any], tenant_id: Any
) -> None:
    """Apply ``skill_ids`` / ``sop_ids`` from tool data onto an agent role.

    Role-based agents resolve their runtime tool access from the ROLE's
    skill/SOP assignments (``AgentRoleSkill`` / ``AgentRoleSOP``), so granting
    the skill to the agent's role is what makes it accessible at runtime.

    Semantics (ADDITIVE MERGE — documented in the tool schema descriptions):
    provided skills/SOPs are ADDED to the role's existing grant set; existing
    grants are NEVER silently removed (the management toolset has no delete
    verb and stays non-destructive); re-granting an already-granted pair is an
    idempotent no-op success.  All identifiers are resolved BEFORE rows are
    added — an unknown id/name raises a structured 404 with an actionable
    message and leaves no partial write behind.
    """
    from app.db.models.agents import AgentRoleSkill, AgentRoleSOP

    if "skill_ids" not in data and "sop_ids" not in data:
        return

    # Resolve everything FIRST — unknown values abort with 404 before any
    # grant row is added (no partial write).
    skill_ids: list[uuid.UUID] = []
    sop_ids: list[uuid.UUID] = []
    if "skill_ids" in data:
        skill_ids = await _resolve_capability_ids(db, tenant_id, data["skill_ids"], "skill")
    if "sop_ids" in data:
        sop_ids = await _resolve_capability_ids(db, tenant_id, data["sop_ids"], "sop")

    if skill_ids:
        existing = set(
            (
                await db.execute(
                    select(AgentRoleSkill.skill_id).where(
                        AgentRoleSkill.role_id == agent_role.id
                    )
                )
            ).scalars()
        )
        for skill_id in skill_ids:
            if skill_id in existing:  # idempotent no-op
                continue
            db.add(AgentRoleSkill(role_id=agent_role.id, skill_id=skill_id))

    if sop_ids:
        existing = set(
            (
                await db.execute(
                    select(AgentRoleSOP.sop_id).where(
                        AgentRoleSOP.role_id == agent_role.id
                    )
                )
            ).scalars()
        )
        for sop_id in sop_ids:
            if sop_id in existing:  # idempotent no-op
                continue
            db.add(AgentRoleSOP(role_id=agent_role.id, sop_id=sop_id))


async def _resolve_mcp_session_for_server(
    db: AsyncSession, server: Any, raw: Any, field: str
) -> Any:
    """Resolve an MCP session id-or-name scoped to a known server.

    Session names are only unique PER SERVER (uq_mcp_session_server_name), so
    the name is resolved against the given server, never globally.  A
    UUID-shaped value is resolved by id (and still validated to belong to the
    server by the caller).
    """
    from app.db.models.mcp_hub import McpSession

    raw_str = str(raw or "").strip()
    if not raw_str:
        raise structured_error(field, "is required", "Provide the MCP session id or exact name.")
    if is_uuid_shaped(raw_str):
        session = (
            await db.execute(select(McpSession).where(McpSession.id == uuid.UUID(raw_str)))
        ).scalar_one_or_none()
        if session is None:
            raise ReferenceNotFoundError(f"MCP session '{raw_str}' was not found.")
        return session
    from app.db.models.mcp_hub import McpSession, McpSessionAuthType

    raw_str = str(raw or "").strip()
    if not raw_str:
        raise structured_error(field, "is required", "Provide the MCP session id or exact name.")
    if is_uuid_shaped(raw_str):
        session = (
            await db.execute(select(McpSession).where(McpSession.id == uuid.UUID(raw_str)))
        ).scalar_one_or_none()
        if session is None:
            raise ReferenceNotFoundError(f"MCP session '{raw_str}' was not found.")
        return session
    session = (
        await db.execute(
            select(McpSession).where(McpSession.server_id == server.id, McpSession.name == raw_str)
        )
    ).scalar_one_or_none()
    if session is None:
        available = await _describe_server_sessions(db, server.id)
        # The name may actually be an auth TYPE (e.g. 'passthrough') — a common
        # model mistake.  If it matches an auth-type value (case-insensitive),
        # resolve by auth_type on this server instead of failing outright.
        auth_match = next(
            (a for a in McpSessionAuthType if a.value.lower() == raw_str.lower()),
            None,
        )
        if auth_match is not None:
            candidates = (
                await db.execute(
                    select(McpSession)
                    .where(
                        McpSession.server_id == server.id,
                        McpSession.auth_type == auth_match,
                        McpSession.is_active.is_(True),
                    )
                    .order_by(McpSession.is_default.desc(), McpSession.created_at)
                )
            ).scalars().all()
            if candidates:
                return candidates[0]
            raise ReferenceNotFoundError(
                f"MCP session '{raw_str}' was not found on MCP server '{server.name}'. "
                f"'{raw_str}' is an auth TYPE, not a session name, and this server has no "
                f"active session with '{auth_match.value}' auth. {available}"
            )
        raise ReferenceNotFoundError(
            f"MCP session '{raw_str}' was not found on MCP server '{server.name}'. {available}"
        )
    return session


async def _describe_server_sessions(db: AsyncSession, server_id: Any) -> str:
    """Human-readable list of a server's active sessions (name + auth type)."""
    from app.db.models.mcp_hub import McpSession

    rows = (
        await db.execute(
            select(McpSession)
            .where(McpSession.server_id == server_id, McpSession.is_active.is_(True))
            .order_by(McpSession.is_default.desc(), McpSession.created_at)
        )
    ).scalars().all()
    if not rows:
        return "This MCP server has no active sessions."
    listed = ", ".join(f"{s.name} ({s.auth_type.value})" for s in rows)
    return f"Available sessions on this server: {listed}. " \
        "'passthrough' is an auth TYPE, not a session name."


async def _bind_agent_role_mcp_sessions(
    db: AsyncSession, agent_role: Any, data: dict[str, Any], tenant_id: Any
) -> tuple[list[str], list[str]]:
    """Apply ``mcp_session_mappings`` + the default-mapping rules to a role.

    MCP tools only work for an agent if its role has an MCP session mapped
    for every MCP server the role's skills touch.  Semantics:

    - Explicit ``mcp_session_mappings`` (``[{server, session}]``, both
      id-or-name) are ADDITIVE: they add mappings, never remove existing
      ones.  The session must belong to the named server (structured error
      otherwise); one session per (role, server) — re-sending the same pair
      is an idempotent no-op, mapping the server to a DIFFERENT session is a
      409 conflict (the toolset has no delete verb and never silently
      re-points credentials).
    - Default rules then run over the role's FULL effective MCP server set
      (role skills → skill tool bindings → tools' servers): an unmapped
      server with a passthrough session is AUTO-mapped to it; an unmapped
      server with exactly one active session is AUTO-mapped to it; an
      unmapped server with multiple non-passthrough sessions is AUTO-mapped
      to the FIRST one (deterministic order: ``is_default`` DESC, then
      ``created_at`` ASC) and a structured WARNING is returned telling the
      assistant to CONFIRM the choice with the user (listing alternative
      sessions for re-mapping).  Every server is always mapped — ambiguity
      becomes a confirm-with-user warning, never a blocking question.

    Returns ``(warnings, auto_mapped_descriptions)``.
    """
    from app.db.models.agents import AgentRoleMcpSession, AgentRoleSkill
    from app.db.models.mcp_hub import McpSession, McpSessionAuthType, McpServer
    from app.db.models.skills import SkillToolBinding
    from app.db.models.skills import SkillToolBinding
    from app.db.models.mcp_hub import McpTool

    validator = PayloadValidator(db, tenant_id)
    warnings: list[str] = []
    auto_mapped: list[str] = []

    # Existing (role, server) → session map.
    mapped: dict[uuid.UUID, uuid.UUID] = {}
    existing_rows = (
        await db.execute(
            select(AgentRoleMcpSession).where(AgentRoleMcpSession.role_id == agent_role.id)
        )
    ).scalars().all()
    for row in existing_rows:
        mapped[row.server_id] = row.mcp_session_id

    # ── 1. Explicit mappings (resolve-before-write, no partial write) ──────
    if "mcp_session_mappings" in data:
        raw_list = data["mcp_session_mappings"]
        if not isinstance(raw_list, list):
            raise structured_error(
                "mcp_session_mappings",
                "must be a list",
                "Provide a list of {server, session} objects (ids or names).",
            )
        provided_servers: set[uuid.UUID] = set()
        for idx, item in enumerate(raw_list):
            field = f"mcp_session_mappings[{idx}]"
            if not isinstance(item, dict) or not item.get("server") or not item.get("session"):
                raise structured_error(
                    field,
                    "must be an object with 'server' and 'session'",
                    "Provide {\"server\": <id-or-name>, \"session\": <id-or-name>}.",
                )
            server_id_resolved = await validator.resolve_fk(
                McpServer, item["server"], f"{field}.server", "MCP server"
            )
            server = (
                await db.execute(select(McpServer).where(McpServer.id == server_id_resolved))
            ).scalar_one()
            session = await _resolve_mcp_session_for_server(
                db, server, item["session"], f"{field}.session"
            )
            if session.server_id != server.id:
                raise structured_error(
                    f"{field}.session",
                    "does not belong to the given server",
                    f"Session '{session.name}' belongs to a different MCP server; pick a "
                    "session configured on this server (see get_mcp_server).",
                )
            if server.id in provided_servers:
                raise structured_error(
                    field,
                    "names the same server twice",
                    "Send at most one explicit mapping per MCP server per call.",
                )
            provided_servers.add(server.id)
            previous = mapped.get(server.id)
            if previous is not None:
                if previous == session.id:
                    continue  # idempotent no-op
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "conflict",
                        "field": field,
                        "problem": (
                            f"role already maps MCP server '{server.name}' to another session"
                        ),
                        "remedy": (
                            "One session per server per role; existing mappings are never "
                            "silently re-pointed. Keep the existing mapping or (via the Web "
                            "UI role editor) remove it first."
                        ),
                    },
                )
            mapped[server.id] = session.id
            db.add(
                AgentRoleMcpSession(
                    role_id=agent_role.id, server_id=server.id, mcp_session_id=session.id
                )
            )

    # ── 2. Default rules over the effective MCP server set ─────────────────
    # role → AgentRoleSkill → SkillToolBinding → McpTool.server_id (the same
    # traversal the permission resolver uses at runtime).
    effective_server_ids = (
        (
            await db.execute(
                select(McpTool.server_id)
                .distinct()
                .join(SkillToolBinding, SkillToolBinding.tool_id == McpTool.id)
                .join(AgentRoleSkill, AgentRoleSkill.skill_id == SkillToolBinding.skill_id)
                .where(
                    AgentRoleSkill.role_id == agent_role.id,
                    McpTool.tenant_id == tenant_id,
                )
            )
        )
        .scalars()
        .all()
    )
    for server_id in effective_server_ids:
        if server_id in mapped:
            continue
        server = (
            await db.execute(select(McpServer).where(McpServer.id == server_id))
        ).scalar_one_or_none()
        sessions = (
            (
                await db.execute(
                    select(McpSession)
                    .where(
                        McpSession.server_id == server_id, McpSession.is_active.is_(True)
                    )
                    .order_by(McpSession.is_default.desc(), McpSession.created_at)
                )
            )
            .scalars()
            .all()
        )
        server_label = server.name if server is not None else str(server_id)
        if not sessions:
            warnings.append(
                f"MCP server '{server_label}' has no sessions configured — create a session "
                "on the server (MCP Hub) before agents using this role can call its tools."
            )
            continue
        passthrough = [s for s in sessions if s.auth_type == McpSessionAuthType.passthrough]
        chosen = None
        reason = ""
        if passthrough:
            chosen = next((s for s in passthrough if s.is_default), passthrough[0])
            reason = "passthrough"
        elif len(sessions) == 1:
            chosen = sessions[0]
            reason = "only session"
        elif len(sessions) > 1:
            chosen = sessions[0]
            reason = "first of multiple (deterministic: is_default DESC, created_at ASC)"
            names = ", ".join(sorted(s.name for s in sessions))
            warnings.append(
                f"MCP server '{server_label}' has {len(sessions)} sessions; defaulted to "
                f"'{chosen.name}' ({chosen.auth_type.value}) — confirm with the user; "
                f"alternatives: {names}"
            )
        if chosen is not None:
            mapped[server_id] = chosen.id
            db.add(
                AgentRoleMcpSession(
                    role_id=agent_role.id, server_id=server_id, mcp_session_id=chosen.id
                )
            )
            auto_mapped.append(
                f"{server_label} → session {chosen.name} (auto-mapped: {reason})"
            )
            continue
    return warnings, auto_mapped


# ── Skill ↔ tool binding helpers (FIX-20261101-000319) ──────────────────────


async def _resolve_skill_tool_ids(
    db: AsyncSession, tenant_id: Any, tool_ids: Any, tool_names: Any
) -> list[uuid.UUID]:
    """Resolve ``tool_ids`` / ``tool_names`` skill data to tenant-scoped UUIDs.

    ``tool_ids`` entries are McpTool UUIDs (or a virtual decision-tool id);
    ``tool_names`` entries are canonical ``server____tool`` names (including
    ``cc____`` Control Center tools and ``decision____<name>`` decision
    tools), bare original names, or UUIDs.  Every value must resolve to an
    existing McpTool row or an ENABLED decision tool WITHIN the calling
    tenant — anything else raises a structured 404 with an actionable
    message.  The WHOLE set is resolved before any write, so an unknown value
    never leaves a partial write.
    """
    from app.db.models.mcp_hub import McpTool
    from app.services.agents.tool_naming import TOOL_SEPARATOR, build_tool_name

    if tool_ids is None and tool_names is None:
        return []
    if tool_ids is not None and not isinstance(tool_ids, list):
        raise HTTPException(status_code=400, detail="tool_ids must be a list of ids")
    if tool_names is not None and not isinstance(tool_names, list):
        raise HTTPException(
            status_code=400, detail="tool_names must be a list of tool names"
        )

    resolved: list[uuid.UUID] = []

    async def _by_id_str(raw_str: str) -> McpTool | None:
        obj_id = _parse_uuid(raw_str)
        if obj_id is None:
            return None
        return (
            await db.execute(
                select(McpTool).where(
                    McpTool.id == obj_id, McpTool.tenant_id == tenant_id
                )
            )
        ).scalar_one_or_none()

    async def _by_name(raw_str: str) -> McpTool | None:
        candidates = [raw_str]
        if TOOL_SEPARATOR in raw_str:
            server, bare = raw_str.split(TOOL_SEPARATOR, 1)
            candidates.append(build_tool_name(server, bare))
        stmt = select(McpTool).where(
            McpTool.tenant_id == tenant_id,
            McpTool.name.in_(candidates) | McpTool.original_name.in_(candidates),
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def _decision_ref(raw_str: str) -> uuid.UUID | None:
        """Resolve a decision tool id / ``decision____<name>`` / name to its
        virtual tool id (enabled tools only — mirrors the REST skill path)."""
        from app.services.system_one.decision_tool_service import (
            DecisionToolService,
            decision_tool_virtual_tool_id,
            resolve_virtual_tool_id,
        )

        parsed = _parse_uuid(raw_str)
        if parsed is not None:
            tool = await resolve_virtual_tool_id(db, parsed, tenant_id)
            return decision_tool_virtual_tool_id(tool.id) if tool else None
        name = raw_str
        if raw_str.startswith(f"decision{TOOL_SEPARATOR}"):
            name = raw_str.split(TOOL_SEPARATOR, 1)[1]
        tool = await DecisionToolService().get_by_name(db, name, tenant_id)
        if tool is not None and tool.enabled:
            return decision_tool_virtual_tool_id(tool.id)
        return None

    for raw in (tool_ids or []):
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        tool = await _by_id_str(raw_str)
        if tool is None:
            tool = await _by_name(raw_str)
        if tool is None:
            decision_id = await _decision_ref(raw_str)
            if decision_id is not None:
                resolved.append(decision_id)
                continue
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Tool not found in this workspace: '{raw_str}'. "
                    f"Discover MCP tools with get_mcp_server (its 'tools' list) "
                    f"and decision tools with list_decision_tools; use the exact "
                    f"canonical server____tool / decision____<name> name or tool id."
                ),
            )
        resolved.append(tool.id)

    for raw in (tool_names or []):
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        tool = await _by_name(raw_str)
        if tool is None:
            tool = await _by_id_str(raw_str)
        if tool is None:
            decision_id = await _decision_ref(raw_str)
            if decision_id is not None:
                resolved.append(decision_id)
                continue
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Tool not found in this workspace: '{raw_str}'. "
                    f"Discover MCP tools with get_mcp_server (its 'tools' list) "
                    f"and decision tools with list_decision_tools; use the exact "
                    f"canonical server____tool name (e.g. 'supabase____run_sql', "
                    f"'cc____create_skill', or 'decision____<name>')."
                ),
            )
        resolved.append(tool.id)

    return resolved


async def _bind_skill_tools(
    db: AsyncSession, skill: Any, data: dict[str, Any], tenant_id: Any
) -> None:
    """Apply ``tool_ids`` / ``tool_names`` from tool data onto a skill.

    Semantics (ADDITIVE MERGE — documented in the tool schema descriptions):
    the provided MCP tools are ADDED to the skill's existing binding set.
    Existing bindings are NEVER silently removed (the management toolset
    has no delete verb and stays non-destructive); re-binding an
    already-bound tool is an idempotent no-op success.  All identifiers are
    resolved BEFORE rows are added — an unknown tool raises a structured
    404 with an actionable message and leaves no partial write behind.
    """
    from app.db.models.skills import SkillToolBinding

    if "tool_ids" not in data and "tool_names" not in data:
        return

    resolved = await _resolve_skill_tool_ids(
        db, tenant_id, data.get("tool_ids"), data.get("tool_names")
    )
    if not resolved:
        return

    existing = set(
        (
            await db.execute(
                select(SkillToolBinding.tool_id).where(
                    SkillToolBinding.skill_id == skill.id
                )
            )
        ).scalars()
    )
    next_order = (
        (
            await db.execute(
                select(func.max(SkillToolBinding.order)).where(
                    SkillToolBinding.skill_id == skill.id
                )
            )
        ).scalar()
        or -1
    ) + 1
    for tool_id in resolved:
        if tool_id in existing:  # idempotent no-op
            continue
        db.add(SkillToolBinding(skill_id=skill.id, tool_id=tool_id, order=next_order))
        next_order += 1


# ═══════════════════════════════════════════════════════════════════════════
# Integrations / System / Tenant Admin families
# (expand-cc-assistant-tool-coverage — Phase 3)
# ═══════════════════════════════════════════════════════════════════════════
#
# The registry (``system_tool_registry._MANAGEMENT_RESOURCES``) is the single
# source of truth for the family set, verb subsets and parent scopes.  This
# section derives its dispatch metadata from that table and adds the handlers
# for the eighteen families beyond the original Agents-menu set.
#
# Invariants enforced here:
#   * every query is tenant-scoped — children without a direct ``tenant_id``
#     column (MCP sessions) are constrained through their owning parent row;
#   * a parent reference resolves id-or-name INSIDE the session tenant BEFORE
#     anything is written (unknown / foreign → structured 404, no partial write);
#   * read-only observation families have NO reachable write path;
#   * serializers emit ids, names, status and configured indicators only —
#     never a secret, hash, token or ciphertext;
#   * credential fields are write-only (omitting one on update preserves the
#     stored value) and credential-minting results state the UI delivery path.

#: The ten ORIGINAL Agents-menu families handled by the legacy per-family
#: branches above.  Everything else the registry declares is a Phase-3 family
#: (the registry remains the family source of truth; this is only the boundary
#: between the legacy handler shape and the new builder shape).
_LEGACY_FAMILY_SINGULARS: frozenset[str] = frozenset(
    {
        "skill",
        "sop",
        "agent_type",
        "agent_role",
        "agent_identity",
        "model_config",
        "schedule",
        "data_type",
        "mcp_server",
        "decision_tool",
    }
)


def _registry_family_specs() -> tuple[Any, ...]:
    from app.services.agents.system_tool_registry import _MANAGEMENT_RESOURCES

    return _MANAGEMENT_RESOURCES


#: singular → registry family spec (derived, never a second family list).
_FAMILY_SPECS: dict[str, Any] = {spec.singular: spec for spec in _registry_family_specs()}

_NEW_FAMILY_SINGULARS: frozenset[str] = frozenset(_FAMILY_SPECS) - _LEGACY_FAMILY_SINGULARS
_NEW_FAMILY_PLURALS: frozenset[str] = frozenset(
    _FAMILY_SPECS[singular].plural for singular in _NEW_FAMILY_SINGULARS
)

#: Every plural key the registry can dispatch (used to fail closed on unknown
#: resources before any handler — and therefore any permission shortcut — runs).
_KNOWN_MANAGEMENT_PLURALS: frozenset[str] = frozenset(
    spec.plural for spec in _registry_family_specs()
)

#: Read-only observation families: no create/update/revoke handler exists.
_READ_ONLY_FAMILY_PLURALS: frozenset[str] = frozenset(
    spec.plural for spec in _registry_family_specs() if spec.read_only
)

#: Children scoped through their owning parent row (no direct ``tenant_id``).
_TENANT_SCOPE_VIA_PARENT: frozenset[str] = frozenset(
    {"mcp_sessions", "api_sessions"}
)

#: Default ordering column name for families whose identity is not a name.
_LIST_ORDER_FIELDS: dict[str, str] = {
    "notification_logs": "created_at",
    "permission_policies": "created_at",
    "tenant_members": "created_at",
    "tenant_invitations": "created_at",
    "tenant_settings": "key",
}


def _enum_value(value: Any) -> Any:
    """Enum → its wire value (plain values pass through)."""
    if value is None:
        return None
    return value.value if hasattr(value, "value") else value


def _iso(value: Any) -> Any:
    """Datetime → ISO-8601 string (anything else passes through)."""
    return value.isoformat() if hasattr(value, "isoformat") else value


def _loaded_attr(obj: Any, attr: str) -> Any:
    """Read a relationship ONLY when it is eagerly loaded (async-safe)."""
    try:
        if attr in sa_inspect(obj).unloaded:
            return None
    except Exception:  # noqa: BLE001 — inspection is best-effort
        return getattr(obj, attr, None)
    return getattr(obj, attr, None)


def _loaded_list(obj: Any, attr: str) -> list[Any]:
    value = _loaded_attr(obj, attr)
    return list(value) if value else []


def _scoped_select(model: Any, resource: str, tenant_id: Any) -> Any:
    """Tenant-scoped SELECT for one family (children via their parent row).

    Mirrors the REST reads: a session is addressable only through a server of
    the calling tenant, so a foreign ``(server_id, session_id)`` pair is
    indistinguishable from a missing row.
    """
    stmt = select(model)
    if resource in _TENANT_SCOPE_VIA_PARENT:
        from app.db.models.mcp_hub import McpServer

        return stmt.join(McpServer, McpServer.id == model.server_id).where(
            McpServer.tenant_id == tenant_id
        )
    return stmt.where(model.tenant_id == tenant_id)


def _list_order_column(resource: str, model: Any) -> Any:
    field = _LIST_ORDER_FIELDS.get(resource) or _MODELS[resource][1]
    column = getattr(model, field, None)
    return column if column is not None else model.id


async def _guard_tenant_manager(
    db: AsyncSession, user_sub: str, tenant_id: Any
) -> None:
    """Mirror REST's ``require_tenant_manager`` for member/invitation writes.

    The exact permission pair is already enforced by ``_authorize`` (which also
    requires an ACTIVE membership).  REST additionally requires the caller's
    membership to hold a manager role; mirror that here.  Identity-plane
    resolution is best-effort: when the caller cannot be resolved the permission
    gate above is the authority (never a weaker answer for a real user).
    """
    if not user_sub:
        return
    from app.db.models.platform_user import PlatformUser
    from app.db.models.tenant import TenantRole
    from app.db.models.tenant_membership import (
        TenantUserMembership,
        TenantUserMembershipStatus,
    )
    from app.db.tenant_scoping import execute_unscoped

    try:
        user = (
            await execute_unscoped(
                db, select(PlatformUser).where(PlatformUser.sub == user_sub)
            )
        ).scalars().first()
    except Exception:  # noqa: BLE001 — resolution is best-effort
        logger.debug("Tenant-manager guard: could not resolve sub %s", user_sub)
        return
    if user is None:
        return
    membership = (
        await db.execute(
            select(TenantUserMembership).where(
                TenantUserMembership.tenant_id == tenant_id,
                TenantUserMembership.user_id == user.id,
                TenantUserMembership.status == TenantUserMembershipStatus.active,
            )
        )
    ).scalars().first()
    if membership is None:
        return  # ``_authorize`` owns the no-membership 403
    if membership.is_root:
        return  # the immutable owner always manages the workspace
    if membership.tenant_role not in {TenantRole.tenant_admin, TenantRole.platform_admin}:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "tenant_manager_required",
                "message": "Tenant admin access is required for member and invitation changes.",
            },
        )


async def _is_permitted(
    db: AsyncSession, user_sub: str, resource_type: str, action: str, tenant_id: Any
) -> bool:
    """Best-effort ``(resource_type, action)`` check for a per-child indicator."""
    if not user_sub:
        return False
    try:
        await _authorize(db, user_sub, resource_type, action, tenant_id)
        return True
    except HTTPException:
        return False


# ── Parent-scope resolution ────────────────────────────────────────────────


#: parent family → (model module, class, name fields) used to resolve a parent
#: reference id-or-name INSIDE the session tenant.
_PARENT_LOOKUPS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "mcp_server": ("app.db.models.mcp_hub", "McpServer", ("slug", "name")),
    "api_integration": ("app.db.models.mcp_hub", "McpServer", ("slug", "name")),
    "decision_model_provider": (
        "app.db.models.system_one_provider_config",
        "SystemOneProviderConfig",
        ("display_name",),
    ),
    "user_role": ("app.db.models.identity", "Role", ("name",)),
}


async def _resolve_parent_row_id(
    db: AsyncSession,
    parent_family: str,
    raw: Any,
    field: str,
    tenant_id: Any,
) -> uuid.UUID:
    """Resolve a parent reference (id or exact name) within the tenant."""
    import importlib

    lookup = _PARENT_LOOKUPS.get(parent_family)
    if lookup is None:  # pragma: no cover — registry declares known parents
        raise ReferenceNotFoundError(
            f"Unsupported parent family '{parent_family}' for field '{field}'."
        )
    module_name, class_name, name_fields = lookup
    model = getattr(importlib.import_module(module_name), class_name)
    text = str(raw).strip()
    parsed = _parse_uuid(text)
    stmt = select(model).where(model.tenant_id == tenant_id)
    if parent_family == "api_integration":
        from app.db.models.mcp_hub import McpServerKind

        stmt = stmt.where(model.kind == McpServerKind.api)
    elif parent_family == "mcp_server":
        from app.db.models.mcp_hub import McpServerKind

        stmt = stmt.where(model.kind == McpServerKind.mcp)
    if parsed is not None:
        stmt = stmt.where(model.id == parsed)
    else:
        stmt = stmt.where(
            or_(*[getattr(model, f) == text for f in name_fields])
        )
    row = (await db.execute(stmt)).scalars().first()
    if row is None:
        parent_display = parent_family.replace("_", " ")
        raise ReferenceNotFoundError(
            f"{parent_display} not found in this workspace: '{text}'. "
            f"Use the exact id or name (list {parent_display}s first)."
        )
    return row.id


async def _resolve_parent_reference(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    data: dict[str, Any],
    tenant_id: Any,
    *,
    required: bool = False,
) -> uuid.UUID | None:
    """Resolve a child family's parent reference BEFORE any write.

    The reference may arrive as a top-level argument (read filters) or inside
    ``data`` (write payloads).  Tenant-scoped families are self-addressed and
    declare no reference fields, so this returns ``None`` for them.
    """
    spec = _FAMILY_SPECS.get(_singular(resource))
    if spec is None or spec.parent is None:
        return None
    fields: tuple[str, ...] = spec.parent.reference_fields
    if not fields:
        return None
    raw: Any = None
    used_field = fields[0]
    for field in fields:
        value = args.get(field)
        if value in (None, "") and isinstance(data, dict):
            value = data.get(field)
        if value not in (None, ""):
            raw = value
            used_field = field
            break
    if raw is None:
        if required:
            raise structured_error(
                used_field,
                "is required",
                f"Provide the parent {spec.parent.display} id or exact name "
                f"(one of: {', '.join(fields)}).",
            )
        return None
    return await _resolve_parent_row_id(
        db, spec.parent.family, raw, used_field, tenant_id
    )


async def _parent_filter_criteria(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
) -> list[Any]:
    """SQL criteria applying a supplied parent reference to a read."""
    parent_id = await _resolve_parent_reference(
        db, resource, args, args.get("data") or {}, tenant_id
    )
    if parent_id is None:
        return []
    if resource == "mcp_sessions":
        from app.db.models.mcp_hub import McpSession

        return [McpSession.server_id == parent_id]
    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpSession

        return [McpSession.server_id == parent_id]
    if resource == "decision_model_availabilities":
        from app.db.models.decision_model_availability import DecisionModelAvailability

        return [DecisionModelAvailability.decision_model_provider_id == parent_id]
    if resource == "permission_policies":
        from app.db.models.policy_statement import PolicyStatement

        return [PolicyStatement.role_id == parent_id]
    return []


# ── Read filters ───────────────────────────────────────────────────────────


def _parse_iso_datetime(raw: Any, field: str) -> datetime:
    """Parse an ISO-8601 bound, raising a structured error on bad input."""
    try:
        parsed = datetime.fromisoformat(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise structured_error(
            field,
            f"invalid datetime '{raw}'",
            "Use an ISO-8601 timestamp (e.g. 2026-01-31T09:00:00Z).",
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


async def _apply_family_list_filters(
    db: AsyncSession,
    resource: str,
    model: Any,
    stmt: Any,
    args: dict[str, Any],
    tenant_id: Any,
) -> Any:
    """Apply the family's declared list filters (all tenant-scoped)."""
    validator = PayloadValidator(db, tenant_id)
    if resource == "notification_logs":
        from app.db.models.notifications import DeliveryStatus

        if args.get("status"):
            status = validator.coerce_enum(
                DeliveryStatus, args["status"], "status"
            )
            stmt = stmt.where(model.status == status)
        if args.get("channel_id"):
            channel_id = await _resolve_channel_row(
                db, args["channel_id"], "channel_id", tenant_id
            )
            stmt = stmt.where(model.channel_id == channel_id)
        if args.get("group_id"):
            from app.db.models.notifications import RecipientGroup

            group_id = await _resolve_reference_id(
                db,
                RecipientGroup,
                args["group_id"],
                "group_id",
                "recipient group",
                tenant_id,
                name_fields=("slug", "name"),
            )
            stmt = stmt.where(model.group_id == group_id)
        if args.get("date_from"):
            stmt = stmt.where(
                model.created_at >= _parse_iso_datetime(args["date_from"], "date_from")
            )
        if args.get("date_to"):
            stmt = stmt.where(
                model.created_at <= _parse_iso_datetime(args["date_to"], "date_to")
            )
        return stmt
    if resource == "mcp_tools":
        if args.get("server_id"):
            server_id = await _resolve_parent_row_id(
                db, "mcp_server", args["server_id"], "server_id", tenant_id
            )
            stmt = stmt.where(model.server_id == server_id)
        return stmt
    if resource == "decision_model_availabilities":
        if args.get("model_name"):
            stmt = stmt.where(model.model_name == str(args["model_name"]).strip())
        if args.get("is_disabled") is not None:
            disabled = validator.coerce_bool(args["is_disabled"], "is_disabled")
            stmt = stmt.where(model.is_disabled.is_(bool(disabled)))
        return stmt
    if resource == "tenant_invitations":
        from app.db.models.tenant_invitation import TenantInvitationStatus

        if args.get("email"):
            stmt = stmt.where(model.email == str(args["email"]).strip().lower())
        if args.get("status"):
            status = validator.coerce_enum(
                TenantInvitationStatus, args["status"], "status"
            )
            stmt = stmt.where(model.status == status)
        return stmt
    if resource == "tenant_members":
        from app.db.models.tenant import TenantRole

        if args.get("tenant_role"):
            role = validator.coerce_enum(
                TenantRole, args["tenant_role"], "tenant_role"
            )
            stmt = stmt.where(model.tenant_role == role)
        if args.get("status"):
            from app.db.models.tenant_membership import TenantUserMembershipStatus

            status = validator.coerce_enum(
                TenantUserMembershipStatus, args["status"], "status"
            )
            stmt = stmt.where(model.status == status)
        return stmt
    return stmt


async def _resolve_channel_row(
    db: AsyncSession, raw: Any, field: str, tenant_id: Any
) -> uuid.UUID:
    """Resolve a notification channel reference (id or exact name)."""
    from app.db.models.notifications import NotificationChannel

    return await _resolve_reference_id(
        db, NotificationChannel, raw, field, "notification channel", tenant_id
    )


async def _resolve_reference_id(
    db: AsyncSession,
    model: Any,
    raw: Any,
    field: str,
    label: str,
    tenant_id: Any,
    *,
    name_fields: tuple[str, ...] = ("name",),
) -> uuid.UUID:
    """Resolve an id-or-name reference inside the tenant (resolve-before-write)."""
    text = str(raw).strip()
    parsed = _parse_uuid(text)
    stmt = select(model).where(model.tenant_id == tenant_id)
    if parsed is not None:
        stmt = stmt.where(model.id == parsed)
    else:
        stmt = stmt.where(or_(*[getattr(model, f) == text for f in name_fields]))
    row = (await db.execute(stmt)).scalars().first()
    if row is None:
        raise ReferenceNotFoundError(
            f"{label} not found in this workspace: '{text}'. Use the exact id or name."
        )
    return row.id


# ── Post-processing (read-model enrichment) ────────────────────────────────


async def _post_process_records(
    db: AsyncSession, resource: str, records: list[dict[str, Any]], tenant_id: Any
) -> None:
    """Batch-enrich records with the counts/relations the screens show.

    Runs one extra query per family (never per row) and never touches secret
    material.  No-op for families that need no enrichment.
    """
    if not records:
        return
    if resource == "user_roles":
        from app.db.models.group_role import GroupRole
        from app.db.models.user_role import UserRole

        ids = [uid for uid in (_parse_uuid(r.get("id")) for r in records) if uid]
        if not ids:
            return
        user_counts = dict(
            (
                await db.execute(
                    select(UserRole.role_id, func.count()).where(
                        UserRole.role_id.in_(ids)
                    ).group_by(UserRole.role_id)
                )
            ).all()
        )
        group_counts = dict(
            (
                await db.execute(
                    select(GroupRole.role_id, func.count()).where(
                        GroupRole.role_id.in_(ids)
                    ).group_by(GroupRole.role_id)
                )
            ).all()
        )
        for record in records:
            role_id = _parse_uuid(record.get("id"))
            record["user_assignment_count"] = int(user_counts.get(role_id, 0))
            record["group_assignment_count"] = int(group_counts.get(role_id, 0))
        return
    if resource == "decision_model_providers":
        from app.db.models.decision_model_availability import DecisionModelAvailability

        ids = [uid for uid in (_parse_uuid(r.get("id")) for r in records) if uid]
        if not ids:
            return
        counts = dict(
            (
                await db.execute(
                    select(
                        DecisionModelAvailability.decision_model_provider_id,
                        func.count(),
                    )
                    .where(
                        DecisionModelAvailability.decision_model_provider_id.in_(ids)
                    )
                    .group_by(DecisionModelAvailability.decision_model_provider_id)
                )
            ).all()
        )
        for record in records:
            provider_id = _parse_uuid(record.get("id"))
            record["model_count"] = int(counts.get(provider_id, 0))
        return
    if resource == "decision_model_availabilities":
        from app.db.models.system_one_provider_config import SystemOneProviderConfig

        provider_ids = {
            pid
            for pid in (_parse_uuid(r.get("decision_model_provider_id")) for r in records)
            if pid
        }
        if not provider_ids:
            return
        providers = {
            p.id: p
            for p in (
                await db.execute(
                    select(SystemOneProviderConfig).where(
                        SystemOneProviderConfig.tenant_id == tenant_id,
                        SystemOneProviderConfig.id.in_(provider_ids),
                    )
                )
            )
            .scalars()
            .all()
        }
        for record in records:
            provider = providers.get(_parse_uuid(record.get("decision_model_provider_id")))
            record["provider_display_name"] = getattr(provider, "display_name", None)
            vendor_disabled = provider is not None and not bool(provider.enabled)
            record["effective_is_disabled"] = bool(record.get("is_disabled")) or vendor_disabled
            if vendor_disabled:
                record["effective_disabled_reason"] = "vendor_cascaded"
            else:
                record["effective_disabled_reason"] = record.get("disabled_reason")



# ── Serializers (ids, names, status and configured indicators ONLY) ────────


def _policy_statement_payload(statement: Any) -> dict[str, Any]:
    """One policy statement (effect/module/actions/resources) — never a secret."""
    return {
        "id": str(statement.id),
        "effect": _enum_value(statement.effect),
        "module": statement.module,
        "actions": [a.action for a in _loaded_list(statement, "actions")],
        "resources": [
            {"resource_type": r.resource_type, "resource_id": r.resource_id}
            for r in _loaded_list(statement, "resources")
        ],
        "tag_conditions": [
            {"tag_key": c.tag_key, "tag_value": c.tag_value}
            for c in _loaded_list(statement, "tag_conditions")
        ],
        "created_at": _iso(statement.created_at),
    }


def _serialize_notification_channel(channel: Any) -> dict[str, Any]:
    """Channel reflection: property KEYS + configured indicators, never values."""
    from app.core.api_masking import configured_indicator

    indicators = [
        {
            "key": prop.key,
            "is_secret": bool(prop.is_secret),
            "configured": configured_indicator(prop.encrypted_value),
        }
        for prop in sorted(_loaded_list(channel, "properties"), key=lambda p: p.key)
    ]
    return _row_dict(
        id=channel.id,
        name=channel.name,
        channel_type=_enum_value(channel.channel_type),
        description=channel.description,
        is_active=channel.is_active,
        property_indicators=indicators,
        has_secret_properties=any(
            i["is_secret"] and i["configured"] for i in indicators
        ),
        created_at=_iso(channel.created_at),
        updated_at=_iso(channel.updated_at),
    )


def _serialize_notification_recipient_group(group: Any) -> dict[str, Any]:
    channels = []
    for mapping in _loaded_list(group, "channel_mappings"):
        channel = getattr(mapping, "channel", None)
        channels.append(
            {
                "channel_id": str(mapping.channel_id),
                "name": getattr(channel, "name", None),
                "channel_type": _enum_value(getattr(channel, "channel_type", None)),
                "has_recipient_properties": bool(mapping.recipient_properties),
            }
        )
    return _row_dict(
        id=group.id,
        name=group.name,
        slug=group.slug,
        description=group.description,
        is_active=group.is_active,
        channels=channels,
        channel_count=len(channels),
        created_at=_iso(group.created_at),
    )


def _serialize_notification_log(log: Any) -> dict[str, Any]:
    channel = _loaded_attr(log, "channel")
    group = _loaded_attr(log, "group")
    return _row_dict(
        id=log.id,
        status=_enum_value(log.status),
        source_type=_enum_value(log.source_type),
        subject=log.subject,
        recipient=log.recipient,
        channel_id=str(log.channel_id),
        channel_name=getattr(channel, "name", None),
        group_id=str(log.group_id) if log.group_id else None,
        group_name=getattr(group, "name", None),
        error=log.error,
        created_at=_iso(log.created_at),
        delivered_at=_iso(log.delivered_at),
    )


def _serialize_mcp_session(session: Any) -> dict[str, Any]:
    server = _loaded_attr(session, "server")
    return _row_dict(
        id=session.id,
        server_id=str(session.server_id),
        server_slug=getattr(server, "slug", None),
        server_name=getattr(server, "name", None),
        name=session.name,
        description=session.description,
        auth_type=_enum_value(session.auth_type),
        credential_requirement=_enum_value(session.credential_requirement),
        identity_subject=session.identity_subject,
        identity_binding=session.identity_binding,
        credential_config=session.credential_config,
        is_active=session.is_active,
        is_default=session.is_default,
        has_credentials=bool(getattr(session, "encrypted_credentials", None)),
        requires_reauth=bool(session.requires_reauth),
        last_refresh_error=session.last_refresh_error,
        oauth_expires_at=_iso(session.oauth_expires_at),
        created_at=_iso(session.created_at),
        updated_at=_iso(session.updated_at),
    )


def _serialize_mcp_tool(tool: Any) -> dict[str, Any]:
    server = _loaded_attr(tool, "server")
    return _row_dict(
        id=tool.id,
        server_id=str(tool.server_id),
        server_slug=getattr(server, "slug", None),
        server_name=getattr(server, "name", None),
        name=tool.name,
        original_name=tool.original_name,
        description=tool.description,
        is_active=tool.is_active,
        requires_per_identity_credentials=tool.requires_per_identity_credentials,
        created_at=_iso(tool.created_at),
    )


def _serialize_agent_client(client: Any) -> dict[str, Any]:
    agent_type = _loaded_attr(client, "agent_type")
    return _row_dict(
        id=client.id,
        name=client.name,
        slug=client.slug,
        agent_type_id=str(client.agent_type_id),
        agent_type_name=getattr(agent_type, "name", None),
        key_type=_enum_value(client.key_type),
        # The non-secret display prefix only — never the hash or the key.
        key_prefix=client.key_prefix,
        status=_enum_value(client.status),
        allowed_origins=client.allowed_origins,
        rate_limit=client.rate_limit,
        rate_limit_window=_enum_value(client.rate_limit_window),
        white_label_theme=client.white_label_theme,
        created_at=_iso(client.created_at),
        last_used_at=_iso(client.last_used_at),
        expires_at=_iso(client.expires_at),
    )


def _serialize_agent_api_key(api_key: Any) -> dict[str, Any]:
    from app.services.api_key_service import is_key_expired

    identity = _loaded_attr(api_key, "identity")
    role = _loaded_attr(api_key, "role")
    return _row_dict(
        id=api_key.id,
        name=api_key.name,
        key_prefix=api_key.key_prefix,
        status=_enum_value(api_key.status),
        agent_identity_id=str(api_key.agent_identity_id),
        agent_identity_name=getattr(identity, "name", None),
        agent_role_id=str(api_key.agent_role_id),
        agent_role_name=getattr(role, "name", None),
        expired=bool(is_key_expired(api_key)),
        created_at=_iso(api_key.created_at),
        last_used_at=_iso(api_key.last_used_at),
        expires_at=_iso(api_key.expires_at),
    )


def _serialize_user_role(role: Any) -> dict[str, Any]:
    statements = [
        _policy_statement_payload(statement)
        for statement in sorted(
            _loaded_list(role, "policy_statements"), key=lambda s: s.module
        )
    ]
    return _row_dict(
        id=role.id,
        name=role.name,
        description=role.description,
        role_type=_enum_value(role.role_type),
        is_system=role.is_system,
        is_active=role.is_active,
        policy_count=len(statements),
        policy_statements=statements,
        user_assignment_count=0,
        group_assignment_count=0,
        created_at=_iso(role.created_at),
    )


def _serialize_permission_policy(statement: Any) -> dict[str, Any]:
    payload = _policy_statement_payload(statement)
    role = _loaded_attr(statement, "role")
    payload["role_id"] = str(statement.role_id)
    payload["role_name"] = getattr(role, "name", None)
    return payload


def _serialize_decision_model_provider(provider: Any) -> dict[str, Any]:
    return _row_dict(
        id=provider.id,
        display_name=provider.display_name,
        provider_type=_enum_value(provider.provider_type),
        base_url=provider.base_url,
        default_model=provider.default_model,
        enabled=bool(provider.enabled),
        enabled_models=provider.enabled_models,
        model_count=0,
        # Configured indicator only — the encrypted key is never echoed.
        has_api_key=bool(provider.encrypted_api_key),
        created_at=_iso(provider.created_at),
        updated_at=_iso(provider.updated_at),
    )


def _serialize_decision_model_availability(availability: Any) -> dict[str, Any]:
    return _row_dict(
        id=availability.id,
        decision_model_provider_id=str(availability.decision_model_provider_id),
        provider_display_name=None,
        model_name=availability.model_name,
        is_disabled=availability.is_disabled,
        disabled_reason=_enum_value(availability.disabled_reason),
        effective_is_disabled=availability.is_disabled,
        effective_disabled_reason=_enum_value(availability.disabled_reason),
        updated_at=_iso(availability.updated_at),
    )


def _serialize_tenant_setting(setting: Any) -> dict[str, Any]:
    return _row_dict(
        id=setting.id,
        key=setting.key,
        value=setting.value,
        created_at=_iso(setting.created_at),
        updated_at=_iso(setting.updated_at),
    )


def _serialize_tenant_member(member: Any) -> dict[str, Any]:
    user = _loaded_attr(member, "user")
    return _row_dict(
        id=member.id,
        membership_id=str(member.id),
        user_id=str(member.user_id),
        display_name=getattr(user, "display_name", None),
        email=getattr(user, "email", None),
        tenant_role=_enum_value(member.tenant_role),
        status=_enum_value(member.status),
        is_default=bool(member.is_default),
        is_root=bool(member.is_root),
        created_at=_iso(member.created_at),
        updated_at=_iso(member.updated_at),
    )


def _serialize_tenant_invitation(invitation: Any) -> dict[str, Any]:
    """Invitation reflection — the acceptance token / hash is NEVER emitted."""
    return _row_dict(
        id=invitation.id,
        invitation_id=str(invitation.id),
        email=invitation.email,
        tenant_role=_enum_value(invitation.tenant_role),
        status=_enum_value(invitation.status),
        is_single_use=bool(invitation.is_single_use),
        invited_by_id=(
            str(invitation.invited_by_id) if invitation.invited_by_id else None
        ),
        expires_at=_iso(invitation.expires_at),
        created_at=_iso(invitation.created_at),
    )


def _serialize_tenant_identity_provider(config: Any) -> dict[str, Any]:
    """Provider config reflection — the client secret is NEVER emitted."""
    return _row_dict(
        id=config.id,
        provider_scope=config.provider_scope,
        provider_type=config.provider_type,
        display_name=config.display_name,
        issuer_url=config.issuer_url,
        client_id=config.client_id,
        public_client_id=config.ui_client_id,
        scopes=config.scopes,
        default_tenant_role=_enum_value(config.default_tenant_role),
        is_enabled=bool(config.is_enabled),
        has_client_secret=bool(config.encrypted_client_secret),
        created_at=_iso(config.created_at),
        updated_at=_iso(config.updated_at),
    )


def _serialize_execution_history(job: Any) -> dict[str, Any]:
    agent_type = _loaded_attr(job, "agent_type")
    duration = None
    if job.started_at and job.completed_at:
        duration = (job.completed_at - job.started_at).total_seconds()
    return _row_dict(
        id=job.id,
        session_id=str(job.id),
        agent_type_id=str(job.agent_type_id),
        agent_type_name=getattr(agent_type, "name", None),
        status=_enum_value(job.status),
        created_at=_iso(job.created_at),
        started_at=_iso(job.started_at),
        completed_at=_iso(job.completed_at),
        duration_seconds=duration,
        error_message=job.error_message,
        stop_category=_enum_value(job.stop_category),
        stop_reason=_enum_value(job.stop_reason),
        is_optimization=bool(getattr(job, "is_optimization", False)),
    )


def _api_error_http(exc: Exception) -> HTTPException:
    """Map an API-integration service exception to a structured HTTPException."""
    status_code = int(getattr(exc, "status_code", 422) or 422)
    if hasattr(exc, "to_detail"):
        detail = exc.to_detail()  # type: ignore[attr-defined]
    else:
        detail = {
            "error": getattr(exc, "code", "api_integration_error"),
            "message": str(exc),
            "problems": [],
        }
    return HTTPException(status_code=status_code, detail=detail)


def _serialize_api_integration(server: Any) -> dict[str, Any]:
    """Full indicator-only API integration read (versions/catalogue/sessions)."""
    from app.services.api_integration.service import serialize_integration_detail

    return serialize_integration_detail(server)


def _serialize_api_version(
    version: Any,
    *,
    include_operations: bool = False,
    profile: Any = None,
    versions: list[Any] | None = None,
    server: Any = None,
    editable: bool | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    """Version summary (or detail with catalogue) — traceability + counts."""
    from app.services.api_integration.service import (
        serialize_version_detail,
        serialize_version_summary,
    )

    if include_operations and profile is not None and server is not None:
        return serialize_version_detail(
            version,
            profile=profile,
            versions=versions or [version],
            server=server,
            editable=bool(editable) if editable is not None else False,
            is_active=bool(is_active) if is_active is not None else False,
        )
    return serialize_version_summary(
        version,
        profile=profile,
        versions=versions,
        editable=editable,
        is_active=is_active,
    )


def _serialize_api_session(session: Any) -> dict[str, Any]:
    """API session read — configured indicators only, never credentials."""
    from app.services.api_integration.sessions import serialize_session

    return serialize_session(session)


async def _test_api_operation_for_assistant(
    db: AsyncSession, server: Any, raw_request: Any
) -> dict[str, Any]:
    """Run one operation test for the assistant's get_api_integration read tool."""
    from app.services.validation.mcp_input_validator import validate_mcp_tool_input

    if not isinstance(raw_request, dict):
        raise _validation_error(
            structured_error(
                "test_operation",
                "must be an object",
                "Provide test_operation as {operation_key, version?, session_id?, tool_input?}.",
            )
        )
    operation_key = str(raw_request.get("operation_key") or "").strip()
    if not operation_key:
        raise _validation_error(
            structured_error(
                "test_operation.operation_key",
                "is required",
                "Provide the operation_key from the integration's version catalogue.",
            )
        )
    tool_input = raw_request.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        raise _validation_error(
            structured_error(
                "test_operation.tool_input",
                "must be an object",
                "Provide tool_input as a JSON object matching the operation input schema.",
            )
        )
    raw_version = raw_request.get("version")
    if raw_version in (None, ""):
        profile, versions = await _load_api_versions(db, server)
        if not versions:
            raise _validation_error(
                structured_error(
                    "test_operation.version",
                    "no version exists yet",
                    "Import an OpenAPI specification first.",
                )
            )
        active = next(
            (v for v in versions if v.id == profile.active_version_id), None
        )
        version = active or max(versions, key=lambda v: v.version_number)
    else:
        version, _profile, _versions = await _resolve_api_version(
            db, server, raw_version
        )
    operation = next(
        (
            op
            for op in (getattr(version, "operations", None) or [])
            if op.operation_key == operation_key
        ),
        None,
    )
    if operation is None:
        raise _validation_error(
            structured_error(
                "test_operation.operation_key",
                f"operation '{operation_key}' was not found in version {version.version_number}",
                "Use an operation_key from get_api_integration's catalogue for that version.",
            )
        )
    base = {
        "version_id": str(version.id),
        "version_number": version.version_number,
        "operation_key": operation_key,
    }
    problems = validate_mcp_tool_input(
        operation.tool_name, tool_input, operation.input_schema
    )
    if problems:
        return {
            **base,
            "success": False,
            "result": None,
            "error": "Input validation failed: " + "; ".join(problems),
        }
    from app.services.api_integration.rest_executor import (
        RestExecutor,
        RestExecutorError,
    )

    session_id = raw_request.get("session_id")
    try:
        result = await RestExecutor().execute_operation(
            operation=operation,
            version=version,
            server=server,
            tool_input=tool_input,
            db=db,
            session_id=str(session_id) if session_id else None,
        )
        return {**base, "success": True, "result": result, "error": None}
    except RestExecutorError as exc:
        return {**base, "success": False, "result": None, "error": exc.message}


async def _handle_api_integrations(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    single: bool = False,
) -> dict[str, Any]:
    """Read handler for the ``api_integration`` management family."""
    from app.db.models.api_integration import (
        ApiIntegrationProfile,
        ApiIntegrationVersion,
    )
    from app.db.models.mcp_hub import McpServer, McpServerKind
    from app.services.api_integration.service import (
        serialize_integration_detail,
        serialize_integration_summary,
        serialize_version_summary,
    )
    from app.services.api_integration.projector import is_version_editable
    from app.services.api_integration.sessions import serialize_session

    def _base_stmt():
        stmt = (
            select(McpServer)
            .options(*_eager_load_options("api_integrations"))
            .where(McpServer.kind == McpServerKind.api)
            .execution_options(populate_existing=True)
        )
        if tenant_id is not None:
            stmt = stmt.where(McpServer.tenant_id == tenant_id)
        return stmt

    if single:
        raw_id = args.get("id")
        raw_name = args.get("name")
        obj_id = _parse_uuid(raw_id) if raw_id is not None else None
        if obj_id is None and not raw_name:
            raise _validation_error(
                structured_error(
                    "id",
                    "or name is required",
                    "Provide the API integration id, exact name, or slug.",
                )
            )
        stmt = _base_stmt()
        if obj_id is not None:
            stmt = stmt.where(McpServer.id == obj_id)
        else:
            text = str(raw_name).strip()
            parsed_name = _parse_uuid(text)
            if parsed_name is not None:
                stmt = stmt.where(McpServer.id == parsed_name)
            else:
                stmt = stmt.where(
                    or_(McpServer.name == text, McpServer.slug == text)
                )
        server = (await db.execute(stmt)).scalars().first()
        if server is None:
            raise HTTPException(status_code=404, detail="api integration not found")
        detail = serialize_integration_detail(server)
        test_request = args.get("test_operation")
        if test_request is not None:
            test_result = await _test_api_operation_for_assistant(
                db, server, test_request
            )
            return {"record": detail, "test_result": test_result}
        return {"record": detail}

    limit = int(args.get("limit", 50) or 50)
    offset = int(args.get("offset", 0) or 0)
    limit = max(1, min(limit, 100))
    servers = (
        await db.execute(_base_stmt().order_by(McpServer.name, McpServer.id))
    ).scalars().all()
    records: list[dict[str, Any]] = []
    for server in servers:
        summary = serialize_integration_summary(server)
        profile = _loaded_attr(server, "profile")
        versions = (
            sorted(
                _loaded_list(profile, "versions"),
                key=lambda v: v.version_number,
                reverse=True,
            )
            if profile is not None
            else []
        )
        summary["versions"] = [
            serialize_version_summary(
                version,
                profile=profile,
                versions=versions,
                editable=is_version_editable(profile, version, versions),
                is_active=(
                    profile is not None and profile.active_version_id == version.id
                ),
            )
            for version in versions
        ]
        summary["sessions"] = [
            serialize_session(session)
            for session in sorted(
                _loaded_list(server, "sessions"), key=lambda s: s.name
            )
        ]
        records.append(summary)
    return {"records": records[offset : offset + limit], "count": len(records)}


async def _handle_api_sessions(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    single: bool = False,
) -> dict[str, Any]:
    """Read handler for the parent-scoped ``api_session`` management family."""
    from app.db.models.mcp_hub import McpServer, McpServerKind, McpSession
    from app.services.api_integration.sessions import serialize_session

    parent_ref = None
    for field in ("integration_id", "integration"):
        value = args.get(field)
        if value in (None, "") and isinstance(args.get("data"), dict):
            value = args["data"].get(field)
        if value not in (None, ""):
            parent_ref = await _resolve_parent_row_id(
                db, "api_integration", value, field, tenant_id
            )
            break

    def _base_stmt():
        stmt = (
            select(McpSession)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .options(selectinload(McpSession.server))
            .where(McpServer.kind == McpServerKind.api)
        )
        if tenant_id is not None:
            stmt = stmt.where(McpServer.tenant_id == tenant_id)
        if parent_ref is not None:
            stmt = stmt.where(McpSession.server_id == parent_ref)
        return stmt

    if single:
        raw_id = args.get("id")
        raw_name = args.get("name")
        obj_id = _parse_uuid(raw_id) if raw_id is not None else None
        if obj_id is None and not raw_name:
            raise _validation_error(
                structured_error(
                    "id",
                    "or name is required",
                    "Provide the API session id, or the parent integration plus the session name.",
                )
            )
        stmt = _base_stmt()
        if obj_id is not None:
            stmt = stmt.where(McpSession.id == obj_id)
        else:
            if parent_ref is None:
                raise _validation_error(
                    structured_error(
                        "integration_id",
                        "is required to resolve a session by name",
                        "Provide integration_id (or integration) — session names are unique per integration.",
                    )
                )
            stmt = stmt.where(McpSession.name == str(raw_name).strip())
        session = (await db.execute(stmt)).scalars().first()
        if session is None:
            raise HTTPException(status_code=404, detail="api session not found")
        return {"record": serialize_session(session)}

    limit = int(args.get("limit", 50) or 50)
    offset = int(args.get("offset", 0) or 0)
    limit = max(1, min(limit, 100))
    sessions = (
        await db.execute(
            _base_stmt().order_by(McpSession.name, McpSession.id)
        )
    ).scalars().all()
    records = [serialize_session(session) for session in sessions]
    return {"records": records[offset : offset + limit], "count": len(records)}


_SERIALIZERS.update(
    {
        "api_integrations": _serialize_api_integration,
        "api_sessions": _serialize_api_session,
        "notification_channels": _serialize_notification_channel,
        "notification_recipient_groups": _serialize_notification_recipient_group,
        "notification_logs": _serialize_notification_log,
        "mcp_sessions": _serialize_mcp_session,
        "mcp_tools": _serialize_mcp_tool,
        "agent_clients": _serialize_agent_client,
        "agent_api_keys": _serialize_agent_api_key,
        "user_roles": _serialize_user_role,
        "permission_policies": _serialize_permission_policy,
        "decision_model_providers": _serialize_decision_model_provider,
        "decision_model_availabilities": _serialize_decision_model_availability,
        "tenant_settings": _serialize_tenant_setting,
        "tenant_members": _serialize_tenant_member,
        "tenant_invitations": _serialize_tenant_invitation,
        "tenant_identity_providers": _serialize_tenant_identity_provider,
        "execution_history": _serialize_execution_history,
    }
)


# ── Allowed create/update fields (derived from the typed declarations) ─────


def _declared_data_fields(singular: str, verb: str) -> set[str]:
    """The writable ``data`` field set for one family/verb.

    Derived from the registry's typed field declaration (the same table that
    builds the tool schema), so an unknown-field rejection can never drift from
    what the assistant was told it may send.  Parent reference fields are
    accepted in ``data`` for nested families.
    """
    from app.services.agents.system_tool_registry import _MANAGEMENT_DATA_FIELDS

    decl = _MANAGEMENT_DATA_FIELDS.get(singular) or {}
    fields = set(decl.get("fields") or {})
    excluded = set(
        decl.get("update_only" if verb == "create" else "create_only") or ()
    )
    spec = _FAMILY_SPECS.get(singular)
    parent_fields = set(spec.parent.reference_fields) if spec and spec.parent else set()
    return (fields - excluded) | parent_fields


for _family_singular in sorted(_NEW_FAMILY_SINGULARS):
    _family_plural = _FAMILY_SPECS[_family_singular].plural
    _ALLOWED_CREATE_FIELDS.setdefault(
        _family_plural, _declared_data_fields(_family_singular, "create")
    )
    _ALLOWED_UPDATE_FIELDS.setdefault(
        _family_plural, _declared_data_fields(_family_singular, "update")
    )


# ── Shared write helpers ───────────────────────────────────────────────────


def _coerce_datetime(raw: Any, field: str) -> datetime | None:
    """Parse an optional ISO-8601 datetime field (structured 400 on bad input)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_iso_datetime(raw, field)


def _coerce_str_list(raw: Any, field: str) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise structured_error(
            field, "must be a list of strings", "Provide a JSON array of strings."
        )
    values = [str(item).strip() for item in raw if str(item).strip()]
    return values


def _coerce_json_object(raw: Any, field: str) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise structured_error(
            field, "must be a JSON object", "Provide a JSON object or omit it."
        )
    return raw


def _require_enabled_model_id(
    raw: Any, field: str, allowed_ids: set[str]
) -> str | None:
    """Validate a model selection against this tenant's enabled catalogue."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    model_id = str(raw).strip()
    if model_id not in allowed_ids:
        raise structured_error(
            field,
            f"'{model_id}' is not an enabled model of this workspace",
            "Use a model_id from the 'model_options' list (get_system_configuration).",
        )
    return model_id


async def _available_model_options(
    db: AsyncSession, tenant_id: Any
) -> list[dict[str, Any]]:
    """This tenant's selectable models (enabled, non-disabled configs only)."""
    from app.db.models.agents import ModelConfig

    rows = (
        await db.execute(
            select(ModelConfig)
            .where(
                ModelConfig.tenant_id == tenant_id,
                ModelConfig.is_disabled.is_(False),
            )
            .order_by(ModelConfig.display_name)
        )
    ).scalars().all()
    return [
        {
            "model_id": model_id,
            "config_id": str(config.id),
            "config_display_name": config.display_name,
            "provider_type": _enum_value(config.provider_type),
        }
        for config in rows
        for model_id in (config.enabled_models or [])
    ]


async def _reload_identity_provider_registry(db: AsyncSession, scope: str) -> None:
    """Hot-reload the OIDC provider registry for one provider slot.

    Reuses the System Config implementation; the reload is best-effort (it logs
    and never raises), while an INVALID discovery document already failed the
    write before anything was persisted.
    """
    if not scope:
        return
    from app.api.v1.system_config import _reload_registry

    await _reload_registry(db, scope)


# ── Aggregate read handlers ────────────────────────────────────────────────


async def _system_configuration_payload(
    db: AsyncSession, tenant_id: Any, user_sub: str
) -> dict[str, Any]:
    """Aggregate read of the tenant-scoped System Configuration children.

    The three model children mirror the REST gates (bare ``agent`` read); the
    conversation-turn TTL child is READ-ONLY here (it is tenant policy written
    through the ``tenant_setting`` family).
    """
    from app.core.resource_types import RT_AGENT, RT_TENANT_SETTINGS
    from app.db.models.agents import AgentType
    from app.services.agents.assistant_seeder import ASSISTANT_AGENT_TYPE_NAME
    from app.services.agents.optimizer_model_settings import OPTIMIZER_MODEL_KEY
    from app.services.agents.workflow_generation_settings import (
        WORKFLOW_GENERATION_MODEL_KEY,
    )
    from app.services.conversations.turn_resume_settings import (
        RESUME_TTL_SETTING_KEY,
        resolve_resume_ttl_seconds,
    )
    from app.services.tenancy.tenant_settings_service import get_value

    tid = _coerce_tenant_uuid(tenant_id)
    assistant = (
        await db.execute(
            select(AgentType).where(
                AgentType.tenant_id == tenant_id,
                AgentType.name == ASSISTANT_AGENT_TYPE_NAME,
            )
        )
    ).scalars().first()
    authoring = await get_value(db, tid, WORKFLOW_GENERATION_MODEL_KEY) if tid else None
    optimizer = await get_value(db, tid, OPTIMIZER_MODEL_KEY) if tid else None
    ttl = await resolve_resume_ttl_seconds(db, tid)
    options = await _available_model_options(db, tenant_id)

    agent_read = await _is_permitted(db, user_sub, RT_AGENT, "read", tenant_id)
    agent_update = await _is_permitted(db, user_sub, RT_AGENT, "update", tenant_id)
    ttl_read = await _is_permitted(db, user_sub, RT_TENANT_SETTINGS, "read", tenant_id)
    ttl_manage = await _is_permitted(
        db, user_sub, RT_TENANT_SETTINGS, "manage", tenant_id
    )

    return {
        "id": "system_configuration",
        "name": "system configuration",
        "assistant_model_id": getattr(assistant, "model_id", None),
        "workspace_authoring_model_id": (
            authoring if isinstance(authoring, str) else None
        ),
        "optimizer_model_id": optimizer if isinstance(optimizer, str) else None,
        "conversation_turn_resume_ttl_seconds": ttl,
        "model_options": options,
        "child_permissions": {
            "assistant_model": {"read": agent_read, "write": agent_update},
            "workspace_authoring_model": {
                "read": agent_read,
                "write": agent_update,
            },
            "optimizer_model": {"read": agent_read, "write": agent_update},
            "conversation_turn_resume_ttl_seconds": {
                "read": ttl_read,
                "write": False,
                "manage": ttl_manage,
                "write_via": "update_tenant_setting",
                "key": RESUME_TTL_SETTING_KEY,
            },
        },
        "read_only_children": ["conversation_turn_resume_ttl_seconds"],
    }


async def _handle_system_configuration(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    single: bool = False,
) -> dict[str, Any]:
    record = await _system_configuration_payload(db, tenant_id, user_sub)
    if single:
        return {"record": record}
    return {"records": [record], "count": 1}


async def _handle_dashboard_metrics(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    single: bool = False,
) -> dict[str, Any]:
    """Read-only dashboard indicators with PER-CARD permission outcomes.

    Entry parity (``system::observability:read``) is enforced by the dispatch
    re-authorization; the service then applies the same per-domain checks the
    dashboard screen uses, so a card the caller may not read is reported as
    ``denied`` instead of failing the whole call.
    """
    from app.services.dashboard_metrics_service import DashboardMetricsService

    now = datetime.now(tz=timezone.utc)
    start = (
        _parse_iso_datetime(args["date_from"], "date_from")
        if args.get("date_from")
        else now - timedelta(hours=24)
    )
    end = (
        _parse_iso_datetime(args["date_to"], "date_to")
        if args.get("date_to")
        else now
    )
    if start > end:
        raise structured_error(
            "date_from", "must be before date_to", "Provide an earlier start time."
        )
    summary = await DashboardMetricsService(
        db=db, claims={"sub": user_sub}
    ).aggregate_metrics(start_time=start, end_time=end)
    payload = summary.model_dump(mode="json")
    denied = sorted(
        card for card, is_denied in payload["permission_flags"].items() if is_denied
    )
    record = {
        "id": "dashboard_metrics",
        "name": "dashboard metrics",
        "window": {"start_time": start.isoformat(), "end_time": end.isoformat()},
        "snapshot_counts": payload["snapshot_counts"],
        "time_sensitive": payload["time_sensitive"],
        # ``True`` means the caller may NOT read that card — the value stays
        # zero and the answer says so instead of failing.
        "denied_cards": denied,
        "permission_flags": payload["permission_flags"],
    }
    if single:
        return {"record": record}
    return {"records": [record], "count": 1}


async def _handle_execution_history(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    single: bool = False,
) -> dict[str, Any]:
    """Read-only execution/session history (``agent::trails:read``)."""
    from app.db.models.agents import AgentJob, AgentJobStatus, AgentType

    def _filters(stmt: Any) -> Any:
        if args.get("status"):
            status = PayloadValidator(None, None).coerce_enum(
                AgentJobStatus, args["status"], "status"
            )
            stmt = stmt.where(AgentJob.status == status)
        if args.get("agent_type_id"):
            agent_type_id = _parse_uuid(args["agent_type_id"])
            if agent_type_id is None:
                raise structured_error(
                    "agent_type_id",
                    "must be a UUID",
                    "Use the agent type id from list_agent_types, or list_execution_history without the filter.",
                )
            stmt = stmt.where(AgentJob.agent_type_id == agent_type_id)
        if args.get("session_id"):
            session_id = _parse_uuid(args["session_id"])
            if session_id is None:
                raise structured_error(
                    "session_id", "must be a UUID", "Use the execution session id."
                )
            stmt = stmt.where(AgentJob.id == session_id)
        if args.get("date_from"):
            stmt = stmt.where(
                AgentJob.created_at >= _parse_iso_datetime(args["date_from"], "date_from")
            )
        if args.get("date_to"):
            stmt = stmt.where(
                AgentJob.created_at <= _parse_iso_datetime(args["date_to"], "date_to")
            )
        return stmt

    if single:
        if not (args.get("id") or args.get("session_id")):
            raise _validation_error(
                structured_error(
                    "id",
                    "or session_id is required",
                    "Provide the execution session id (use the list tool to find it).",
                )
            )
        stmt = select(AgentJob).options(selectinload(AgentJob.agent_type))
        stmt = stmt.where(AgentJob.tenant_id == tenant_id)
        if args.get("id"):
            job_id = _parse_uuid(args["id"])
            if job_id is None:
                raise structured_error(
                    "id", "must be a UUID", "Use the execution session id."
                )
            stmt = stmt.where(AgentJob.id == job_id)
        stmt = _filters(stmt)
        row = (await db.execute(stmt)).scalars().first()
        if row is None:
            raise HTTPException(status_code=404, detail="execution history not found")
        return {"record": _serialize_execution_history(row)}

    limit = max(1, min(int(args.get("limit", 50) or 50), 100))
    offset = max(0, int(args.get("offset", 0) or 0))
    stmt = (
        select(AgentJob)
        .options(selectinload(AgentJob.agent_type))
        .where(AgentJob.tenant_id == tenant_id)
    )
    stmt = _filters(stmt)
    stmt = stmt.order_by(AgentJob.created_at.desc()).offset(offset).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    records = [_serialize_execution_history(row) for row in rows]
    return {"records": records, "count": len(records)}


_SPECIAL_READ_HANDLERS: dict[str, Any] = {
    "system_configurations": _handle_system_configuration,
    "dashboard_metrics": _handle_dashboard_metrics,
    "execution_history": _handle_execution_history,
    "api_integrations": _handle_api_integrations,
    "api_sessions": _handle_api_sessions,
}


# ── Credential-delivery statements (never the value itself) ────────────────

CLIENT_CREDENTIAL_DELIVERY = (
    "The client credential is minted as a one-time value and is NEVER returned "
    "to this conversation. Open the client in Integrations → Agent Clients and "
    "use Rotate credential to reveal a new value."
)

API_KEY_CREDENTIAL_DELIVERY = (
    "The API key value is minted as a one-time value and is NEVER returned to "
    "this conversation. Open API Keys in the UI to reveal it once at creation "
    "— if it is lost, create a new key."
)

INVITATION_TOKEN_DELIVERY = (
    "The invitation's acceptance token is shown ONCE in the Tenant Admin UI and "
    "is never returned here. Re-invite the address if the token is lost."
)

PROVIDER_SECRET_STATEMENT = (
    "Credential material is encrypted at rest and never echoed; omitting it on "
    "update preserves the stored value."
)


def _validate_channel_name(name: str) -> str:
    """Validate a notification-channel name against the REST pattern."""
    import re as _re

    if not _re.match(r"^[a-z0-9\-]+$", name or ""):
        raise structured_error(
            "name",
            f"'{name}' is not a valid channel name",
            "Use lowercase letters, digits and hyphens only (e.g. ops-alerts).",
        )
    return name


def _validate_channel_properties(raw: Any, *, creating: bool) -> list[tuple[str, Any]]:
    """Validate NON-SECRET channel properties ({key, value} pairs).

    Secret channel properties are UI-only: they are identified by an
    ``is_secret`` flag in the REST model and therefore rejected here so a
    credential can never be dictated into a transcript.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise structured_error(
            "properties",
            "must be a list of {key, value} objects",
            "Provide a JSON array of non-secret channel properties.",
        )
    pairs: list[tuple[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise structured_error(
                f"properties[{index}]",
                "must be an object",
                "Provide {key, value}.",
            )
        unknown = sorted(set(item) - {"key", "value"})
        if unknown:
            raise structured_error(
                f"properties[{index}].{unknown[0]}",
                "is not accepted here",
                "Secret channel properties (passwords, API tokens, webhook "
                "secrets) are configured in the Integrations UI — this toolset "
                "accepts non-secret {key, value} properties only.",
            )
        key = str(item.get("key") or "").strip()
        if not key:
            raise structured_error(
                f"properties[{index}].key", "is required", "Provide the property key."
            )
        value = item.get("value")
        if value is None or (isinstance(value, str) and not value.strip()):
            if creating:
                # Nothing to store yet — the property is simply not created.
                continue
            # Update: "omitted value" preserves the stored property.
            pairs.append((key, None))
            continue
        pairs.append((key, value))
    return pairs


async def _resolve_channel_additions(
    db: AsyncSession, tenant_id: Any, raw: Any
) -> list[tuple[uuid.UUID, dict | None]]:
    """Resolve group→channel additions id-or-name BEFORE any write."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise structured_error(
            "channel_additions",
            "must be a list of {channel, recipient_properties} objects",
            "Provide a JSON array of channel additions.",
        )
    resolved: list[tuple[uuid.UUID, dict | None]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise structured_error(
                f"channel_additions[{index}]",
                "must be an object",
                "Provide {channel, recipient_properties}.",
            )
        unknown = sorted(set(item) - {"channel", "recipient_properties"})
        if unknown:
            raise structured_error(
                f"channel_additions[{index}].{unknown[0]}",
                "is not an accepted field",
                "channel_additions accepts: channel, recipient_properties.",
            )
        channel_raw = item.get("channel")
        if channel_raw in (None, ""):
            raise structured_error(
                f"channel_additions[{index}].channel",
                "is required",
                "Provide the channel id or exact name.",
            )
        channel_id = await _resolve_channel_row(
            db, channel_raw, f"channel_additions[{index}].channel", tenant_id
        )
        props = _coerce_json_object(
            item.get("recipient_properties"),
            f"channel_additions[{index}].recipient_properties",
        )
        resolved.append((channel_id, props))
    return resolved


async def _add_policy_statements(
    db: AsyncSession,
    role_id: uuid.UUID,
    tenant_id: Any,
    statements: Any,
) -> list[Any]:
    """Validate + create policy statements (additive; never a removal)."""
    if statements is None:
        return []
    if not isinstance(statements, list):
        raise structured_error(
            "policy_statements",
            "must be a list of statements",
            "Provide a JSON array of {module, effect, actions, resources}.",
        )
    created: list[Any] = []
    # Resolve/validate EVERY statement before adding any row (no partial write).
    normalized = [_validate_policy_statement(s, i) for i, s in enumerate(statements)]
    for payload in normalized:
        created.append(await _create_policy_statement(db, role_id, tenant_id, payload))
    return created


def _validate_policy_statement(
    raw: Any, index: int, *, prefix: str = "policy_statements"
) -> dict[str, Any]:
    """Validate one statement (module/effect/actions/resources) against the manifest."""
    from app.core.resource_types import ResourceTypeManifest, is_valid_wildcard
    from app.db.models.policy_statement import PolicyEffect

    field_prefix = f"{prefix}[{index}]"
    if not isinstance(raw, dict):
        raise structured_error(
            field_prefix, "must be an object", "Provide {module, effect, actions, resources}."
        )
    unknown = sorted(set(raw) - {"module", "effect", "actions", "resources", "tag_conditions", "id"})
    if unknown:
        raise structured_error(
            f"{field_prefix}.{unknown[0]}",
            "is not an accepted field",
            "A statement accepts: module, effect, actions, resources.",
        )
    module = str(raw.get("module") or "").strip()
    if not module:
        raise structured_error(
            f"{field_prefix}.module",
            "is required",
            "Provide the resource type the statement applies to (e.g. agent::skills).",
        )
    if module != "*" and module not in ResourceTypeManifest and not is_valid_wildcard(module):
        raise structured_error(
            f"{field_prefix}.module",
            f"'{module}' is not a manifest resource type",
            "Use a declared resource type (e.g. agent::skills) or a wildcard "
            "(agent::*, *::*).",
        )
    effect = PayloadValidator(None, None).coerce_enum(
        PolicyEffect, raw.get("effect") or "allow", f"{field_prefix}.effect"
    )
    actions_raw = raw.get("actions")
    if not isinstance(actions_raw, list) or not actions_raw:
        raise structured_error(
            f"{field_prefix}.actions",
            "must be a non-empty list",
            "Provide at least one manifest action (e.g. [\"read\"]).",
        )
    manifest_actions = {
        action
        for entry in ResourceTypeManifest.values()
        for action in entry["actions"]
    }
    actions: list[str] = []
    for position, item in enumerate(actions_raw):
        action = str(item.get("action") if isinstance(item, dict) else item).strip()
        if not action:
            raise structured_error(
                f"{field_prefix}.actions[{position}]", "must not be empty", "Provide a manifest action."
            )
        if action != "*" and action not in manifest_actions:
            raise structured_error(
                f"{field_prefix}.actions[{position}]",
                f"'{action}' is not a manifest action",
                f"Use one of: {', '.join(sorted(manifest_actions))}.",
            )
        actions.append(action)
    resources_raw = raw.get("resources")
    if not isinstance(resources_raw, list) or not resources_raw:
        raise structured_error(
            f"{field_prefix}.resources",
            "must be a non-empty list",
            "Provide at least one {resource_type} entry (agent::skills, agent::*, *::*).",
        )
    resources: list[dict[str, Any]] = []
    for position, item in enumerate(resources_raw):
        if not isinstance(item, dict):
            raise structured_error(
                f"{field_prefix}.resources[{position}]",
                "must be an object",
                "Provide {resource_type, resource_id}.",
            )
        resource_type = str(item.get("resource_type") or "").strip()
        if resource_type not in ResourceTypeManifest and not is_valid_wildcard(resource_type):
            raise structured_error(
                f"{field_prefix}.resources[{position}].resource_type",
                f"'{resource_type}' is not a manifest resource type",
                "Use a declared resource type (e.g. agent::skills) or a wildcard (agent::*, *::*).",
            )
        resources.append(
            {
                "resource_type": resource_type,
                "resource_id": (
                    str(item.get("resource_id")).strip()
                    if item.get("resource_id")
                    else None
                ),
            }
        )
    return {
        "module": module,
        "effect": effect,
        "actions": actions,
        "resources": resources,
    }


async def _create_policy_statement(
    db: AsyncSession, role_id: uuid.UUID, tenant_id: Any, payload: dict[str, Any]
) -> Any:
    """Create one statement + its action/resource children."""
    from app.db.models.policy_action import PolicyAction
    from app.db.models.policy_resource import PolicyResource
    from app.db.models.policy_statement import PolicyStatement

    statement = PolicyStatement(
        tenant_id=tenant_id,
        role_id=role_id,
        effect=payload["effect"],
        module=payload["module"],
    )
    db.add(statement)
    await db.flush()
    for action in payload["actions"]:
        db.add(PolicyAction(policy_statement_id=statement.id, action=action))
    for resource in payload["resources"]:
        db.add(
            PolicyResource(
                policy_statement_id=statement.id,
                resource_type=resource["resource_type"],
                resource_id=resource["resource_id"],
            )
        )
    await db.flush()
    return statement


def _system_one_http_error(exc: Exception) -> HTTPException:
    """Map a decision-provider service error onto the structured error shape."""
    from app.services.system_one.provider_config_service import (
        SystemOneProviderDuplicateError,
        SystemOneProviderError,
        SystemOneProviderInUseError,
        SystemOneProviderValidationError,
    )

    if isinstance(exc, SystemOneProviderDuplicateError):
        return HTTPException(
            status_code=409,
            detail={"error": "conflict", "message": str(exc)},
        )
    if isinstance(exc, SystemOneProviderInUseError):
        return HTTPException(
            status_code=409,
            detail={"error": "conflict", "message": str(exc)},
        )
    if isinstance(exc, SystemOneProviderValidationError):
        return _validation_error(
            structured_error(
                "decision_model_provider",
                str(exc),
                "Correct the provider fields (base_url, api_key, enabled_models) and retry.",
            )
        )
    if isinstance(exc, SystemOneProviderError):
        return HTTPException(status_code=404, detail=str(exc))
    raise exc


async def _best_effort_user_id(
    db: AsyncSession, user_sub: str | None
) -> uuid.UUID | None:
    """Resolve a PlatformUser id for traceability (None when unavailable)."""
    if not user_sub:
        return None
    try:
        return await _resolve_user_id(db, user_sub)
    except HTTPException:
        return None


def _api_subaction_result(obj: Any, key: str, value: Any) -> None:
    """Stash an API integration sub-action result for the write response."""
    results = getattr(obj, "_api_subaction_results", None)
    if not isinstance(results, dict):
        results = {}
        obj._api_subaction_results = results
    results[key] = value


async def _load_api_versions(
    db: AsyncSession, server: Any
) -> tuple[Any, list[Any]]:
    """Load (profile, versions-with-operations) for an API integration server."""
    from app.db.models.api_integration import (
        ApiIntegrationProfile,
        ApiIntegrationVersion,
    )
    from sqlalchemy.orm import selectinload as _selectinload

    profile = (
        await db.execute(
            select(ApiIntegrationProfile).where(
                ApiIntegrationProfile.tool_server_id == server.id
            )
        )
    ).scalars().first()
    if profile is None:
        raise HTTPException(status_code=404, detail="api integration not found")
    versions = list(
        (
            await db.execute(
                select(ApiIntegrationVersion)
                .options(_selectinload(ApiIntegrationVersion.operations))
                .where(ApiIntegrationVersion.profile_id == profile.id)
                .order_by(ApiIntegrationVersion.version_number.asc())
            )
        )
        .scalars()
        .all()
    )
    return profile, versions


async def _resolve_api_version(
    db: AsyncSession, server: Any, raw: Any
) -> tuple[Any, Any, list[Any]]:
    """Resolve a version reference (UUID or version_number) on an integration."""
    profile, versions = await _load_api_versions(db, server)
    text = str(raw).strip()
    target = None
    parsed_uuid = _parse_uuid(text)
    if parsed_uuid is not None:
        target = next((v for v in versions if v.id == parsed_uuid), None)
    if target is None:
        try:
            number = int(text)
        except (TypeError, ValueError):
            number = None
        if number is not None:
            target = next(
                (v for v in versions if v.version_number == number), None
            )
    if target is None:
        raise _validation_error(
            structured_error(
                "version",
                f"version '{raw}' was not found for this integration",
                "Use a version id or version_number from get_api_integration.",
            )
        )
    return target, profile, versions


async def _update_api_version_curation(
    db: AsyncSession,
    server: Any,
    entries: Any,
) -> dict[str, Any]:
    """Apply ``operation_curation`` entries through the version/exposure service."""
    from app.schemas.api_integration import ApiVersionOperationUpdateItem
    from app.services.api_integration.versions import (
        ApiIntegrationVersionService,
        VersionConflictError,
        VersionValidationError,
    )

    if not isinstance(entries, list):
        raise _validation_error(
            structured_error(
                "operation_curation",
                "must be an array",
                "Provide a list of {version?, operation_key, is_selected?, curated_description?}.",
            )
        )
    profile, versions = await _load_api_versions(db, server)
    if not versions:
        raise _validation_error(
            structured_error(
                "operation_curation",
                "no version exists yet",
                "Import an OpenAPI specification first.",
            )
        )
    # Default target version: active version, else the latest draft, else latest.
    active = next(
        (v for v in versions if v.id == profile.active_version_id), None
    )
    drafts = [v for v in versions if _enum_value(v.status) == "draft"]
    default_version = (
        active
        or (max(drafts, key=lambda v: v.version_number) if drafts else None)
        or max(versions, key=lambda v: v.version_number)
    )

    grouped: dict[Any, list[dict[str, Any]]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise _validation_error(
                structured_error(
                    "operation_curation",
                    "each entry must be an object",
                    "Provide {version?, operation_key, is_selected?, curated_description?}.",
                )
            )
        raw_version = entry.get("version")
        if raw_version in (None, ""):
            version = default_version
        else:
            version, _p, _vs = await _resolve_api_version(db, server, raw_version)
        payload = {
            k: v for k, v in entry.items() if k not in ("version",)
        }
        try:
            parsed = ApiVersionOperationUpdateItem.model_validate(payload)
        except Exception as exc:  # pydantic.ValidationError
            raise _decision_payload_error(exc) from exc
        grouped.setdefault(version.id, []).append(
            parsed.model_dump(exclude_unset=True)
        )

    service = ApiIntegrationVersionService()
    results: list[dict[str, Any]] = []
    try:
        for version_id, updates in grouped.items():
            result = await service.update_version_operations(
                db, server, version_id, updates
            )
            version = result["version"]
            results.append(
                {
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                    "exposed_count": int(result["exposed_count"]),
                    "catalogue_count": int(result["catalogue_count"]),
                    "updated": [
                        {
                            "operation_key": op.operation_key,
                            "is_selected": bool(op.is_selected),
                            "curated_description": op.curated_description,
                        }
                        for op in result["updated_operations"]
                    ],
                }
            )
    except (VersionValidationError, VersionConflictError) as exc:
        raise _api_error_http(exc) from exc
    return results[0] if len(results) == 1 else {"results": results}


async def _handle_api_version_action(
    db: AsyncSession,
    server: Any,
    data: dict[str, Any],
    user_sub: str,
) -> None:
    """Dispatch upgrade save / version activation / version discard sub-actions."""
    from app.services.api_integration.versions import (
        ApiIntegrationVersionService,
        VersionConflictError,
        VersionValidationError,
    )
    from app.services.api_integration.projector import (
        ActivationPrerequisiteError,
    )
    from app.services.api_integration.service import (
        ApiIntegrationService,
        serialize_version_summary,
    )
    from app.services.api_integration.spec_source import SpecFetchError
    from app.schemas.api_integration import ApiVersionOperationUpdateItem

    service = ApiIntegrationVersionService()

    candidate_content = data.get("candidate_spec_content")
    candidate_source_url = data.get("candidate_spec_source_url")
    has_candidate = (
        candidate_content not in (None, "")
        or candidate_source_url not in (None, "")
    )
    if has_candidate:
        candidate_format = data.get("candidate_spec_format")
        raw_curation = data.get("candidate_curation") or []
        if not isinstance(raw_curation, list):
            raise _validation_error(
                structured_error(
                    "candidate_curation",
                    "must be an array",
                    "Provide a list of {operation_key, is_selected?, curated_description?}.",
                )
            )
        curation_updates: list[dict[str, Any]] = []
        for entry in raw_curation:
            if not isinstance(entry, dict):
                raise _validation_error(
                    structured_error(
                        "candidate_curation",
                        "each entry must be an object",
                        "Provide {operation_key, is_selected?, curated_description?}.",
                    )
                )
            try:
                parsed = ApiVersionOperationUpdateItem.model_validate(entry)
            except Exception as exc:  # pydantic.ValidationError
                raise _decision_payload_error(exc) from exc
            curation_updates.append(parsed.model_dump(exclude_unset=True))
        try:
            (
                resolved_content,
                resolved_format,
                clean_source_url,
            ) = await ApiIntegrationService()._resolve_spec_input(
                content=candidate_content or "",
                source_format=candidate_format,
                source_url=candidate_source_url,
            )
        except SpecFetchError as exc:
            raise _api_error_http(exc) from exc
        try:
            save_result = await service.save_upgrade_version(
                db,
                server,
                resolved_content,
                resolved_format,
                curation_updates=curation_updates,
                created_by_id=await _best_effort_user_id(db, user_sub),
                source_url=clean_source_url,
            )
        except (VersionValidationError, VersionConflictError) as exc:
            raise _api_error_http(exc) from exc
        version_summary = None
        if save_result.version is not None:
            profile, versions = await _load_api_versions(db, server)
            version_summary = serialize_version_summary(
                save_result.version,
                profile=profile,
                versions=versions,
                editable=True,
                is_active=False,
            )
        save_payload = save_result.to_response(version_summary=version_summary)
        _api_subaction_result(server, "version_save", save_payload)
    elif candidate_content is not None or candidate_source_url is not None:
        raise _validation_error(
            structured_error(
                "candidate_spec_content",
                "must not be empty",
                "Provide the upgraded OpenAPI 3.x JSON/YAML document in "
                "candidate_spec_content or a candidate_spec_source_url to retrieve it.",
            )
        )

    raw_activate = data.get("activate_version")
    if raw_activate not in (None, ""):
        target, _profile, _versions = await _resolve_api_version(
            db, server, raw_activate
        )
        try:
            summary = await service.activate_version(
                db,
                server,
                target.id,
                activated_by_id=await _best_effort_user_id(db, user_sub),
            )
        except (
            VersionValidationError,
            VersionConflictError,
            ActivationPrerequisiteError,
        ) as exc:
            raise _api_error_http(exc) from exc
        profile, versions = await _load_api_versions(db, server)
        activated = summary["version"]
        demoted = summary.get("demoted_version")
        payload = {
            "integration_id": str(server.id),
            "active_version_id": str(activated.id),
            "active_version_number": activated.version_number,
            "activated_version": serialize_version_summary(
                activated, profile=profile, versions=versions
            ),
            "demoted_version": (
                serialize_version_summary(
                    demoted, profile=profile, versions=versions
                )
                if demoted is not None
                else None
            ),
            "integration_status": _enum_value(server.status),
            "exposed_count": summary.get("exposed_count", 0),
            "catalogue_count": summary.get("catalogue_count", 0),
            "tool_count": summary.get("tool_count", 0),
            "message": f"Version {activated.version_number} activated.",
        }
        _api_subaction_result(server, "version_activation", payload)

    raw_discard = data.get("discard_version")
    if raw_discard not in (None, ""):
        target, _profile, _versions = await _resolve_api_version(
            db, server, raw_discard
        )
        try:
            result = await service.discard_version(db, server, target.id)
        except (VersionValidationError, VersionConflictError) as exc:
            raise _api_error_http(exc) from exc
        _api_subaction_result(
            server,
            "version_discard",
            {
                "discarded_version_id": str(result["discarded_version_id"]),
                "version_number": result["version_number"],
                "message": f"Version {result['version_number']} discarded.",
            },
        )


async def _create_new_family(
    db: AsyncSession,
    resource: str,
    name: str,
    data: dict[str, Any],
    tenant_id: Any,
    user_sub: str,
    args: dict[str, Any],
) -> Any:
    """Build the ORM row for one Phase-3 family (resolve-before-write)."""
    validator = PayloadValidator(db, tenant_id)

    if resource == "api_integrations":
        from app.services.api_integration.service import (
            ApiIntegrationError,
            ApiIntegrationService,
            ApiIntegrationValidationError,
        )

        service = ApiIntegrationService()
        try:
            server = await service.create_integration(
                db,
                tenant_id,
                name=name,
                slug=data.get("slug"),
                description=data.get("description"),
            )
            spec_content = data.get("spec_content")
            spec_source_url = data.get("spec_source_url")
            if spec_content not in (None, "") or spec_source_url not in (None, ""):
                from app.services.api_integration.spec_source import SpecFetchError
                from app.services.api_integration.versions import (
                    VersionConflictError,
                    VersionValidationError,
                )

                try:
                    import_result = await service.import_initial_spec(
                        db,
                        tenant_id,
                        server.id,
                        content=spec_content or "",
                        source_format=data.get("spec_format"),
                        source_url=spec_source_url,
                        created_by_id=await _best_effort_user_id(db, user_sub),
                    )
                except ApiIntegrationError as exc:
                    raise _api_error_http(exc) from exc
                except SpecFetchError as exc:
                    raise _api_error_http(exc) from exc
                except (VersionValidationError, VersionConflictError) as exc:
                    raise _api_error_http(exc) from exc
                _api_subaction_result(
                    server,
                    "spec_import",
                    {
                        "version": import_result["version"],
                        "catalogue_count": import_result["catalogue_count"],
                        "exposed_count": import_result["exposed_count"],
                        "warnings": import_result["warnings"],
                    },
                )
            if "operation_curation" in data:
                curation = await _update_api_version_curation(
                    db, server, data.get("operation_curation")
                )
                _api_subaction_result(server, "operation_curation", curation)
            return server
        except ApiIntegrationValidationError as exc:
            raise _api_error_http(exc) from exc
        except ApiIntegrationError as exc:
            raise _api_error_http(exc) from exc

    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpServer
        from app.services.api_integration.sessions import (
            ApiSessionError,
            ApiSessionService,
        )

        server_id = await _resolve_parent_reference(
            db, resource, args, data, tenant_id, required=True
        )
        server = await db.get(McpServer, server_id)
        if server is None:
            raise ReferenceNotFoundError(
                f"api integration not found in this workspace: '{server_id}'."
            )
        is_active_raw = validator.coerce_bool(data.get("is_active", True), "is_active")
        try:
            return await ApiSessionService().create_session(
                db,
                server,
                name=name,
                description=data.get("description"),
                auth_type=data.get("auth_type", "api_key"),
                credential_config=data.get("credential_config"),
                is_default=data.get("is_default"),
                is_active=True if is_active_raw is None else is_active_raw,
                require_credentials=False,
            )
        except ApiSessionError as exc:
            raise _api_error_http(exc) from exc

    if resource == "notification_channels":
        from app.api.v1.notifications import _property_context
        from app.core.credential_vault import get_vault
        from app.db.models.notifications import ChannelType, NotificationChannel
        from app.services.notifications.repository import NotificationRepository

        _validate_channel_name(name)
        channel_type = validator.coerce_enum(
            ChannelType, data.get("channel_type"), "channel_type", required=True
        )
        is_active = validator.coerce_bool(data.get("is_active", True), "is_active")
        properties = _validate_channel_properties(data.get("properties"), creating=True)
        channel = NotificationChannel(
            tenant_id=tenant_id,
            name=name,
            channel_type=channel_type,
            description=data.get("description"),
            is_active=True if is_active is None else is_active,
        )
        db.add(channel)
        await db.flush()
        if properties:
            vault = get_vault()
            repo = NotificationRepository(db)
            for key, value in properties:
                prop_id = uuid.uuid4()
                encrypted = await vault.encrypt_scoped(
                    str(value), _property_context(channel, prop_id), db
                )
                await repo.set_channel_property(
                    channel.id, key, encrypted, False, property_id=prop_id
                )
        return channel

    if resource == "notification_recipient_groups":
        from app.api.v1.notifications import _slugify
        from app.db.models.notifications import RecipientGroup
        from app.services.notifications.repository import NotificationRepository

        slug = str(data.get("slug") or "").strip() or _slugify(name)
        validator.check_slug_pattern(slug, "slug")
        duplicate = (
            await db.execute(
                select(RecipientGroup.id).where(
                    RecipientGroup.tenant_id == tenant_id,
                    RecipientGroup.slug == slug,
                )
            )
        ).first()
        if duplicate is not None:
            raise HTTPException(
                status_code=409,
                detail=f"A recipient group with slug '{slug}' already exists.",
            )
        additions = await _resolve_channel_additions(
            db, tenant_id, data.get("channel_additions")
        )
        is_active = validator.coerce_bool(data.get("is_active", True), "is_active")
        group = RecipientGroup(
            tenant_id=tenant_id,
            name=name,
            slug=slug,
            description=data.get("description"),
            is_active=True if is_active is None else is_active,
        )
        db.add(group)
        await db.flush()
        repo = NotificationRepository(db)
        for channel_id, props in additions:
            await repo.assign_channel_to_group(group.id, channel_id, props)
        return group

    if resource == "mcp_sessions":
        from app.api.v1.mcp_hub import (
            _clear_other_defaults,
            _reject_cc_mutation,
            _resolve_session_credential_requirement,
        )
        from app.db.models.mcp_hub import (
            CredentialRequirement,
            McpServer,
            McpSession,
            McpSessionAuthType,
        )
        from app.services.mcp_session_test import test_mcp_session_connection

        server_id = await _resolve_parent_reference(
            db, resource, args, data, tenant_id, required=True
        )
        server = (
            await db.execute(
                select(McpServer).where(
                    McpServer.id == server_id, McpServer.tenant_id == tenant_id
                )
            )
        ).scalars().first()
        if server is None:
            raise ReferenceNotFoundError(
                f"mcp server not found in this workspace: '{server_id}'."
            )
        _reject_cc_mutation(server, sessions=True)
        duplicate = (
            await db.execute(
                select(McpSession.id).where(
                    McpSession.server_id == server_id, McpSession.name == name
                )
            )
        ).first()
        if duplicate is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"A session named '{name}' already exists on this server "
                    "(session names are unique per server)."
                ),
            )
        auth_type = validator.coerce_enum(
            McpSessionAuthType,
            data.get("auth_type", "api_key"),
            "auth_type",
            default=McpSessionAuthType.api_key,
        )
        requested_requirement = validator.coerce_enum(
            CredentialRequirement,
            data.get("credential_requirement"),
            "credential_requirement",
        )
        try:
            requirement = _resolve_session_credential_requirement(
                auth_type, requested_requirement
            )
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
            raise structured_error(
                "credential_requirement",
                detail,
                "A passthrough session declares per_identity credentials; a "
                "stored-credential session is platform_held.",
            ) from exc
        existing_count = (
            await db.execute(
                select(func.count())
                .select_from(McpSession)
                .where(McpSession.server_id == server_id)
            )
        ).scalar_one()
        is_default = bool(validator.coerce_bool(data.get("is_default"), "is_default"))
        session = McpSession(
            server_id=server_id,
            name=name,
            description=data.get("description"),
            auth_type=auth_type,
            credential_requirement=requirement,
            identity_subject=data.get("identity_subject"),
            identity_binding=_coerce_json_object(
                data.get("identity_binding"), "identity_binding"
            ),
            # Credential material is UI-only: never accepted through the toolset.
            encrypted_credentials=None,
            is_active=True,
            requires_reauth=False,
            is_default=(existing_count == 0) or is_default,
        )
        db.add(session)
        await db.flush()
        if session.is_default:
            await _clear_other_defaults(server_id, session.id, db)
        test_result = await test_mcp_session_connection(server, session, db)
        session._connection_test = test_result.to_dict()
        return session

    if resource == "agent_clients":
        from app.db.models.agent_client import (
            AgentClient,
            AgentClientKeyType,
            AgentClientRateLimitWindow,
            AgentClientStatus,
        )
        from app.db.models.agents import AgentType
        from app.services.agent_client_service import (
            check_duplicate_name as _client_duplicate_name,
            check_duplicate_slug as _client_duplicate_slug,
            generate_client_key,
            slugify,
        )

        agent_type_id = await validator.resolve_fk(
            AgentType, data.get("agent_type_id"), "agent_type_id", "agent type", required=True
        )
        key_type = validator.coerce_enum(
            AgentClientKeyType, data.get("key_type"), "key_type", required=True
        )
        origins = _coerce_str_list(data.get("allowed_origins"), "allowed_origins")
        if key_type == AgentClientKeyType.publishable and not origins:
            raise structured_error(
                "allowed_origins",
                "is required for a publishable client",
                "A browser-safe (publishable) client must allow at least one origin.",
            )
        window = validator.coerce_enum(
            AgentClientRateLimitWindow,
            data.get("rate_limit_window"),
            "rate_limit_window",
        )
        rate_limit = validator.coerce_int(data.get("rate_limit"), "rate_limit")
        expires_at = _coerce_datetime(data.get("expires_at"), "expires_at")
        if await _client_duplicate_name(name, db, tenant_id=tenant_id):
            raise HTTPException(
                status_code=409,
                detail="A client with this name already exists. Choose a different name.",
            )
        slug = str(data.get("slug") or "").strip() or slugify(name)
        if await _client_duplicate_slug(slug, db, tenant_id=tenant_id):
            raise HTTPException(
                status_code=409,
                detail="A client with this slug already exists. Choose a different slug.",
            )
        raw_key, key_hash, key_prefix = generate_client_key(key_type)
        del raw_key  # the one-time credential never enters a tool result
        client = AgentClient(
            tenant_id=tenant_id,
            name=name,
            slug=slug,
            agent_type_id=agent_type_id,
            key_type=key_type,
            key_hash=key_hash,
            key_prefix=key_prefix,
            status=AgentClientStatus.active,
            allowed_origins=origins,
            rate_limit=rate_limit,
            rate_limit_window=window,
            expires_at=expires_at,
        )
        db.add(client)
        await db.flush()
        client._credential_delivery = CLIENT_CREDENTIAL_DELIVERY
        return client

    if resource == "agent_api_keys":
        from app.db.models.agent_api_key import AgentApiKey, ApiKeyStatus
        from app.db.models.agents import (
            AgentIdentity,
            AgentIdentityStatus,
            AgentRole,
            AgentRoleIdentity,
        )
        from app.services.api_key_service import (
            check_duplicate_name as _key_duplicate_name,
            generate_api_key,
        )

        identity_id = await validator.resolve_fk(
            AgentIdentity,
            data.get("agent_identity_id"),
            "agent_identity_id",
            "agent identity",
            required=True,
        )
        role_id = await validator.resolve_fk(
            AgentRole, data.get("agent_role_id"), "agent_role_id", "agent role", required=True
        )
        identity = (
            await db.execute(
                select(AgentIdentity).where(
                    AgentIdentity.id == identity_id,
                    AgentIdentity.tenant_id == tenant_id,
                )
            )
        ).scalars().first()
        if identity is None or identity.status != AgentIdentityStatus.active:
            raise ReferenceNotFoundError(
                "agent identity not found or not active in this workspace."
            )
        assigned = (
            await db.execute(
                select(AgentRoleIdentity).where(
                    AgentRoleIdentity.identity_id == identity_id,
                    AgentRoleIdentity.role_id == role_id,
                )
            )
        ).first()
        if assigned is None:
            raise structured_error(
                "agent_role_id",
                "is not assigned to the selected agent identity",
                "Assign the identity to the role first (update_agent_identity role_ids), then retry.",
            )
        if await _key_duplicate_name(name, db, tenant_id=tenant_id):
            raise HTTPException(
                status_code=409,
                detail="An API key with this name already exists. Choose a different name.",
            )
        expires_at = _coerce_datetime(data.get("expires_at"), "expires_at")
        raw_key, key_hash, key_prefix = generate_api_key()
        del raw_key  # the one-time credential never enters a tool result
        api_key = AgentApiKey(
            tenant_id=tenant_id,
            name=name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            agent_identity_id=identity_id,
            agent_role_id=role_id,
            status=ApiKeyStatus.active,
            expires_at=expires_at,
        )
        db.add(api_key)
        await db.flush()
        api_key._credential_delivery = API_KEY_CREDENTIAL_DELIVERY
        return api_key

    if resource == "user_roles":
        from app.db.models.identity import Role

        duplicate = (
            await db.execute(
                select(Role.id).where(
                    Role.tenant_id == tenant_id, Role.name == name
                )
            )
        ).first()
        if duplicate is not None:
            raise HTTPException(
                status_code=409, detail=f"Role '{name}' already exists."
            )
        role = Role(
            tenant_id=tenant_id,
            name=name,
            description=data.get("description"),
        )
        db.add(role)
        await db.flush()
        await _add_policy_statements(
            db, role.id, tenant_id, data.get("policy_statements")
        )
        return role

    if resource == "permission_policies":
        role_id = await _resolve_parent_reference(
            db, resource, args, data, tenant_id, required=True
        )
        spec = _FAMILY_SPECS[_singular(resource)]
        parent_fields = set(spec.parent.reference_fields) if spec.parent else set()
        payload = _validate_policy_statement(
            {k: v for k, v in data.items() if k not in parent_fields},
            0,
            prefix="policy",
        )
        return await _create_policy_statement(db, role_id, tenant_id, payload)

    if resource == "decision_model_providers":
        from app.schemas.system_one import SystemOneProviderCreate
        from app.services.system_one.provider_config_service import (
            SystemOneProviderConfigService,
            SystemOneProviderError,
        )

        provider_type = str(data.get("provider_type") or "").strip()
        if not provider_type:
            raise structured_error(
                "provider_type", "is required", "Provide the vendor/provider type."
            )
        base_url = validator.require(
            data.get("base_url"), "base_url", "Provide the vendor base URL."
        )
        api_key = validator.require(
            data.get("api_key"),
            "api_key",
            "Provide the vendor credential (write-only — it is never echoed).",
        )
        enabled = validator.coerce_bool(data.get("enabled", True), "enabled")
        enabled_models = _coerce_str_list(data.get("enabled_models"), "enabled_models")
        # The vendor service requires ``default_model`` to belong to the
        # provider's catalogue; derive it from the seeded model list.
        catalogue = [m for m in (enabled_models or []) if m]
        try:
            payload = SystemOneProviderCreate(
                provider_type=provider_type,
                display_name=name,
                base_url=base_url,
                default_model=(catalogue[0] if catalogue else "jev-latest"),
                api_key=api_key,
                enabled=True if enabled is None else enabled,
                enabled_models=enabled_models,
            )
        except Exception as exc:  # pydantic.ValidationError
            raise _decision_payload_error(exc) from exc
        try:
            config = await SystemOneProviderConfigService().create(
                db, payload, _coerce_tenant_uuid(tenant_id)
            )
        except SystemOneProviderError as exc:
            raise _system_one_http_error(exc) from exc
        config._credential_delivery = PROVIDER_SECRET_STATEMENT
        return config

    if resource == "tenant_invitations":
        from app.db.models.tenant import TenantRole
        from app.db.models.tenant_invitation import (
            TenantInvitation,
            TenantInvitationStatus,
        )
        from app.services.tenancy.quota_service import get_tenant_quota_service

        email = validator.require(
            data.get("email"), "email", "Provide the invitee email address."
        ).lower()
        tenant_role = validator.coerce_enum(
            TenantRole, data.get("tenant_role") or "member", "tenant_role"
        )
        if tenant_role == TenantRole.platform_admin:
            raise structured_error(
                "tenant_role",
                "cannot grant the platform-admin role",
                "Invite with tenant_admin or member.",
            )
        days = validator.coerce_int(data.get("expires_in_days"), "expires_in_days")
        days = 7 if days is None else days
        if not 1 <= days <= 30:
            raise structured_error(
                "expires_in_days",
                "must be between 1 and 30",
                "Provide a whole number of days between 1 and 30.",
            )
        tid = _coerce_tenant_uuid(tenant_id)
        # REST requires a MANAGER membership in addition to the permission pair.
        await _guard_tenant_manager(db, user_sub, tenant_id)
        if tid is not None:
            # Users quota gate — same structured tier/limit/usage refusal as REST.
            await get_tenant_quota_service().ensure_users(db, tid)
        raw_token = secrets.token_urlsafe(32)
        invitation = TenantInvitation(
            tenant_id=tid,
            invited_by_id=None,
            email=email,
            token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
            tenant_role=tenant_role,
            status=TenantInvitationStatus.pending,
            is_single_use=True,
            expires_at=datetime.now(timezone.utc) + timedelta(days=days),
        )
        db.add(invitation)
        await db.flush()
        invitation._credential_delivery = INVITATION_TOKEN_DELIVERY
        return invitation

    if resource == "tenant_identity_providers":
        from app.schemas.system_config import IdentityProviderConfigCreate
        from app.services.oidc_config_service import OIDCConfigError, OIDCConfigService

        provider_scope = validator.require(
            data.get("provider_scope"), "provider_scope", "Provide the provider scope (user or agent)."
        )
        provider_type = validator.require(
            data.get("provider_type"), "provider_type", "Provide the OIDC provider type."
        )
        issuer_url = validator.require(
            data.get("issuer_url"),
            "issuer_url",
            "Provide the OIDC issuer URL (discovery is validated before saving).",
        )
        client_id = validator.require(
            data.get("client_id"), "client_id", "Provide the OIDC client id."
        )
        is_enabled = validator.coerce_bool(data.get("is_enabled", True), "is_enabled")
        try:
            payload = IdentityProviderConfigCreate(
                provider_scope=provider_scope,
                provider_type=provider_type,
                display_name=name,
                issuer_url=issuer_url,
                client_id=client_id,
                client_secret=data.get("client_secret"),
                public_client_id=data.get("public_client_id"),
                scopes=data.get("scopes") or "openid profile email",
                is_enabled=True if is_enabled is None else is_enabled,
                default_tenant_role=data.get("default_tenant_role") or None,
            )
        except Exception as exc:  # pydantic.ValidationError
            raise _decision_payload_error(exc) from exc
        try:
            config = await OIDCConfigService().create_provider(
                db,
                provider_scope=payload.provider_scope,
                provider_type=payload.provider_type,
                display_name=payload.display_name,
                issuer_url=payload.issuer_url,
                client_id=payload.client_id,
                client_secret=payload.client_secret,
                public_client_id=payload.public_client_id,
                scopes=payload.scopes,
                claim_mappings=payload.claim_mappings,
                is_enabled=payload.is_enabled,
                default_tenant_role=payload.default_tenant_role,
                changed_by=user_sub,
                tenant_id=_coerce_tenant_uuid(tenant_id),
            )
        except OIDCConfigError as exc:
            raise _validation_error(
                structured_error(
                    "tenant_identity_provider",
                    str(exc),
                    "Correct the OIDC configuration (issuer_url/client_id/scope) and retry.",
                )
            ) from exc
        config._credential_delivery = PROVIDER_SECRET_STATEMENT
        return config

    raise HTTPException(status_code=404, detail=f"Unknown management resource: {resource}")


async def _resolve_update_row(
    db: AsyncSession,
    resource: str,
    model: Any,
    args: dict[str, Any],
    data: dict[str, Any],
    tenant_id: Any,
) -> Any:
    """Resolve the row an update addresses (tenant-scoped, no partial write)."""
    obj_id = _parse_uuid(args.get("id"))
    if obj_id is not None:
        obj = (
            await db.execute(
                _scoped_select(model, resource, tenant_id).where(model.id == obj_id)
            )
        ).scalars().first()
        if obj is None:
            raise HTTPException(status_code=404, detail=f"{resource[:-1]} not found")
        return obj
    if resource == "api_integrations":
        from app.db.models.mcp_hub import McpServer, McpServerKind

        stmt = _scoped_select(model, resource, tenant_id).where(
            McpServer.kind == McpServerKind.api
        )
        if obj_id is not None:
            stmt = stmt.where(model.id == obj_id)
        else:
            raw_name = str(args.get("name") or data.get("slug") or "").strip()
            if not raw_name:
                raise _validation_error(
                    structured_error(
                        "id",
                        "or name is required",
                        "Provide the API integration id, exact name, or slug.",
                    )
                )
            stmt = stmt.where(
                or_(model.name == raw_name, model.slug == raw_name)
            )
        obj = (await db.execute(stmt)).scalars().first()
        if obj is None:
            raise HTTPException(status_code=404, detail="api integration not found")
        return obj
    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpServer, McpServerKind, McpSession

        stmt = (
            select(McpSession)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .where(McpServer.kind == McpServerKind.api)
        )
        if tenant_id is not None:
            stmt = stmt.where(McpServer.tenant_id == tenant_id)
        if obj_id is not None:
            stmt = stmt.where(McpSession.id == obj_id)
        else:
            raw_name = str(args.get("name") or "").strip()
            if not raw_name:
                raise _validation_error(
                    structured_error(
                        "id",
                        "or name is required",
                        "Provide the API session id (or integration plus session name).",
                    )
                )
            parent_ref = await _resolve_parent_reference(
                db, resource, args, data, tenant_id, required=True
            )
            stmt = stmt.where(
                McpSession.server_id == parent_ref,
                McpSession.name == raw_name,
            )
        obj = (await db.execute(stmt)).scalars().first()
        if obj is None:
            raise HTTPException(status_code=404, detail="api session not found")
        return obj
    if resource == "decision_model_availabilities":
        provider_id = await _resolve_parent_reference(
            db, resource, args, data, tenant_id, required=True
        )
        model_name = str(args.get("name") or data.get("model_name") or "").strip()
        if not model_name:
            raise _validation_error(
                structured_error(
                    "id",
                    "or name is required",
                    "Provide the availability id, or the provider plus the model name.",
                )
            )
        obj = (
            await db.execute(
                select(model).where(
                    model.tenant_id == tenant_id,
                    model.decision_model_provider_id == provider_id,
                    model.model_name == model_name,
                )
            )
        ).scalars().first()
        if obj is not None:
            return obj
        raise HTTPException(status_code=404, detail=f"{resource[:-1]} not found")
    if resource == "tenant_identity_providers":
        name = str(args.get("name") or "").strip()
        if name:
            obj = (
                await db.execute(
                    select(model).where(
                        model.tenant_id == tenant_id, model.display_name == name
                    )
                )
            ).scalars().first()
            if obj is None:
                raise HTTPException(
                    status_code=404, detail=f"{resource[:-1]} not found"
                )
            return obj
    raise _validation_error(
        structured_error(
            "id",
            "is required",
            "Provide the record id (get or list first to find it).",
        )
    )


async def _apply_new_family_update(
    db: AsyncSession,
    resource: str,
    obj: Any,
    args: dict[str, Any],
    data: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
) -> None:
    """Apply the allowed update fields of one Phase-3 family.

    Every rejection happens before the caller flushes/commits, so a refused
    update leaves no partial write behind.
    """
    validator = PayloadValidator(db, tenant_id)
    requested_name = str(args.get("name") or "").strip()

    if resource == "api_integrations":
        from app.services.api_integration.service import (
            ApiIntegrationError,
            ApiIntegrationService,
        )

        service = ApiIntegrationService()
        if requested_name or "description" in data or "slug" in data:
            try:
                await service.update_integration(
                    db,
                    tenant_id,
                    obj.id,
                    name=requested_name or None,
                    slug=data.get("slug") if "slug" in data else None,
                    description=(
                        data["description"]
                        if "description" in data
                        else "__unset__"
                    ),
                )
            except ApiIntegrationError as exc:
                raise _api_error_http(exc) from exc
        if any(k in data for k in ("spec_content", "spec_source_url", "spec_format")):
            spec_content = data.get("spec_content")
            spec_source_url = data.get("spec_source_url")
            if spec_content not in (None, "") or spec_source_url not in (None, ""):
                from app.services.api_integration.spec_source import SpecFetchError
                from app.services.api_integration.versions import (
                    VersionConflictError,
                    VersionValidationError,
                )

                try:
                    import_result = await service.import_initial_spec(
                        db,
                        tenant_id,
                        obj.id,
                        content=spec_content or "",
                        source_format=data.get("spec_format"),
                        source_url=spec_source_url,
                        created_by_id=await _best_effort_user_id(db, user_sub),
                    )
                except ApiIntegrationError as exc:
                    raise _api_error_http(exc) from exc
                except SpecFetchError as exc:
                    raise _api_error_http(exc) from exc
                except (VersionValidationError, VersionConflictError) as exc:
                    raise _api_error_http(exc) from exc
                _api_subaction_result(
                    obj,
                    "spec_import",
                    {
                        "version": import_result["version"],
                        "catalogue_count": import_result["catalogue_count"],
                        "exposed_count": import_result["exposed_count"],
                        "warnings": import_result["warnings"],
                    },
                )
        if data.get("activate_integration") and data.get("deactivate_integration"):
            raise _validation_error(
                structured_error(
                    "activate_integration",
                    "cannot combine activate_integration and deactivate_integration",
                    "Provide at most one lifecycle flag per update.",
                )
            )
        if data.get("deactivate_integration") is True:
            try:
                deactivated = await service.deactivate_integration(
                    db, tenant_id, obj.id
                )
            except ApiIntegrationError as exc:
                raise _api_error_http(exc) from exc
            _api_subaction_result(obj, "deactivate_integration", deactivated)
        if data.get("activate_integration") is True:
            from app.services.api_integration.projector import (
                ActivationPrerequisiteError,
            )
            from app.services.api_integration.versions import (
                VersionConflictError,
                VersionValidationError,
            )

            try:
                activated = await service.activate_integration(
                    db,
                    tenant_id,
                    obj.id,
                    activated_by_id=await _best_effort_user_id(db, user_sub),
                )
            except ApiIntegrationError as exc:
                raise _api_error_http(exc) from exc
            except (
                VersionValidationError,
                VersionConflictError,
                ActivationPrerequisiteError,
            ) as exc:
                raise _api_error_http(exc) from exc
            _api_subaction_result(obj, "activate_integration", activated)
        if "operation_curation" in data:
            curation = await _update_api_version_curation(
                db, obj, data.get("operation_curation")
            )
            _api_subaction_result(obj, "operation_curation", curation)
        await _handle_api_version_action(db, obj, data, user_sub)
        return

    if resource == "api_sessions":
        from app.db.models.mcp_hub import McpServer
        from app.services.api_integration.sessions import (
            ApiSessionError,
            ApiSessionService,
        )

        server_stmt = select(McpServer).where(McpServer.id == obj.server_id)
        if tenant_id is not None:
            server_stmt = server_stmt.where(McpServer.tenant_id == tenant_id)
        server = (await db.execute(server_stmt)).scalars().first()
        if server is None:
            raise HTTPException(status_code=404, detail="api integration not found")
        kwargs: dict[str, Any] = {}
        if requested_name:
            kwargs["name"] = requested_name
        if "description" in data:
            kwargs["description"] = data["description"]
        if "auth_type" in data:
            kwargs["auth_type"] = data["auth_type"]
        if "credential_config" in data:
            kwargs["credential_config"] = data["credential_config"]
        if "is_default" in data:
            kwargs["is_default"] = data["is_default"]
        if "is_active" in data:
            kwargs["is_active"] = data["is_active"]
        try:
            await ApiSessionService().update_session(
                db, server, obj.id, **kwargs
            )
        except ApiSessionError as exc:
            raise _api_error_http(exc) from exc
        return

    if resource == "notification_channels":
        from app.api.v1.notifications import _property_context
        from app.core.credential_vault import get_vault
        from app.services.notifications.repository import NotificationRepository

        if "description" in data:
            obj.description = data["description"]
        if "is_active" in data:
            obj.is_active = bool(validator.coerce_bool(data["is_active"], "is_active"))
        if "properties" in data:
            repo = NotificationRepository(db)
            vault = get_vault()
            existing = {p.key: p for p in await repo.get_channel_properties(obj.id)}
            for key, value in _validate_channel_properties(
                data["properties"], creating=False
            ):
                if value is None:
                    # Omit-means-unchanged: never blank an existing property.
                    continue
                prop = existing.get(key)
                prop_id = prop.id if prop is not None else uuid.uuid4()
                encrypted = await vault.encrypt_scoped(
                    str(value), _property_context(obj, prop_id), db
                )
                await repo.set_channel_property(
                    obj.id, key, encrypted, False, property_id=prop_id
                )
            # NOTE: properties are never removed by an update (no destructive verb).
        if requested_name:
            _validate_channel_name(requested_name)
            duplicate = (
                await db.execute(
                    select(type(obj).id).where(
                        type(obj).tenant_id == tenant_id,
                        type(obj).name == requested_name,
                        type(obj).id != obj.id,
                    )
                )
            ).first()
            if duplicate is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"A notification channel named '{requested_name}' already exists.",
                )
            obj.name = requested_name
        return

    if resource == "notification_recipient_groups":
        from app.services.notifications.repository import NotificationRepository

        if "description" in data:
            obj.description = data["description"]
        if "is_active" in data:
            obj.is_active = bool(validator.coerce_bool(data["is_active"], "is_active"))
        repo = NotificationRepository(db)
        for channel_id, props in await _resolve_channel_additions(
            db, tenant_id, data.get("channel_additions")
        ):
            await repo.assign_channel_to_group(obj.id, channel_id, props)
        if requested_name:
            duplicate = (
                await db.execute(
                    select(type(obj).id).where(
                        type(obj).tenant_id == tenant_id,
                        type(obj).name == requested_name,
                        type(obj).id != obj.id,
                    )
                )
            ).first()
            if duplicate is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"A recipient group named '{requested_name}' already exists.",
                )
            obj.name = requested_name
        return

    if resource == "mcp_sessions":
        from app.api.v1.mcp_hub import (
            _clear_other_defaults,
            _reject_cc_mutation,
            _resolve_session_credential_requirement,
        )
        from app.db.models.mcp_hub import (
            CredentialRequirement,
            McpServer,
            McpSessionAuthType,
        )
        from app.db.models.mcp_hub import McpSession as _McpSession
        from app.schemas.mcp_hub import derive_credential_requirement
        from app.services.mcp_session_test import test_mcp_session_connection

        server = (
            await db.execute(
                select(McpServer).where(
                    McpServer.id == obj.server_id, McpServer.tenant_id == tenant_id
                )
            )
        ).scalars().first()
        if server is None:
            raise HTTPException(status_code=404, detail="MCP server not found")
        _reject_cc_mutation(server, sessions=True)
        credential_touched = False
        if "description" in data:
            obj.description = data["description"]
        if "identity_subject" in data:
            obj.identity_subject = data["identity_subject"]
        if "identity_binding" in data:
            obj.identity_binding = _coerce_json_object(
                data["identity_binding"], "identity_binding"
            )
        if "auth_type" in data:
            obj.auth_type = validator.coerce_enum(
                McpSessionAuthType, data["auth_type"], "auth_type"
            )
            credential_touched = True
        requested_requirement = validator.coerce_enum(
            CredentialRequirement,
            data.get("credential_requirement"),
            "credential_requirement",
        )
        if requested_requirement is not None:
            credential_touched = True
        if credential_touched:
            effective_auth_type = obj.auth_type
            try:
                if requested_requirement is not None:
                    obj.credential_requirement = _resolve_session_credential_requirement(
                        effective_auth_type, requested_requirement
                    )
                elif "auth_type" in data:
                    obj.credential_requirement = derive_credential_requirement(
                        effective_auth_type
                    )
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                raise structured_error(
                    "credential_requirement",
                    detail,
                    "A passthrough session declares per_identity credentials; a "
                    "stored-credential session is platform_held.",
                ) from exc
        if "is_default" in data:
            obj.is_default = bool(validator.coerce_bool(data["is_default"], "is_default"))
        if "is_active" in data:
            obj.is_active = bool(validator.coerce_bool(data["is_active"], "is_active"))
        await db.flush()
        if obj.is_default:
            await _clear_other_defaults(obj.server_id, obj.id, db)
        if credential_touched:
            # Informational parity with the REST create path: a credential-shape
            # change is re-tested (never blocks the write).
            test_result = await test_mcp_session_connection(server, obj, db)
            obj._connection_test = test_result.to_dict()
        if requested_name and requested_name != obj.name:
            duplicate = (
                await db.execute(
                    select(_McpSession.id).where(
                        _McpSession.server_id == obj.server_id,
                        _McpSession.name == requested_name,
                        _McpSession.id != obj.id,
                    )
                )
            ).first()
            if duplicate is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"A session named '{requested_name}' already exists on this server."
                    ),
                )
            obj.name = requested_name
        return

    if resource == "agent_clients":
        from app.db.models.agent_client import (
            AgentClientKeyType,
            AgentClientRateLimitWindow,
            AgentClientStatus,
        )

        if "allowed_origins" in data:
            origins = _coerce_str_list(data["allowed_origins"], "allowed_origins")
            if obj.key_type == AgentClientKeyType.publishable and not origins:
                raise structured_error(
                    "allowed_origins",
                    "is required for a publishable client",
                    "Keep at least one allowed origin on a browser-safe client.",
                )
            obj.allowed_origins = origins
        if "rate_limit" in data:
            obj.rate_limit = validator.coerce_int(data["rate_limit"], "rate_limit")
        if "rate_limit_window" in data:
            obj.rate_limit_window = validator.coerce_enum(
                AgentClientRateLimitWindow,
                data["rate_limit_window"],
                "rate_limit_window",
            )
        if "status" in data:
            if obj.status == AgentClientStatus.revoked:
                raise structured_error(
                    "status",
                    "cannot change the status of a revoked client",
                    "Create a new client instead — revocation is permanent.",
                )
            status = validator.coerce_enum(
                AgentClientStatus, data["status"], "status"
            )
            if status == AgentClientStatus.revoked:
                raise structured_error(
                    "status",
                    "is not an accepted value here",
                    "Use revoke_agent_client to revoke a client (active/inactive are the updateable states).",
                )
            obj.status = status
        return

    if resource == "user_roles":
        if obj.is_system and (requested_name or "description" in data):
            raise HTTPException(
                status_code=403, detail="System roles cannot be modified."
            )
        if "description" in data:
            obj.description = data["description"]
        statements = data.get("policy_statements")
        if statements is not None:
            await _add_policy_statements(db, obj.id, tenant_id, statements)
        if requested_name and requested_name != obj.name:
            duplicate = (
                await db.execute(
                    select(type(obj).id).where(
                        type(obj).tenant_id == tenant_id,
                        type(obj).name == requested_name,
                        type(obj).id != obj.id,
                    )
                )
            ).first()
            if duplicate is not None:
                raise HTTPException(
                    status_code=409, detail=f"Role '{requested_name}' already exists."
                )
            obj.name = requested_name
        return

    if resource == "permission_policies":
        spec = _FAMILY_SPECS[_singular(resource)]
        parent_fields = set(spec.parent.reference_fields) if spec.parent else set()
        payload = _validate_policy_statement(
            {k: v for k, v in data.items() if k not in parent_fields},
            0,
            prefix="policy",
        )
        from app.db.models.policy_action import PolicyAction
        from app.db.models.policy_resource import PolicyResource

        obj.effect = payload["effect"]
        obj.module = payload["module"]
        await db.flush()
        # Replace the statement's children (the statement row itself persists —
        # this is not a destructive operation).
        for action in (
            await db.execute(
                select(PolicyAction).where(PolicyAction.policy_statement_id == obj.id)
            )
        ).scalars().all():
            await db.delete(action)
        for resource_row in (
            await db.execute(
                select(PolicyResource).where(
                    PolicyResource.policy_statement_id == obj.id
                )
            )
        ).scalars().all():
            await db.delete(resource_row)
        await db.flush()
        for action in payload["actions"]:
            db.add(PolicyAction(policy_statement_id=obj.id, action=action))
        for resource_row in payload["resources"]:
            db.add(
                PolicyResource(
                    policy_statement_id=obj.id,
                    resource_type=resource_row["resource_type"],
                    resource_id=resource_row["resource_id"],
                )
            )
        await db.flush()
        return

    if resource == "decision_model_providers":
        from app.schemas.system_one import SystemOneProviderUpdate
        from app.services.system_one.provider_config_service import (
            SystemOneProviderConfigService,
            SystemOneProviderError,
        )

        updates: dict[str, Any] = {}
        if requested_name:
            updates["display_name"] = requested_name
        for field in ("base_url", "enabled", "enabled_models"):
            if field in data:
                updates[field] = data[field]
        if "enabled" in updates:
            updates["enabled"] = bool(
                validator.coerce_bool(updates["enabled"], "enabled")
            )
        if "enabled_models" in updates:
            updates["enabled_models"] = _coerce_str_list(
                updates["enabled_models"], "enabled_models"
            )
        if "base_url" in updates:
            updates["base_url"] = validator.require(
                updates["base_url"], "base_url", "Provide the vendor base URL."
            )
        # api_key is WRITE-ONLY: omit ⇒ the stored credential is preserved.
        if data.get("api_key"):
            updates["api_key"] = str(data["api_key"])
        if not updates:
            return
        try:
            payload = SystemOneProviderUpdate.model_validate(updates)
        except Exception as exc:  # pydantic.ValidationError
            raise _decision_payload_error(exc) from exc
        try:
            await SystemOneProviderConfigService().update(
                db, obj.id, payload, _coerce_tenant_uuid(tenant_id)
            )
        except SystemOneProviderError as exc:
            raise _system_one_http_error(exc) from exc
        return

    if resource == "decision_model_availabilities":
        from app.db.models.decision_model_availability import (
            DecisionModelAvailabilityDisabledReason,
        )
        from app.services.system_one.decision_model_availability_service import (
            DecisionModelCatalogueError,
            DecisionModelCatalogueService,
        )

        if "disabled_reason" in data:
            reason = validator.coerce_enum(
                DecisionModelAvailabilityDisabledReason,
                data["disabled_reason"],
                "disabled_reason",
            )
            if reason == DecisionModelAvailabilityDisabledReason.vendor_cascaded:
                raise structured_error(
                    "disabled_reason",
                    "'vendor_cascaded' is derived, not set",
                    "Disable/enable the parent provider (update_decision_model_provider "
                    "enabled) to cascade; use 'manual' for a single model.",
                )
        if "is_disabled" not in data:
            return
        is_disabled = bool(
            validator.coerce_bool(data["is_disabled"], "is_disabled")
        )
        try:
            await DecisionModelCatalogueService().set_model_disabled(
                db,
                obj.decision_model_provider_id,
                obj.model_name,
                is_disabled,
                _coerce_tenant_uuid(tenant_id),
            )
        except DecisionModelCatalogueError as exc:
            raise _validation_error(
                structured_error(
                    "decision_model_availability",
                    str(exc),
                    "Check the parent provider still exists, then retry.",
                )
            ) from exc
        return

    if resource == "tenant_members":
        from app.api.deps import guard_non_root_membership
        from app.db.models.tenant import TenantRole
        from app.db.models.tenant_membership import TenantUserMembershipStatus

        member = obj
        if getattr(member, "tenant_id", None) != tenant_id:
            # Self-addressed family: a foreign / unknown membership is not-found.
            raise HTTPException(status_code=404, detail="member not found")
        if "tenant_role" not in data and "status" not in data:
            return
        # REST requires a MANAGER membership in addition to the permission pair.
        await _guard_tenant_manager(db, user_sub, tenant_id)
        await guard_non_root_membership(
            db,
            member,
            action="role_change" if "tenant_role" in data else "status_change",
        )
        if member.tenant_role == TenantRole.platform_admin:
            raise HTTPException(
                status_code=403,
                detail="Platform-admin memberships cannot be changed here",
            )
        if "tenant_role" in data:
            member.tenant_role = validator.coerce_enum(
                TenantRole, data["tenant_role"], "tenant_role"
            )
        if "status" in data:
            member.status = validator.coerce_enum(
                TenantUserMembershipStatus, data["status"], "status"
            )
        return

    if resource == "tenant_identity_providers":
        from app.services.oidc_config_service import OIDCConfigError, OIDCConfigService

        if getattr(obj, "tenant_id", None) != tenant_id:
            raise HTTPException(
                status_code=404, detail="tenant identity provider not found"
            )
        try:
            payload = _identity_provider_update_payload(data, requested_name)
        except structured_error as exc:  # single-problem validation error
            raise _validation_error(exc) from exc
        if payload is None:
            return
        try:
            await OIDCConfigService().update_provider(
                db,
                obj.provider_scope,
                provider_type=payload.get("provider_type"),
                display_name=payload.get("display_name"),
                issuer_url=payload.get("issuer_url"),
                client_id=payload.get("client_id"),
                # Write-only: omitted ⇒ the stored secret is preserved.
                client_secret=payload.get("client_secret"),
                public_client_id=payload.get("public_client_id"),
                scopes=payload.get("scopes"),
                claim_mappings=None,
                is_enabled=payload.get("is_enabled"),
                default_tenant_role=payload.get("default_tenant_role"),
                changed_by="management-tool",
                tenant_id=_coerce_tenant_uuid(tenant_id),
            )
        except OIDCConfigError as exc:
            raise _validation_error(
                structured_error(
                    "tenant_identity_provider",
                    str(exc),
                    "Correct the OIDC configuration and retry; nothing was written.",
                )
            ) from exc
        return

    return


def _identity_provider_update_payload(
    data: dict[str, Any], requested_name: str
) -> dict[str, Any] | None:
    """Validate the IdP update fields (OIDCConfigService does discovery/audit)."""
    from app.schemas.system_config import IdentityProviderConfigUpdate

    updates: dict[str, Any] = {}
    if requested_name:
        updates["display_name"] = requested_name
    for field in (
        "provider_type",
        "issuer_url",
        "client_id",
        "public_client_id",
        "scopes",
        "is_enabled",
        "default_tenant_role",
    ):
        if field in data:
            updates[field] = data[field]
    if "default_tenant_role" in updates and not updates["default_tenant_role"]:
        updates["default_tenant_role"] = None
    # Write-only credential: an omitted (or empty) value preserves the stored one.
    if data.get("client_secret"):
        updates["client_secret"] = str(data["client_secret"])
    if not updates:
        return None
    try:
        IdentityProviderConfigUpdate.model_validate(updates)
    except Exception as exc:  # pydantic.ValidationError
        raise _decision_payload_error(exc) from exc
    return updates


# ── Aggregate update handlers ──────────────────────────────────────────────


async def _update_system_configuration(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    """Per-child UPDATE of the tenant-scoped System Configuration children."""
    from app.db.models.agents import AgentInputType, AgentOutputType, AgentType
    from app.services.agents.assistant_seeder import (
        ASSISTANT_AGENT_TYPE_NAME,
        ASSISTANT_SYSTEM_INSTRUCTION,
    )
    from app.services.agents.optimizer_model_settings import OPTIMIZER_MODEL_KEY
    from app.services.agents.workflow_generation_settings import (
        WORKFLOW_GENERATION_MODEL_KEY,
    )
    from app.services.tenancy.tenant_settings_service import set_value

    data = args.get("data") if isinstance(args.get("data"), dict) else {}
    if "conversation_turn_resume_ttl_seconds" in data:
        raise _validation_error(
            structured_error(
                "conversation_turn_resume_ttl_seconds",
                "is read-only in this family",
                "Update the answerable window with update_tenant_setting "
                "(key 'conversation_turn_resume_ttl_seconds').",
            )
        )
    PayloadValidator.reject_unknown(
        data,
        _ALLOWED_UPDATE_FIELDS["system_configurations"],
        "update_system_configuration",
    )
    writable = {
        "assistant_model_id",
        "workflow_generation_model_id",
        "optimizer_model_id",
    }
    if not (writable & set(data)):
        raise _validation_error(
            structured_error(
                "data",
                "contains no writable child",
                "Provide assistant_model_id, workflow_generation_model_id or optimizer_model_id.",
            )
        )
    tid = _coerce_tenant_uuid(tenant_id)
    if tid is None:
        raise HTTPException(
            status_code=400,
            detail="No tenant context is bound to this request.",
        )
    allowed_ids = {option["model_id"] for option in await _available_model_options(db, tenant_id)}

    if "assistant_model_id" in data:
        model_id = _require_enabled_model_id(
            data.get("assistant_model_id"), "assistant_model_id", allowed_ids
        )
        assistant = (
            await db.execute(
                select(AgentType).where(
                    AgentType.tenant_id == tenant_id,
                    AgentType.name == ASSISTANT_AGENT_TYPE_NAME,
                )
            )
        ).scalars().first()
        if assistant is None:
            assistant = AgentType(
                tenant_id=tid,
                name=ASSISTANT_AGENT_TYPE_NAME,
                description=(
                    "System-provided conversational assistant for Control Center "
                    "management."
                ),
                system_instruction=ASSISTANT_SYSTEM_INSTRUCTION,
                input_type=AgentInputType.conversation,
                output_type=AgentOutputType.text,
                is_active=True,
                is_system=True,
            )
            db.add(assistant)
            await db.flush()
        assistant.model_id = model_id
        await db.flush()
    if "workflow_generation_model_id" in data:
        model_id = _require_enabled_model_id(
            data.get("workflow_generation_model_id"),
            "workflow_generation_model_id",
            allowed_ids,
        )
        await set_value(db, tid, WORKFLOW_GENERATION_MODEL_KEY, model_id)
    if "optimizer_model_id" in data:
        model_id = _require_enabled_model_id(
            data.get("optimizer_model_id"), "optimizer_model_id", allowed_ids
        )
        await set_value(db, tid, OPTIMIZER_MODEL_KEY, model_id)

    record = await _system_configuration_payload(db, tenant_id, user_sub)
    marker_record = _SimpleNamespace(id=None, name="system_configuration")
    await _commit_with_applied_marker(
        db,
        applied_marker,
        verb="update",
        resource="system_configurations",
        record=marker_record,
    )
    return {"record": record}


async def _update_tenant_setting(
    db: AsyncSession,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    """SINGLE-ROW per (tenant, key) store: update/upsert by key, no create verb."""
    from app.db.models.tenant_setting import TenantSetting
    from app.services.conversations.turn_resume_settings import (
        RESUME_TTL_SETTING_KEY,
        set_resume_ttl_seconds,
    )
    from app.services.tenancy.tenant_settings_service import set_value

    data = args.get("data") if isinstance(args.get("data"), dict) else {}
    PayloadValidator.reject_unknown(
        data, _ALLOWED_UPDATE_FIELDS["tenant_settings"], "update_tenant_setting"
    )
    tid = _coerce_tenant_uuid(tenant_id)
    if tid is None:
        raise HTTPException(
            status_code=400, detail="No tenant context is bound to this request."
        )
    key = str(args.get("key") or data.get("key") or "").strip()
    row: Any = None
    obj_id = _parse_uuid(args.get("id"))
    if obj_id is not None:
        row = (
            await db.execute(
                select(TenantSetting).where(
                    TenantSetting.id == obj_id, TenantSetting.tenant_id == tid
                )
            )
        ).scalars().first()
        if row is None:
            raise HTTPException(status_code=404, detail="tenant setting not found")
        key = key or row.key
    ttl_provided = "conversation_turn_resume_ttl_seconds" in data
    if ttl_provided:
        # Property-style convenience: this child always addresses its own key.
        key = key or RESUME_TTL_SETTING_KEY
    if not key:
        raise _validation_error(
            structured_error(
                "key",
                "is required",
                "Provide the setting key (e.g. 'conversation_turn_resume_ttl_seconds').",
            )
        )
    if ttl_provided:
        seconds = PayloadValidator(None, None).coerce_int(
            data["conversation_turn_resume_ttl_seconds"],
            "conversation_turn_resume_ttl_seconds",
        )
        if seconds is None:
            raise _validation_error(
                structured_error(
                    "conversation_turn_resume_ttl_seconds",
                    "is required",
                    "Provide a whole number of seconds.",
                )
            )
        if not 30 <= seconds <= 31_536_000:
            raise _validation_error(
                structured_error(
                    "conversation_turn_resume_ttl_seconds",
                    "must be between 30 and 31536000 seconds",
                    "Provide a window of at least 30 seconds (default 86400).",
                )
            )
        # Writes the well-known TTL key (clamped to the 30s floor).
        await set_resume_ttl_seconds(db, tid, seconds)
        key = RESUME_TTL_SETTING_KEY
    elif "value" in data:
        await set_value(db, tid, key, data["value"])
    else:
        raise _validation_error(
            structured_error(
                "value",
                "is required",
                "Provide the JSON value to store for this key.",
            )
        )
    row = (
        await db.execute(
            select(TenantSetting).where(
                TenantSetting.tenant_id == tid, TenantSetting.key == key
            )
        )
    ).scalars().first()
    record = (
        _serialize_tenant_setting(row)
        if row is not None
        else {"id": None, "key": key, "value": data.get("value")}
    )
    marker_record = _SimpleNamespace(
        id=getattr(row, "id", None), name=key
    )
    await _commit_with_applied_marker(
        db,
        applied_marker,
        verb="update",
        resource="tenant_settings",
        record=marker_record,
    )
    return {"record": record}


_SPECIAL_UPDATE_HANDLERS: dict[str, Any] = {
    "system_configurations": _update_system_configuration,
    "tenant_settings": _update_tenant_setting,
}


# ── Revoke verb (non-destructive state transitions) ────────────────────────


async def _revoke_agent_api_key(db: AsyncSession, obj: Any, args: dict[str, Any]) -> bool:
    """Revoke an API key (idempotent).  Returns True when already revoked."""
    from app.db.models.agent_api_key import ApiKeyStatus

    if obj.status == ApiKeyStatus.revoked:
        return True
    obj.status = ApiKeyStatus.revoked
    await db.flush()
    return False


async def _revoke_agent_client(db: AsyncSession, obj: Any, args: dict[str, Any]) -> bool:
    """Permanently invalidate a client (idempotent; the row is kept for audit)."""
    from app.db.models.agent_client import AgentClientStatus

    if obj.status == AgentClientStatus.revoked:
        return True
    obj.status = AgentClientStatus.revoked
    await db.flush()
    return False


async def _revoke_tenant_invitation(
    db: AsyncSession, obj: Any, args: dict[str, Any]
) -> bool:
    """Revoke a pending invitation (idempotent no-op when not pending)."""
    from app.db.models.tenant_invitation import TenantInvitationStatus

    if obj.status != TenantInvitationStatus.pending:
        return True
    obj.status = TenantInvitationStatus.revoked
    obj.token_hash = None
    await db.flush()
    return False


#: resource key → revoke implementation.  Exactly the three revoking surfaces.
_REVOKE_HANDLERS: dict[str, Any] = {
    "agent_api_keys": _revoke_agent_api_key,
    "agent_clients": _revoke_agent_client,
    "tenant_invitations": _revoke_tenant_invitation,
}


async def _revoke_resource(
    db: AsyncSession,
    resource: str,
    args: dict[str, Any],
    tenant_id: Any,
    *,
    user_sub: str = "",
    applied_marker: _AppliedMarker | None = None,
) -> dict[str, Any]:
    """Route ``revoke_<singular>`` to an idempotent state transition.

    No revoke path deletes a row; the transition commits through the same
    applied-marker path as every other write (exactly-once on replay).
    """
    handler = _REVOKE_HANDLERS.get(resource)
    if handler is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": "unknown_revoke",
                "message": (
                    f"'{_singular(resource)}' has no revoke operation."
                ),
            },
        )
    model, name_field = _import_model(resource)
    obj_id = _parse_uuid(args.get("id"))
    name = str(args.get("name") or "").strip()
    stmt = _scoped_select(model, resource, tenant_id)
    if obj_id is not None:
        stmt = stmt.where(model.id == obj_id)
    elif name and name_field != "id":
        stmt = stmt.where(getattr(model, name_field) == name)
    else:
        raise _validation_error(
            structured_error(
                "id",
                "or name is required",
                "Provide the record id (get or list first to find it).",
            )
        )
    obj = (await db.execute(stmt)).scalars().first()
    if obj is None:
        raise HTTPException(status_code=404, detail=f"{resource[:-1]} not found")
    if resource == "tenant_invitations":
        # REST also requires a MANAGER membership for invitation writes.
        await _guard_tenant_manager(db, user_sub, tenant_id)
    already_applied = await handler(db, obj, args)
    await _commit_with_applied_marker(
        db, applied_marker, verb="revoke", resource=resource, record=obj
    )
    return {
        "record": _SERIALIZERS[resource](obj),
        "already_applied": already_applied,
        "status": _enum_value(getattr(obj, "status", None)),
    }


# ── Result extras (delivery path + connection test; never a secret) ────────


def _attach_new_family_result_extras(
    resource: str, obj: Any, record: dict[str, Any], result: dict[str, Any]
) -> None:
    """Attach the delivery-path statement / connection test to a write result."""
    if resource not in _NEW_FAMILY_PLURALS:
        return
    connection_test = getattr(obj, "_connection_test", None)
    if connection_test is not None:
        result["connection_test"] = connection_test
    delivery = getattr(obj, "_credential_delivery", None)
    if delivery:
        result["credential_delivery"] = delivery
    api_subactions = getattr(obj, "_api_subaction_results", None)
    if isinstance(api_subactions, dict) and api_subactions:
        for key, value in api_subactions.items():
            result[key] = value
        result["subactions"] = api_subactions
    if resource == "agent_clients" and record.get("key_prefix"):
        result["key_prefix"] = record["key_prefix"]
    if resource == "agent_api_keys" and record.get("key_prefix"):
        result["key_prefix"] = record["key_prefix"]
    if resource == "mcp_sessions":
        result["has_credentials"] = record.get("has_credentials", False)
