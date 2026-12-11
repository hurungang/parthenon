"""Tool routing endpoint for Communication Hub.

Routes ALL tool calls from Agent Runtime to:
- External MCP servers (via MCP Proxy)
- Control Center system tools (system____save_data, system____send_notification,
  system____get_recipient_group)

All requests require valid agent certificate (mTLS).
All data (credentials, permissions) fetched from Control Center.
NO direct database access.
"""
import logging
import os
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.core.config import get_settings
from app.core.internal_http import internal_httpx_client
from app.core.ssl_context import get_ssl_context
from app.services.agents.tool_naming import (
    TOOL_SEPARATOR,
    is_system_tool as _is_system_tool,
    get_bare_tool_name,
)

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter(prefix="/internal/tools", tags=["Internal - Tool Routing"])

#: Decision tools are virtual (no ``mcp_tools`` row) and surface as
#: ``decision____<name>`` — same canonical prefix the MCP-protocol bridge
#: (``tool_registry_bridge``) dispatches on.
DECISION_TOOL_PREFIX = f"decision{TOOL_SEPARATOR}"

#: Semantic-bridge tools are virtual (no ``mcp_tools`` row) and surface as
#: ``semantic____<name>`` — a one-shot LLM completion executed at Control
#: Center with the agent type's configured model (same virtual-tool pattern
#: as ``decision____``).
SEMANTIC_TOOL_PREFIX = f"semantic{TOOL_SEPARATOR}"

#: Script tools are virtual (no ``mcp_tools`` row) and surface as
#: ``script____<name>``. Executing a script is AGENT-RUNTIME work (top-priority
#: rule: agents/scripts only run in AR), so CH forwards the invocation to the
#: AR script-execution endpoint — same virtual-tool pattern as
#: ``decision____``/``semantic____``, identity = the session's agent.
SCRIPT_TOOL_PREFIX = f"script{TOOL_SEPARATOR}"

# Session-level cache of user JWTs for dual-identity tool calls
# Keyed by session_id, populated by WebSocket chat on user auth
_user_jwt_by_session: dict[str, str] = {}


def cache_user_jwt(session_id: str, user_jwt: str) -> None:
    """Store user JWT for a conversation session (called by WebSocket on auth)."""
    _user_jwt_by_session[session_id] = user_jwt
    logger.debug("Cached user JWT for session %s", session_id[:8])


def get_user_jwt(session_id: str) -> str | None:
    """Retrieve cached user JWT for a conversation session."""
    return _user_jwt_by_session.get(session_id)


async def _extract_user_sub(
    user_jwt: str | None, request: Request
) -> str | None:
    """Validate a user JWT and return its ``sub`` claim (or None).

    Management tools run on the *user's* identity (the OAuth identity plane),
    so the in-app assistant must forward the authenticated user's ``sub`` to
    Control Center for per-call authorization.  OIDC tokens validate locally;
    platform-issued tokens delegate to Control Center (signature + credential
    generation) because the hub holds no database access — a CC failure is a
    rejection, never an acceptance.
    """
    if not user_jwt:
        return None
    from app.communication_hub.mcp.cc_client import (
        has_platform_account_marker,
        validate_platform_token_via_control_center,
    )
    from app.core.oidc_client import OIDCError, get_oidc_client

    if not has_platform_account_marker(user_jwt):
        try:
            claims = await get_oidc_client().validate_token(user_jwt)
        except OIDCError:
            return None
        except Exception:
            logger.warning(
                "Management tool: unexpected OIDC error resolving user sub",
                exc_info=True,
            )
            return None
        sub = claims.get("sub")
        return str(sub) if sub else None

    claims = await validate_platform_token_via_control_center(request, user_jwt)
    if claims:
        sub = claims.get("sub")
        return str(sub) if sub else None
    return None


def _allow_insecure_internal_fallback() -> bool:
    """Return True only for explicit development-mode insecure fallback opt-in."""
    environment = os.environ.get("ENVIRONMENT", "").strip().lower()
    opt_in = os.environ.get("ALLOW_INSECURE_INTERNAL_CALL_FALLBACK", "").strip().lower()
    return environment == "development" and opt_in in {"1", "true", "yes", "on"}


def _build_control_center_auth(
    request: Request,
    cc_base: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Build transport kwargs and headers for authenticated CH -> CC calls."""
    cert_manager = getattr(request.app.state, "certificate_manager", None)
    client_kwargs: dict[str, Any] = {
        "timeout": 60.0,
        "verify": get_ssl_context(),
    }
    headers: dict[str, str] = {}

    if cert_manager and cert_manager.cert_path and cert_manager.key_path:
        if cc_base.startswith("https://"):
            client_kwargs["cert"] = (str(cert_manager.cert_path), str(cert_manager.key_path))
        else:
            from pathlib import Path

            cert_content = Path(cert_manager.cert_path).read_text()
            headers["X-Client-Certificate"] = cert_content.replace("\n", "\\n")
        return client_kwargs, headers

    if _allow_insecure_internal_fallback():
        logger.warning(
            "CH tool routing using insecure internal-call fallback because "
            "ALLOW_INSECURE_INTERNAL_CALL_FALLBACK is enabled in development"
        )
        return client_kwargs, headers

    raise HTTPException(
        status_code=503,
        detail=(
            "Communication Hub service certificate is required for Control Center internal calls"
        ),
    )


class ToolCallRequest(BaseModel):
    """Request to call a tool via Communication Hub."""

    tool_name: str
    tool_args: dict[str, Any]
    session_id: str
    agent_type_id: str
    user_jwt: str | None = None  # User identity JWT for dual-identity passthrough
    conv_session_id: str | None = None  # Parent conversation session ID for conversation-context interventions
    # Script provenance tagging (G2): "script" | "llm" and originating version.
    provenance: str | None = None
    script_version: str | None = None
    # Inline verification path (CC optimize-and-verify): full python_source
    # forwarded verbatim to AR — executed there directly, no registry lookup.
    python_source: str | None = None
    # Paused conversational turn idempotency key (from the durable resume
    # record). Forwarded to CC as ``X-Turn-Idempotency-Key`` so the confirmed
    # management write commits its applied marker in the same transaction.
    # Absent outside a paused turn.
    idempotency_key: str | None = None


class ToolCallResponse(BaseModel):
    """Response from tool execution."""

    result: dict[str, Any]
    error: str | None = None


@router.post("/call", response_model=ToolCallResponse)
async def route_tool_call(
    body: ToolCallRequest,
    request: Request,
) -> ToolCallResponse:
    """Route a tool call from Agent Runtime to the appropriate destination.

    Flow:
    1. Validate agent certificate (mTLS) - extract agent identity
    2. Call Control Center to validate permissions for tool
    3. If system tool (system____*) → route to CC system tool endpoints
    4. If MCP tool → get session credentials from CC, call MCP server
    5. Return result to Agent Runtime

    Args:
        body: Tool call request with tool name, args, session ID
        request: FastAPI request (contains certificate in TLS context)

    Returns:
        Tool execution result or error

    Raises:
        HTTPException: 401 if certificate invalid, 403 if permission denied, 502 if tool call fails
    """
    # Auto-populate user_jwt from session cache if not already provided
    if not body.user_jwt and body.session_id:
        body.user_jwt = get_user_jwt(body.session_id)
        if body.user_jwt:
            logger.debug("Populated user_jwt from session cache for session %s", body.session_id[:8])
    # Paused-turn idempotency key: AR sends it as a header (and in the body for
    # compatibility). CH is transport-only here — it forwards the value it
    # received to CC and never invents one.
    if not body.idempotency_key:
        inbound_headers = getattr(request, "headers", None) or {}
        body.idempotency_key = inbound_headers.get("X-Turn-Idempotency-Key") or None
    route_type = "system" if _is_system_tool(body.tool_name) else "mcp"
    if body.tool_name.startswith(DECISION_TOOL_PREFIX):
        route_type = "decision"
    if body.tool_name.startswith(SEMANTIC_TOOL_PREFIX):
        route_type = "semantic"
    if body.tool_name.startswith(SCRIPT_TOOL_PREFIX):
        route_type = "script"
    logger.info(
        "Tool call request: tool=%s, session=%s, route_type=%s",
        body.tool_name,
        body.session_id,
        route_type,
        extra={
            "data": {
                "tool_name": body.tool_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
                "route_type": route_type,
                # Provenance audit trail (G2): script calls are distinguishable
                # from LLM agent calls; permission path is identical.
                "provenance": body.provenance or "llm",
                "script_version": body.script_version,
            }
        },
    )

    # Extract and validate certificate
    # TODO: Implement proper certificate validation using existing middleware
    # For now, check if we're in development mode
    if settings.environment != "development":
        # In production, certificate validation is required
        # This will be handled by the certificate authorization middleware
        pass

    # Decision tools MUST be checked before the system/``____`` and MCP
    # fallbacks: their canonical name parses like an MCP tool (server slug
    # ``decision``) but has no mcp_tools row, so the MCP proxy 502s with
    # "MCP tool not found".
    if route_type == "decision":
        return await _route_to_decision_tool(body, request)

    # Virtual semantic-bridge tools parse like MCP tools (server slug
    # ``semantic``) but have no mcp_tools row — check before the MCP
    # fallback, same as decision tools.
    if route_type == "semantic":
        return await _route_to_semantic_tool(body, request)

    # Virtual script tools parse like MCP tools (server slug ``script``) but
    # have no mcp_tools row — check before the MCP fallback, same as
    # decision/semantic tools. Forwarded to Agent Runtime (scripts can only
    # run there) with the session's agent identity.
    if route_type == "script":
        return await _route_to_script_tool(body, request)

    # System tools are identified by the canonical system____ prefix.
    # Also accept legacy bare names for backward compatibility (is_system_tool handles both).
    if route_type == "system":
        return await _route_to_system_tool(body, request)

    # MCP tools route to Control Center MCP proxy
    return await _route_to_mcp_tool(body, request)


async def _route_to_decision_tool(body: ToolCallRequest, request: Request) -> ToolCallResponse:
    """Route a virtual decision tool (``decision____<name>``) to Control Center.

    Mirrors the MCP-protocol bridge's ``_call_decision_tool``: the tool
    resolves strictly within the request's tenant at Control Center
    (signed tenant headers forwarded by the ``internal_httpx_client``
    egress hook; single-tenant → headerless), which decrypts the System
    One provider key and dispatches the decision engine.

    Args:
        body: Tool call request
        request: FastAPI request (for accessing app state/certificate manager)

    Returns:
        Tool execution result (``{"result": {...}}`` contract, same shape
        the AR ``CommHubToolClient.call_tool`` unwraps)

    Raises:
        HTTPException: 502 if the Control Center call fails
    """
    cc_base = settings.control_center_url or "http://localhost:8000"
    bare_name = body.tool_name[len(DECISION_TOOL_PREFIX):]

    # Accept either a bare tool name or "state"-wrapped arguments
    # (same contract the MCP bridge accepts).
    raw_state = body.tool_args.get("state") if isinstance(body.tool_args, dict) else None
    input_state = raw_state if isinstance(raw_state, dict) else dict(body.tool_args or {})

    payload: dict[str, Any] = {
        "session_id": body.session_id,
        "tool_name": bare_name,
        "input_state": input_state,
    }
    if body.conv_session_id:
        payload["conversation_session_id"] = body.conv_session_id

    endpoint = f"{cc_base}/api/v1/internal/system-tools/decision/execute"

    logger.info(
        "Routing decision tool '%s' (bare: %s) to Control Center",
        body.tool_name,
        bare_name,
        extra={
            "data": {
                "route_type": "decision",
                "tool_name": body.tool_name,
                "normalized_tool_name": bare_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
            }
        },
    )

    try:
        cc_client_kwargs, headers = _build_control_center_auth(request, cc_base)
        # Tenant headers are attached by the internal_httpx_client egress
        # hook (forwards the CC-signed set bound by ControlPlaneMiddleware;
        # single-tenant → headerless, unchanged).

        async with internal_httpx_client(**cc_client_kwargs) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()

            logger.info(
                "Decision tool '%s' completed successfully",
                body.tool_name,
                extra={
                    "data": {
                        "route_type": "decision",
                        "tool_name": body.tool_name,
                        "normalized_tool_name": bare_name,
                        "session_id": body.session_id,
                        "status_code": response.status_code,
                    }
                },
            )
            # CC wraps the structured decision result as {"result": {...}} —
            # unwrap to the same contract the MCP proxy route uses.
            return ToolCallResponse(result=result.get("result", {}))

    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        detail = exc.response.text[:200]
        error_msg = f"Control Center decision tool call failed: HTTP {status_code} - {detail}"
        logger.error(
            "%s",
            error_msg,
            extra={
                "data": {
                    "route_type": "decision",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                    "status_code": status_code,
                }
            },
        )
        if 400 <= status_code < 500:
            return ToolCallResponse(result={}, error=error_msg)
        raise HTTPException(status_code=502, detail=error_msg)
    except Exception as exc:
        error_msg = f"Decision tool call error: {exc}"
        logger.exception(
            "Decision tool call failed for %s",
            body.tool_name,
            extra={
                "data": {
                    "route_type": "decision",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                }
            },
        )
        raise HTTPException(status_code=502, detail=error_msg)


async def _route_to_semantic_tool(body: ToolCallRequest, request: Request) -> ToolCallResponse:
    """Route a virtual semantic-bridge tool (``semantic____<name>``) to Control Center.

    One-shot LLM completion: CH forwards the prompt + input payload; CC
    loads the agent type's configured model (DB access stays CC-only) and
    returns ``{"text": "<completion>"}``. Same mTLS/tenant guards as the
    decision route — signed tenant headers are attached by the
    ``internal_httpx_client`` egress hook.
    """
    cc_base = settings.control_center_url or "http://localhost:8000"
    bare_name = body.tool_name[len(SEMANTIC_TOOL_PREFIX):]

    payload: dict[str, Any] = {
        "session_id": body.session_id,
        "agent_type_id": body.agent_type_id,
        "prompt": body.tool_args.get("prompt", ""),
        "input": body.tool_args.get("input"),
    }

    endpoint = f"{cc_base}/api/v1/internal/system-tools/semantic-bridge"

    logger.info(
        "Routing semantic-bridge tool '%s' (bare: %s) to Control Center",
        body.tool_name,
        bare_name,
        extra={
            "data": {
                "route_type": "semantic",
                "tool_name": body.tool_name,
                "normalized_tool_name": bare_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
                "provenance": body.provenance or "llm",
            }
        },
    )

    try:
        cc_client_kwargs, headers = _build_control_center_auth(request, cc_base)

        async with internal_httpx_client(**cc_client_kwargs) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()

            logger.info(
                "Semantic-bridge tool '%s' completed successfully",
                body.tool_name,
                extra={
                    "data": {
                        "route_type": "semantic",
                        "tool_name": body.tool_name,
                        "normalized_tool_name": bare_name,
                        "session_id": body.session_id,
                        "status_code": response.status_code,
                    }
                },
            )
            # CC returns {"text": "<completion>"} — forward it as the tool
            # result (the AR runner stores it under the step's output key).
            return ToolCallResponse(result=result)

    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        detail = exc.response.text[:200]
        error_msg = f"Control Center semantic-bridge call failed: HTTP {status_code} - {detail}"
        logger.error(
            "%s",
            error_msg,
            extra={
                "data": {
                    "route_type": "semantic",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                    "status_code": status_code,
                }
            },
        )
        if 400 <= status_code < 500:
            return ToolCallResponse(result={}, error=error_msg)
        raise HTTPException(status_code=502, detail=error_msg)
    except Exception as exc:
        error_msg = f"Semantic-bridge tool call error: {exc}"
        logger.exception(
            "Semantic-bridge tool call failed for %s",
            body.tool_name,
            extra={
                "data": {
                    "route_type": "semantic",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                }
            },
        )
        raise HTTPException(status_code=502, detail=error_msg)


async def _route_to_script_tool(body: ToolCallRequest, request: Request) -> ToolCallResponse:
    """Route a virtual script tool (``script____<name>``) to Agent Runtime.

    Sandboxed scripts execute ONLY in Agent Runtime (top-priority rule), so
    CH forwards the invocation to the AR script-execution endpoint using the
    CH service certificate (same auth as execute/terminate forwarding). AR
    executes the script with the SESSION'S AGENT identity: the tool calls the
    script makes use the same mTLS session-bound client and per-call token
    injection as the agent's own tool calls (identity parity, SEC1).
    """
    ar_base = settings.agent_runtime_url or "http://localhost:8001"
    payload: dict[str, Any] = {
        "tool_name": body.tool_name,
        "tool_args": body.tool_args,
        "session_id": body.session_id,
        "agent_type_id": body.agent_type_id,
        "provenance": "llm",
    }
    if body.conv_session_id:
        payload["conv_session_id"] = body.conv_session_id
    if body.python_source:
        payload["python_source"] = body.python_source

    logger.info(
        "Routing script tool '%s' to Agent Runtime",
        body.tool_name,
        extra={
            "data": {
                "route_type": "script",
                "tool_name": body.tool_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
            }
        },
    )

    try:
        result = await _post_ar_script_execute(ar_base, payload, request)
    except HTTPException:
        raise
    if result.get("error"):
        return ToolCallResponse(result={}, error=str(result["error"]))
    return ToolCallResponse(result=result.get("result", {}))


def _build_ar_script_transport(
    ar_base: str, request: Request
) -> tuple[dict[str, Any], dict[str, str]]:
    """Build transport kwargs + headers for the CH → AR script-forwarding hop.

    The Communication Hub presents ITS OWN service certificate (mTLS in
    production, ``X-Client-Certificate`` header fallback over development
    HTTP) — the same identity used for execute/terminate forwarding. Raises
    HTTP 503 when the CH certificate is not loaded.
    """
    cert_manager = getattr(request.app.state, "certificate_manager", None)
    client_kwargs: dict[str, Any] = {"timeout": 120.0, "verify": get_ssl_context()}
    headers: dict[str, str] = {}
    if cert_manager and cert_manager.cert_path and cert_manager.key_path:
        if ar_base.startswith("https://"):
            client_kwargs["cert"] = (str(cert_manager.cert_path), str(cert_manager.key_path))
        else:
            from pathlib import Path

            headers["X-Client-Certificate"] = (
                Path(cert_manager.cert_path).read_text().replace("\n", "\\n")
            )
        return client_kwargs, headers
    raise HTTPException(
        status_code=503,
        detail="Communication Hub service certificate is required to execute script tools",
    )


async def _post_ar_script_execute(
    ar_base: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    """POST a script execution payload to AR ``/internal/script-tools/execute``.

    Shared by the ``script____<name>`` tool route (``_route_to_script_tool``)
    and the CC verification forwarding endpoint (``script_forwarding.py``):
    BOTH hops into Agent Runtime use the CH service certificate. Returns the
    parsed AR contract dict (``{"result": ..., "error": str | None}``) — AR's
    structured ``error`` is passed through (never raised); transport/HTTP
    failures raise ``HTTPException(502)``.
    """
    endpoint = f"{ar_base}/internal/script-tools/execute"
    client_kwargs, headers = _build_ar_script_transport(ar_base, request)

    try:
        async with internal_httpx_client(**client_kwargs) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        error_msg = (
            f"Agent Runtime script execution failed: HTTP {exc.response.status_code} "
            f"- {exc.response.text[:200]}"
        )
        logger.error("%s", error_msg)
        if 400 <= exc.response.status_code < 500:
            return {"result": {}, "error": error_msg}
        raise HTTPException(status_code=502, detail=error_msg)
    except HTTPException:
        raise
    except Exception as exc:
        error_msg = f"Script tool call error: {exc}"
        logger.exception("Script tool call failed for %s", payload.get("tool_name"))
        raise HTTPException(status_code=502, detail=error_msg)


async def _route_to_system_tool(body: ToolCallRequest, request: Request) -> ToolCallResponse:
    """Route system tool call to Control Center internal endpoints.

    Accepts canonical ``system____*`` names, legacy bare names, and old
    ``system/*`` display names.

    Args:
        body: Tool call request

    Returns:
        Tool execution result

    Raises:
        HTTPException: If Control Center call fails
    """
    # Resolve to bare handler name (e.g. "save_data")
    try:
        bare_name = get_bare_tool_name(body.tool_name)
    except ValueError:
        # Fallback for legacy bare names that get_bare_tool_name can't parse
        bare_name = body.tool_name.split("/")[-1] if "/" in body.tool_name else body.tool_name

    logger.info(
        "Routing system tool '%s' (bare: %s) to Control Center",
        body.tool_name,
        bare_name,
        extra={
            "data": {
                "route_type": "system",
                "tool_name": body.tool_name,
                "normalized_tool_name": bare_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
            }
        },
    )

    # Map bare tool name to Control Center endpoint — derived from SystemToolRegistry.
    # Do NOT add new entries here; register new system tools in system_tool_registry.py.
    cc_base = settings.control_center_url or "http://localhost:8000"
    from app.services.agents.system_tool_registry import SystemToolRegistry
    endpoint_map = SystemToolRegistry.get_cc_endpoint_map(cc_base)

    endpoint = endpoint_map.get(bare_name)
    if not endpoint:
        logger.error("Unknown system tool: %s (bare: %s)", body.tool_name, bare_name)
        return ToolCallResponse(result={}, error=f"Unknown system tool: {body.tool_name}")

    logger.info(
        "System tool endpoint resolved: tool=%s endpoint=%s",
        bare_name,
        endpoint,
        extra={
            "data": {
                "route_type": "system",
                "normalized_tool_name": bare_name,
                "control_center_endpoint": endpoint,
            }
        },
    )

    # Validate required args locally so callers get actionable errors without
    # cross-service retries and masked 502 statuses.
    if bare_name == "send_notification":
        if not body.tool_args.get("group_slug") or not body.tool_args.get("body"):
            return ToolCallResponse(
                result={},
                error="Invalid send_notification args: group_slug and body are required",
            )
    if bare_name == "get_recipient_group":
        if not body.tool_args.get("group_slug"):
            return ToolCallResponse(
                result={},
                error="Invalid get_recipient_group args: group_slug is required",
            )

    # Call Control Center with mTLS certificate
    payload: dict[str, Any] = {
        "session_id": body.session_id,
        "agent_type_id": body.agent_type_id,
        "tool_args": body.tool_args,
    }
    if body.conv_session_id:
        payload["conversation_session_id"] = body.conv_session_id

    # Management tools (Control Center Assistant) run on the user's OAuth
    # identity: forward the authenticated user's ``sub`` so Control Center can
    # re-authorize against the user's own permission scope (no elevation).
    from app.services.agents.system_tool_registry import SystemToolRegistry

    if SystemToolRegistry.is_management_tool(bare_name) or (
        bare_name in SystemToolRegistry.get_meta_tool_names()
    ):
        user_sub = await _extract_user_sub(
            body.user_jwt or get_user_jwt(body.conv_session_id) or get_user_jwt(body.session_id),
            request,
        )
        if not user_sub:
            return ToolCallResponse(
                result={},
                error=(
                    "Management operations require an authenticated user context. "
                    "Please re-open the assistant conversation."
                ),
            )
        payload["user_sub"] = user_sub

    try:
        cc_client_kwargs, headers = _build_control_center_auth(request, cc_base)
        # Tenant headers are attached by the internal_httpx_client egress
        # hook (forwards the CC-signed set bound by ControlPlaneMiddleware;
        # single-tenant → headerless, unchanged).
        if body.idempotency_key:
            # Paused-turn key: lets CC commit the applied marker with the
            # confirmed write (exactly-once management dispatch). Never signed
            # here — CH only forwards what AR supplied.
            headers["X-Turn-Idempotency-Key"] = body.idempotency_key

        async with internal_httpx_client(**cc_client_kwargs) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()

            logger.info(
                "System tool '%s' completed successfully",
                body.tool_name,
                extra={
                    "data": {
                        "route_type": "system",
                        "tool_name": body.tool_name,
                        "normalized_tool_name": bare_name,
                        "session_id": body.session_id,
                        "status_code": response.status_code,
                    }
                },
            )
            return ToolCallResponse(result=result)

    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        detail = exc.response.text[:200]
        error_msg = f"Control Center system tool call failed: HTTP {status_code} - {detail}"
        logger.error(
            "%s",
            error_msg,
            extra={
                "data": {
                    "route_type": "system",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                    "status_code": status_code,
                }
            },
        )
        if 400 <= status_code < 500:
            return ToolCallResponse(result={}, error=error_msg)
        raise HTTPException(status_code=502, detail=error_msg)
    except Exception as exc:
        error_msg = f"System tool call error: {exc}"
        logger.exception(
            "System tool call failed for %s",
            body.tool_name,
            extra={
                "data": {
                    "route_type": "system",
                    "tool_name": body.tool_name,
                    "normalized_tool_name": bare_name,
                    "session_id": body.session_id,
                }
            },
        )
        raise HTTPException(status_code=502, detail=error_msg)


async def _route_to_mcp_tool(body: ToolCallRequest, request: Request) -> ToolCallResponse:
    """Route MCP tool call to Control Center MCP proxy endpoint.

    Delegates to Control Center /internal/mcp/proxy-tool which uses
    McpProxyEngine (handles session resolution, OAuth refresh,
    Mcp-Session-Id header, and JSON-RPC protocol).

    Args:
        body: Tool call request
        request: FastAPI request (for accessing app state/certificate manager)

    Returns:
        Tool execution result

    Raises:
        HTTPException: If proxy call fails
    """
    logger.info(
        "Routing MCP tool '%s' to Control Center proxy",
        body.tool_name,
        extra={
            "data": {
                "route_type": "mcp",
                "tool_name": body.tool_name,
                "session_id": body.session_id,
                "agent_type_id": body.agent_type_id,
            }
        },
    )

    cc_base = settings.control_center_url or "http://localhost:8000"
    proxy_endpoint = f"{cc_base}/api/v1/internal/mcp/proxy-tool"

    payload = {
        "tool_name": body.tool_name,
        "tool_args": body.tool_args,
        "agent_type_id": body.agent_type_id,
        "agent_session_id": body.session_id,
        "user_jwt": body.user_jwt,
    }

    try:
        cc_client_kwargs, headers = _build_control_center_auth(request, cc_base)
        # Tenant headers are attached by the internal_httpx_client egress
        # hook (forwards the CC-signed set bound by ControlPlaneMiddleware;
        # single-tenant → headerless, unchanged).

        async with internal_httpx_client(**cc_client_kwargs) as client:
            response = await client.post(proxy_endpoint, json=payload, headers=headers)
            response.raise_for_status()
            result = response.json()

        logger.info(
            "MCP tool '%s' completed via Control Center proxy",
            body.tool_name,
            extra={
                "data": {
                    "route_type": "mcp",
                    "tool_name": body.tool_name,
                    "session_id": body.session_id,
                    "status_code": response.status_code,
                }
            },
        )
        return ToolCallResponse(result=result.get("result", {}))

    except httpx.HTTPStatusError as exc:
        cc_detail = ""
        try:
            cc_body = exc.response.json()
            cc_detail = cc_body.get("detail", "")
        except Exception:
            cc_detail = exc.response.text[:200]
        error_msg = f"Control Center MCP proxy call failed: HTTP {exc.response.status_code}"
        if cc_detail:
            error_msg = cc_detail
        logger.error(
            "%s - %s",
            error_msg,
            exc.response.text[:200],
            extra={
                "data": {
                    "route_type": "mcp",
                    "tool_name": body.tool_name,
                    "session_id": body.session_id,
                    "status_code": exc.response.status_code,
                }
            },
        )
        raise HTTPException(status_code=502, detail=error_msg)
    except Exception as exc:
        error_msg = f"MCP proxy call error: {exc}"
        logger.exception(
            "MCP proxy call failed for %s",
            body.tool_name,
            extra={
                "data": {
                    "route_type": "mcp",
                    "tool_name": body.tool_name,
                    "session_id": body.session_id,
                }
            },
        )
        raise HTTPException(status_code=502, detail=error_msg)
