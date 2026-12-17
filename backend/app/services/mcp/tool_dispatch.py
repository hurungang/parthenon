"""Shared tool dispatch service — kind-based execution for MCP and API tools.

Owns the shared pre-execution path used by the internal MCP proxy and the tool
test endpoint:

- canonical tool-name resolution with tenant-scoped lookup;
- callable-tool gating (``is_active``; for API tools also active server,
  active operation link and exposed operation — inactive/draft/disabled tools
  resolve no callable tool, fail closed);
- input validation via :func:`validate_mcp_tool_input`;
- role/identity resolution (agent type → role) and session resolution;
- dispatch by owning tool server ``kind``:
  ``mcp`` → :class:`McpProxyEngine` (OAuth/passthrough unchanged),
  ``api`` → :class:`RestExecutor` (active version base URL + integration
  session).
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.agents import (
    AgentIdentity,
    AgentRole,
    AgentRoleMcpSession,
    AgentType,
)
from app.db.models.mcp_hub import (
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.services.agents.tool_naming import build_tool_name, parse_tool_name
from app.services.validation.mcp_input_validator import validate_mcp_tool_input

logger = logging.getLogger(__name__)


class ToolDispatchError(Exception):
    """Structured pre-execution dispatch failure."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "tool_dispatch_error",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class ToolNotFoundError(ToolDispatchError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404, code="tool_not_found")


class ToolInputValidationError(ToolDispatchError):
    """Input validation failure (HTTP 422 with the model-readable detail)."""

    def __init__(self, tool_name: str, problems: list[str]) -> None:
        self.problems = problems
        self.detail = (
            f"Input validation failed for tool '{tool_name}': "
            + "; ".join(problems)
            + ". Correct the arguments and retry."
        )
        super().__init__(self.detail, status_code=422, code="input_validation_failed")


class ToolExecutionError(ToolDispatchError):
    """Execution failure (HTTP 502 by default)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        code: str = "tool_execution_failed",
    ) -> None:
        super().__init__(message, status_code=status_code, code=code)


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _server_kind(server: Any) -> str:
    kind = getattr(server, "kind", McpServerKind.mcp)
    value = _enum_value(kind)
    if isinstance(value, str) and value in ("api", "mcp"):
        return value
    return "mcp"


class ToolDispatchService:
    """Shared pre-execution + kind-based dispatch."""

    async def execute_tool(
        self,
        *,
        tool_name: str,
        tool_args: dict[str, Any],
        db: AsyncSession,
        agent_type_id: str | None = None,
        agent_role_id: str | None = None,
        agent_identity_id: str | None = None,
        agent_session_id: str | None = None,
        agent_jwt: str | None = None,
        user_jwt: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        tool = await self._resolve_tool(db, tool_name)
        server = tool.server
        kind = _server_kind(server)
        is_api = kind == "api"

        if is_api:
            if (
                server.status != McpServerStatus.active
                or tool.api_operation_id is None
            ):
                # Draft/inactive integrations and unprojected/absent operations
                # resolve no callable tool (fail closed).
                raise ToolNotFoundError(f"MCP tool not found: {tool_name}")
            operation = getattr(tool, "api_operation", None)
            if operation is not None and not operation.is_selected:
                raise ToolNotFoundError(f"MCP tool not found: {tool_name}")

        problems = validate_mcp_tool_input(
            tool_name, tool_args, tool.input_schema
        )
        if problems:
            logger.warning(
                "MCP tool input rejected: tool=%s problems=%s",
                tool_name,
                problems,
            )
            raise ToolInputValidationError(tool_name, problems)

        role_id, identity_id = await self._resolve_actor(
            db,
            is_api=is_api,
            agent_type_id=agent_type_id,
            agent_role_id=agent_role_id,
            agent_identity_id=agent_identity_id,
            explicit_session_id=session_id,
        )

        if is_api:
            return await self._execute_api_tool(
                tool=tool,
                server=server,
                tool_name=tool_name,
                tool_args=tool_args,
                db=db,
                role_id=role_id,
                identity_id=identity_id,
                session_id=session_id,
            )
        return await self._execute_mcp_tool(
            tool=tool,
            server=server,
            tool_name=tool_name,
            tool_args=tool_args,
            db=db,
            role_id=role_id,
            identity_id=identity_id,
            session_id=session_id,
            agent_jwt=agent_jwt,
            user_jwt=user_jwt,
        )

    # ── Pre-execution ─────────────────────────────────────────────────────

    async def _resolve_tool(
        self, db: AsyncSession, tool_name: str
    ) -> McpTool:
        tool_name_candidates = [tool_name]
        try:
            server_slug, bare_tool_name = parse_tool_name(tool_name)
            canonical_name = build_tool_name(server_slug, bare_tool_name)
            legacy_name = f"{server_slug}/{bare_tool_name}"
            tool_name_candidates = [canonical_name, legacy_name]
        except ValueError:
            pass

        # Parent-scoped table: the McpServer join lets the choke point
        # constrain tool resolution to the signed tenant context.
        result = await db.execute(
            select(McpTool)
            .join(McpServer, McpServer.id == McpTool.server_id)
            .where(
                McpTool.name.in_(tool_name_candidates),
                McpTool.is_active.is_(True),
            )
            .options(
                selectinload(McpTool.server),
                selectinload(McpTool.api_operation),
            )
        )
        tool = result.scalar_one_or_none()
        if not tool:
            logger.error("MCP tool not found: %s", tool_name)
            raise ToolNotFoundError(f"MCP tool not found: {tool_name}")
        return tool

    async def _resolve_actor(
        self,
        db: AsyncSession,
        *,
        is_api: bool,
        agent_type_id: str | None,
        agent_role_id: str | None,
        agent_identity_id: str | None,
        explicit_session_id: str | None,
    ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
        role_id: uuid.UUID | None = None
        identity_id: uuid.UUID | None = None
        if agent_role_id:
            try:
                role_id = uuid.UUID(agent_role_id)
            except (ValueError, TypeError) as exc:
                raise ToolDispatchError(
                    "agent_role_id must be a valid UUID.",
                    status_code=400,
                ) from exc
        elif agent_type_id:
            try:
                agent_type_uuid = uuid.UUID(agent_type_id)
            except (ValueError, TypeError) as exc:
                raise ToolDispatchError(
                    "agent_type_id must be a valid UUID.",
                    status_code=400,
                ) from exc
            agent_type = await db.get(AgentType, agent_type_uuid)
            if not agent_type:
                logger.error(
                    "Agent type %s not found or has no role", agent_type_id
                )
                raise ToolDispatchError(
                    f"Agent type {agent_type_id} not found or has no role",
                    status_code=404,
                )
            if not agent_type.role_id and not is_api:
                logger.error(
                    "Agent type %s not found or has no role", agent_type_id
                )
                raise ToolDispatchError(
                    f"Agent type {agent_type_id} not found or has no role",
                    status_code=404,
                )
            role_id = agent_type.role_id
            identity_id = agent_type.identity_id
        elif not is_api and not explicit_session_id:
            raise ToolDispatchError(
                "agent_role_id or agent_type_id is required",
                status_code=400,
            )

        if agent_identity_id:
            try:
                identity_id = uuid.UUID(agent_identity_id)
            except (ValueError, TypeError) as exc:
                raise ToolDispatchError(
                    "agent_identity_id must be a valid UUID.",
                    status_code=400,
                ) from exc
        return role_id, identity_id

    # ── MCP dispatch (unchanged engine path) ──────────────────────────────

    async def _execute_mcp_tool(
        self,
        *,
        tool: McpTool,
        server: McpServer,
        tool_name: str,
        tool_args: dict[str, Any],
        db: AsyncSession,
        role_id: uuid.UUID | None,
        identity_id: uuid.UUID | None,
        session_id: str | None,
        agent_jwt: str | None,
        user_jwt: str | None,
    ) -> dict[str, Any]:
        from app.services.mcp.proxy import McpProxyEngine, McpProxyError

        mcp_session: McpSession | None = None
        if session_id:
            try:
                session_uuid = uuid.UUID(str(session_id))
            except (ValueError, TypeError) as exc:
                raise ToolExecutionError(
                    "Session not found.", status_code=404
                ) from exc
            result = await db.execute(
                select(McpSession)
                .join(McpServer, McpServer.id == McpSession.server_id)
                .where(
                    McpSession.id == session_uuid,
                    McpSession.server_id == tool.server_id,
                    McpSession.is_active.is_(True),
                )
            )
            mcp_session = result.scalar_one_or_none()
            if mcp_session is None:
                raise ToolExecutionError(
                    f"No active session found for server {tool.server_id}"
                )
        else:
            # Resolve MCP session for this tool's server from role assignments.
            mcp_session_result = await db.execute(
                select(McpSession)
                .join(
                    AgentRoleMcpSession,
                    AgentRoleMcpSession.mcp_session_id == McpSession.id,
                )
                .join(AgentRole, AgentRole.id == AgentRoleMcpSession.role_id)
                .join(McpServer, McpServer.id == McpSession.server_id)
                .where(
                    AgentRoleMcpSession.role_id == role_id,
                    McpSession.server_id == tool.server_id,
                    McpSession.is_active.is_(True),
                )
            )
            mcp_session = mcp_session_result.scalar_one_or_none()
            if not mcp_session:
                logger.error(
                    "No MCP session found for role %s and server %s (tool: %s)",
                    role_id,
                    tool.server_id,
                    tool_name,
                )
                raise ToolExecutionError(
                    f"No MCP session assigned to role for server {server.name}. "
                    f"Please assign an MCP session to the role."
                )

        if (
            mcp_session.auth_type == McpSessionAuthType.passthrough
            and not agent_jwt
        ):
            logger.info("Passthrough session detected, resolving agent JWT...")
            if identity_id:
                agent_jwt = await self._resolve_passthrough_jwt(
                    db, identity_id
                )
            if not agent_jwt:
                # Preserve the engine's passthrough error semantics.
                pass

        try:
            engine = McpProxyEngine()
            return await engine.call_tool(
                tool=tool,
                tool_input=tool_args,
                db=db,
                session_id=str(mcp_session.id),
                agent_jwt=agent_jwt,
                user_jwt=user_jwt,
            )
        except McpProxyError as exc:
            logger.error("MCP proxy error for %s: %s", tool_name, exc)
            raise ToolExecutionError(str(exc)) from exc

    async def _resolve_passthrough_jwt(
        self, db: AsyncSession, identity_id: uuid.UUID
    ) -> str | None:
        """Resolve + decrypt the agent identity JWT for passthrough testing/calls."""
        from app.core.credential_vault import get_vault
        from app.core.secret_registry import build_secret_context
        from app.services.token_refresh import (
            check_token_expiration,
            refresh_oauth_token,
        )

        identity_result = await db.execute(
            select(AgentIdentity).where(AgentIdentity.id == identity_id)
        )
        identity = identity_result.scalar_one_or_none()
        if identity is None or not identity.access_token:
            return None
        try:
            token_expiring = await check_token_expiration(identity.id, db)
            if token_expiring:
                await refresh_oauth_token(identity.id, db)
                await db.commit()
                await db.refresh(identity)
            vault = get_vault()
            return await vault.decrypt_scoped(
                identity.access_token,
                build_secret_context(
                    "agent_identities",
                    "access_token",
                    identity.id,
                    identity.tenant_id,
                ),
                db,
            )
        except Exception as exc:  # noqa: BLE001 — preserve proxy 502 semantics
            logger.error(
                "Failed to resolve agent JWT for identity %s: %s",
                identity.id,
                type(exc).__name__,
            )
            raise ToolExecutionError(
                "Passthrough authentication failed: Unable to refresh expired token. "
                "Please re-authenticate the agent identity."
            ) from exc

    # ── API dispatch (REST executor) ──────────────────────────────────────

    async def _execute_api_tool(
        self,
        *,
        tool: McpTool,
        server: McpServer,
        tool_name: str,
        tool_args: dict[str, Any],
        db: AsyncSession,
        role_id: uuid.UUID | None,
        identity_id: uuid.UUID | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        from app.services.api_integration.rest_executor import (
            RestExecutor,
            RestExecutorError,
            resolve_integration_session,
        )

        try:
            session = await resolve_integration_session(
                db,
                server.id,
                role_id=role_id,
                identity_id=identity_id,
                session_id=session_id,
            )
        except RestExecutorError as exc:
            logger.error(
                "API tool session resolution failed for %s: %s",
                tool_name,
                exc.code,
            )
            raise ToolExecutionError(
                exc.message,
                status_code=exc.http_status,
                code=exc.code,
            ) from exc
        try:
            return await RestExecutor().execute(
                tool=tool,
                tool_input=tool_args,
                db=db,
                resolved_session=session,
            )
        except RestExecutorError as exc:
            logger.error(
                "API tool execution failed for %s: %s", tool_name, exc.code
            )
            raise ToolExecutionError(
                exc.message,
                status_code=exc.http_status,
                code=exc.code,
            ) from exc
