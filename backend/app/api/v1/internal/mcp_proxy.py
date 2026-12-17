"""Internal MCP tool proxy endpoint — called by Communication Hub.

All endpoints require a service certificate (via ``require_service_certificate``).

Routes (all under /internal/mcp):
  POST /proxy-tool  — dispatch a tool call through ToolDispatchService
                      (kind=mcp → McpProxyEngine; kind=api → RestExecutor)

The request/response contract is unchanged from the MCP-only proxy:
``McpProxyRequest`` / ``McpProxyResponse``, 404/422/502 mappings, service
certificate + signed internal tenant headers.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.db.session import DbSession
from app.services.mcp.tool_dispatch import (
    ToolDispatchError,
    ToolDispatchService,
)

logger = logging.getLogger(__name__)

InternalMcpProxyRouter = APIRouter(
    prefix="/internal/mcp",
    tags=["internal"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)


class McpProxyRequest(BaseModel):
    """Request to proxy an MCP / API-integration tool call."""

    tool_name: str  # Canonical "server____tool" (legacy "server/tool" also accepted)
    tool_args: dict[str, Any]
    agent_type_id: str | None = None  # Agent type ID (internal Agent Runtime path)
    agent_role_id: str | None = None  # Agent role ID (external API-key MCP path)
    agent_identity_id: str | None = None  # Agent identity ID (external API-key MCP path)
    agent_session_id: str | None = None  # Agent session ID (for logging only)
    agent_jwt: str | None = None  # Optional JWT for passthrough sessions
    user_jwt: str | None = None  # Optional user identity JWT for dual-identity passthrough


class McpProxyResponse(BaseModel):
    """Response from proxied tool call."""

    result: dict[str, Any]


@InternalMcpProxyRouter.post(
    "/proxy-tool",
    response_model=McpProxyResponse,
    dependencies=[Depends(require_service_certificate)],
)
async def proxy_mcp_tool(
    body: McpProxyRequest,
    db: DbSession,
) -> McpProxyResponse:
    """Dispatch a tool call by the owning tool server's kind.

    The shared pre-execution path (canonical name resolution, tenant scoping,
    callable gating, input validation, role/identity/session resolution) is
    owned by :class:`ToolDispatchService`; MCP calls keep the unchanged
    ``McpProxyEngine`` path and API-integration tools execute through the
    Control Center ``RestExecutor``.
    """
    logger.info(
        "MCP proxy request: tool=%s agent_type=%s session=%s",
        body.tool_name,
        body.agent_type_id,
        body.agent_session_id,
    )
    try:
        tool_result = await ToolDispatchService().execute_tool(
            tool_name=body.tool_name,
            tool_args=body.tool_args,
            db=db,
            agent_type_id=body.agent_type_id,
            agent_role_id=body.agent_role_id,
            agent_identity_id=body.agent_identity_id,
            agent_session_id=body.agent_session_id,
            agent_jwt=body.agent_jwt,
            user_jwt=body.user_jwt,
        )
    except ToolDispatchError as exc:
        logger.error(
            "MCP proxy error for %s: %s", body.tool_name, exc.message
        )
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message
        ) from exc
    logger.info("MCP proxy completed: tool=%s", body.tool_name)
    return McpProxyResponse(result=tool_result)
