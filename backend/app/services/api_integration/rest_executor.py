"""Control Center REST executor for API-integration projected tools.

Runs only inside Control Center (the sole holder of the credential vault key):
resolves the tool's active operation + owning integration's active version,
uses the **active version's ``base_url`` snapshot** as the authoritative call
target (never the shared tool server's display mirror), resolves the
integration-level session, decrypts credentials at call time, applies the
auth scheme, performs the HTTP call with a bounded timeout and maps the
result/errors to the standard tool result contract.

Credential values never appear in results, errors or logs.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import urllib.parse
import uuid
from typing import Any

import httpx
from sqlalchemy import inspect as sa_inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.ssl_context import get_ssl_context
from app.db.models.agents import AgentRole, AgentRoleMcpSession
from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiOperationSyncStatus,
)
from app.db.models.mcp_hub import (
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.services.api_integration.openapi_importer import ROUTING_METADATA_KEY
from app.services.api_integration.sessions import (
    API_SESSION_AUTH_TYPES,
    coerce_api_auth_type,
    session_is_usable,
    validate_credentials_for_auth,
)
from app.services.mcp.oauth_secret import decrypt_session_credentials

logger = logging.getLogger(__name__)

#: Bounded default timeout (seconds) for outbound API calls.
_DEFAULT_TIMEOUT_SECONDS = 30.0
_MAX_TIMEOUT_SECONDS = 120.0


class RestExecutorError(Exception):
    """Structured REST execution failure."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "rest_execution_error",
        http_status: int = 502,
        remote_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.remote_status = remote_status

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "remote_status": self.remote_status,
        }


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _timeout_seconds() -> float:
    raw = os.getenv("API_INTEGRATION_TIMEOUT_SECONDS", "")
    try:
        value = float(raw) if raw else _DEFAULT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        value = _DEFAULT_TIMEOUT_SECONDS
    return max(1.0, min(value, _MAX_TIMEOUT_SECONDS))


def _scalar_to_str(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), default=str)
    return str(value)


def _param_values(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [_scalar_to_str(item) for item in value]
    return [_scalar_to_str(value)]


# ── Session resolution ───────────────────────────────────────────────────────


async def resolve_integration_session(
    db: AsyncSession,
    server_id: uuid.UUID,
    *,
    role_id: uuid.UUID | None = None,
    identity_id: uuid.UUID | None = None,
    session_id: uuid.UUID | str | None = None,
) -> McpSession:
    """Resolve the integration-level session for an API tool call.

    Order: explicit session id → role-bound session (``AgentRoleMcpSession``)
    → identity-bound session → default session → sole active session.
    """
    if session_id is not None:
        parsed = session_id
        if not isinstance(parsed, uuid.UUID):
            try:
                parsed = uuid.UUID(str(session_id))
            except (ValueError, TypeError) as exc:
                raise RestExecutorError(
                    "Session not found.", code="session_not_found"
                ) from exc
        result = await db.execute(
            select(McpSession)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .where(
                McpSession.id == parsed,
                McpSession.server_id == server_id,
                McpSession.is_active.is_(True),
            )
        )
        session = result.scalar_one_or_none()
        if session is None:
            raise RestExecutorError(
                "No active session found for this API integration.",
                code="session_not_found",
            )
        return session

    if role_id is not None:
        result = await db.execute(
            select(McpSession)
            .join(
                AgentRoleMcpSession,
                AgentRoleMcpSession.mcp_session_id == McpSession.id,
            )
            .join(AgentRole, AgentRole.id == AgentRoleMcpSession.role_id)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .where(
                AgentRoleMcpSession.role_id == role_id,
                McpSession.server_id == server_id,
                McpSession.is_active.is_(True),
            )
        )
        session = result.scalar_one_or_none()
        if session is not None:
            return session

    active_result = await db.execute(
        select(McpSession)
        .join(McpServer, McpServer.id == McpSession.server_id)
        .where(
            McpSession.server_id == server_id,
            McpSession.is_active.is_(True),
        )
        .order_by(McpSession.is_default.desc(), McpSession.name, McpSession.id)
    )
    active_sessions = list(active_result.scalars().all())
    if not active_sessions:
        raise RestExecutorError(
            "No active session found for this API integration.",
            code="session_not_found",
        )

    if identity_id is not None:
        identity_text = str(identity_id)
        for candidate in active_sessions:
            if candidate.identity_subject == identity_text:
                return candidate
            binding = candidate.identity_binding
            if isinstance(binding, dict):
                bound = (
                    binding.get("agent_identity_id")
                    or binding.get("identity_id")
                    or binding.get("id")
                )
                if bound is not None and str(bound) == identity_text:
                    return candidate

    defaults = [s for s in active_sessions if s.is_default]
    if defaults:
        return defaults[0]
    if len(active_sessions) == 1:
        return active_sessions[0]
    raise RestExecutorError(
        "No default session configured for this API integration. "
        "Designate a default session.",
        code="session_not_found",
    )


class RestExecutor:
    """Executes an API-integration projected tool with outbound REST calls."""

    async def execute(
        self,
        tool: McpTool,
        tool_input: dict[str, Any],
        db: AsyncSession,
        *,
        session_id: str | None = None,
        role_id: uuid.UUID | None = None,
        identity_id: uuid.UUID | None = None,
        resolved_session: McpSession | None = None,
        agent_jwt: str | None = None,  # accepted for interface parity; unused
        user_jwt: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(tool_input, dict):
            tool_input = {}

        # 1. Resolve the active operation + owning integration's active version.
        operation = await self._resolve_operation(db, tool)
        server = await self._resolve_server(db, tool)
        if _enum_value(server.kind) != McpServerKind.api.value:
            raise RestExecutorError(
                "Tool is not an API integration operation.",
                code="not_api_tool",
                http_status=404,
            )
        if server.status != McpServerStatus.active:
            raise RestExecutorError(
                "The API integration is not active.",
                code="integration_inactive",
                http_status=404,
            )
        if not tool.is_active:
            raise RestExecutorError(
                "The API operation is not currently exposed.",
                code="operation_unavailable",
                http_status=404,
            )
        if not operation.is_selected:
            raise RestExecutorError(
                "The API operation is not currently exposed.",
                code="operation_unavailable",
                http_status=404,
            )

        profile = (
            await db.execute(
                select(ApiIntegrationProfile).where(
                    ApiIntegrationProfile.tool_server_id == server.id
                )
            )
        ).scalar_one_or_none()
        if profile is None or profile.active_version_id is None:
            raise RestExecutorError(
                "The API integration has no active version.",
                code="no_active_version",
            )
        active_version = await db.get(
            ApiIntegrationVersion, profile.active_version_id
        )
        if active_version is None:
            raise RestExecutorError(
                "The API integration has no active version.",
                code="no_active_version",
            )
        if operation.api_integration_version_id != active_version.id:
            raise RestExecutorError(
                "The tool's operation does not belong to the active version.",
                code="operation_version_mismatch",
            )

        # Authoritative call target: the ACTIVE VERSION's base_url snapshot.
        base_url = str(active_version.base_url or "").strip()
        if not base_url:
            raise RestExecutorError(
                "The active version has no base_url.",
                code="missing_base_url",
            )

        return await self._invoke_with_session(
            server=server,
            operation=operation,
            base_url=base_url,
            tool_name=tool.name,
            tool_input=tool_input,
            db=db,
            session_id=session_id,
            role_id=role_id,
            identity_id=identity_id,
            resolved_session=resolved_session,
        )

    async def execute_operation(
        self,
        *,
        operation: ApiOperation,
        version: ApiIntegrationVersion,
        server: McpServer,
        tool_input: dict[str, Any],
        db: AsyncSession,
        session_id: str | None = None,
        role_id: uuid.UUID | None = None,
        identity_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Execute a specific version operation for the "Test tool" workflow.

        Unlike :meth:`execute`, this does not require the integration to be
        active or the operation to be exposed — administrators can try a draft
        or historical version's operation against its own snapshot ``base_url``
        using the integration's shared sessions to confirm configuration.
        """
        if not isinstance(tool_input, dict):
            tool_input = {}
        if _enum_value(server.kind) != McpServerKind.api.value:
            raise RestExecutorError(
                "Tool is not an API integration operation.",
                code="not_api_tool",
                http_status=404,
            )
        if operation.api_integration_version_id != version.id:
            raise RestExecutorError(
                "The operation does not belong to the selected version.",
                code="operation_version_mismatch",
                http_status=404,
            )
        base_url = str(version.base_url or "").strip()
        if not base_url:
            raise RestExecutorError(
                "The selected version has no base_url.",
                code="missing_base_url",
            )
        return await self._invoke_with_session(
            server=server,
            operation=operation,
            base_url=base_url,
            tool_name=operation.tool_name,
            tool_input=tool_input,
            db=db,
            session_id=session_id,
            role_id=role_id,
            identity_id=identity_id,
            resolved_session=None,
        )

    async def _invoke_with_session(
        self,
        *,
        server: McpServer,
        operation: ApiOperation,
        base_url: str,
        tool_name: str,
        tool_input: dict[str, Any],
        db: AsyncSession,
        session_id: str | None = None,
        role_id: uuid.UUID | None = None,
        identity_id: uuid.UUID | None = None,
        resolved_session: McpSession | None = None,
    ) -> dict[str, Any]:
        # 2. Resolve + validate the integration-level session.
        session = resolved_session
        if session is None:
            session = await resolve_integration_session(
                db,
                server.id,
                role_id=role_id,
                identity_id=identity_id,
                session_id=session_id,
            )
        if not session_is_usable(session):
            raise RestExecutorError(
                f"Session '{session.name}' is missing required authentication details.",
                code="session_not_usable",
            )

        # 3. Build auth headers/params/cookies (decrypt ONLY here, in CC).
        auth_headers: dict[str, str] = {}
        auth_query: list[tuple[str, str]] = []
        auth_cookies: dict[str, str] = {}
        await self._apply_auth(
            session,
            server=server,
            db=db,
            headers=auth_headers,
            query=auth_query,
            cookies=auth_cookies,
        )

        # 4. Build the outbound request from the operation mapping.
        method, url, headers, query, cookies, request_kwargs = self._build_request(
            operation=operation,
            base_url=base_url,
            tool_input=tool_input,
            auth_headers=auth_headers,
            auth_query=auth_query,
            auth_cookies=auth_cookies,
        )

        # 5. Execute with a bounded timeout.
        try:
            async with httpx.AsyncClient(
                timeout=_timeout_seconds(), verify=get_ssl_context()
            ) as client:
                response = await client.request(
                    method,
                    url,
                    headers=headers,
                    params=query or None,
                    cookies=cookies or None,
                    **request_kwargs,
                )
        except httpx.TimeoutException as exc:
            logger.warning(
                "API integration call timed out: tool=%s operation=%s",
                tool_name,
                operation.operation_key,
            )
            raise RestExecutorError(
                "API request timed out.",
                code="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            # Never include the raw exception string: it may embed the URL and
            # credential query parameters.
            logger.warning(
                "API integration call failed: tool=%s operation=%s error=%s",
                tool_name,
                operation.operation_key,
                type(exc).__name__,
            )
            raise RestExecutorError(
                f"API request failed ({type(exc).__name__}).",
                code="network_error",
            ) from exc
        except Exception as exc:  # noqa: BLE001 — defensive transport guard
            logger.warning(
                "API integration call failed: tool=%s error=%s",
                tool_name,
                type(exc).__name__,
            )
            raise RestExecutorError(
                "API request failed.",
                code="network_error",
            ) from exc

        # 6. Map success / error responses.
        if response.status_code >= 400:
            logger.warning(
                "API integration HTTP error: tool=%s operation=%s status=%s",
                tool_name,
                operation.operation_key,
                response.status_code,
            )
            raise RestExecutorError(
                f"API call failed with HTTP {response.status_code}.",
                code="http_error",
                remote_status=response.status_code,
            )
        return self._map_success_response(response)

    # ── Resolution helpers ────────────────────────────────────────────────

    @staticmethod
    def _loaded_relationship(obj: Any, attr: str) -> Any:
        """Read a relationship only when loaded (never triggers async lazy I/O)."""
        try:
            unloaded = sa_inspect(obj).unloaded
        except Exception:  # noqa: BLE001 — plain/mocked objects
            return getattr(obj, attr, None)
        if attr in unloaded:
            return None
        return getattr(obj, attr, None)

    async def _resolve_operation(
        self, db: AsyncSession, tool: McpTool
    ) -> ApiOperation:
        operation: ApiOperation | None = self._loaded_relationship(
            tool, "api_operation"
        )
        if operation is None and getattr(tool, "api_operation_id", None) is not None:
            operation = await db.get(ApiOperation, tool.api_operation_id)
        if operation is None:
            raise RestExecutorError(
                "The tool has no active API operation.",
                code="operation_not_found",
                http_status=404,
            )
        return operation

    async def _resolve_server(
        self, db: AsyncSession, tool: McpTool
    ) -> McpServer:
        server: McpServer | None = self._loaded_relationship(tool, "server")
        if server is None:
            server = await db.get(McpServer, tool.server_id)
        if server is None:
            raise RestExecutorError(
                "API integration not found.",
                code="not_found",
                http_status=404,
            )
        return server

    # ── Auth ──────────────────────────────────────────────────────────────

    async def _apply_auth(
        self,
        session: McpSession,
        *,
        server: McpServer,
        db: AsyncSession,
        headers: dict[str, str],
        query: list[tuple[str, str]],
        cookies: dict[str, str],
    ) -> None:
        try:
            auth_type = coerce_api_auth_type(session.auth_type)
        except Exception as exc:  # noqa: BLE001 — unsupported auth mapping
            raise RestExecutorError(
                "Unsupported authentication type for an API session.",
                code="unsupported_auth_type",
            ) from exc
        if auth_type == McpSessionAuthType.none:
            return
        if auth_type not in API_SESSION_AUTH_TYPES:
            raise RestExecutorError(
                "Unsupported authentication type for an API session.",
                code="unsupported_auth_type",
            )
        if not session.encrypted_credentials:
            raise RestExecutorError(
                f"Session '{session.name}' has no configured credentials.",
                code="missing_credentials",
            )
        try:
            decrypted = await decrypt_session_credentials(
                session.id,
                session.encrypted_credentials,
                server.tenant_id,
                db,
            )
            creds = json.loads(decrypted)
        except Exception as exc:  # noqa: BLE001 — never leak details
            logger.error(
                "Failed to decrypt API session credentials for session %s",
                session.id,
            )
            raise RestExecutorError(
                "Failed to decrypt session credentials.",
                code="credential_decryption_failed",
            ) from exc
        try:
            validate_credentials_for_auth(auth_type, creds)
        except Exception as exc:  # noqa: BLE001
            raise RestExecutorError(
                f"Session '{session.name}' credentials are incomplete for auth type "
                f"'{auth_type.value}'.",
                code="missing_credentials",
            ) from exc

        config = session.credential_config if isinstance(session.credential_config, dict) else {}

        if auth_type == McpSessionAuthType.api_key:
            api_key = creds.get("api_key") or creds.get("key")
            value_template = config.get("value_template")
            if isinstance(value_template, str) and value_template.strip():
                # Advanced preset: full control over the header key and value
                # around the {api_key} placeholder.
                rendered = value_template.replace("{api_key}", str(api_key))
                location = str(
                    config.get("in") or config.get("location") or "header"
                ).lower()
                if location == "query":
                    name = str(
                        config.get("query_param")
                        or config.get("param_name")
                        or config.get("name")
                        or "api_key"
                    )
                    query.append((name, rendered))
                elif location == "cookie":
                    name = str(config.get("name") or "api_key")
                    cookies[name] = rendered
                else:
                    name = str(
                        config.get("header")
                        or config.get("header_name")
                        or config.get("api_key_header")
                        or config.get("name")
                        or "X-API-Key"
                    )
                    headers[name] = rendered
                return
            if config.get("as_bearer"):
                prefix = str(config.get("prefix") or "Bearer ")
                if prefix and not prefix.endswith(" "):
                    prefix += " "
                headers["Authorization"] = f"{prefix}{api_key}"
                return
            location = str(
                config.get("in") or config.get("location") or "header"
            ).lower()
            if location == "query":
                name = str(
                    config.get("query_param")
                    or config.get("param_name")
                    or config.get("name")
                    or "api_key"
                )
                query.append((name, str(api_key)))
            elif location == "cookie":
                name = str(config.get("name") or "api_key")
                cookies[name] = str(api_key)
            else:
                name = str(
                    config.get("header")
                    or config.get("header_name")
                    or config.get("api_key_header")
                    or config.get("name")
                    or "X-API-Key"
                )
                headers[name] = str(api_key)
            return

        if auth_type == McpSessionAuthType.bearer_token:
            token = (
                creds.get("token")
                or creds.get("bearer_token")
                or creds.get("access_token")
            )
            header_name = str(config.get("header_name") or config.get("header") or "Authorization")
            prefix = str(config.get("prefix") or "Bearer ")
            if prefix and not prefix.endswith(" "):
                prefix += " "
            headers[header_name] = f"{prefix}{token}"
            return

        if auth_type == McpSessionAuthType.basic_auth:
            username = creds.get("username") or creds.get("user") or ""
            password = creds.get("password") or creds.get("pass") or ""
            encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
            return

    # ── Request building ──────────────────────────────────────────────────

    def _build_request(
        self,
        *,
        operation: ApiOperation,
        base_url: str,
        tool_input: dict[str, Any],
        auth_headers: dict[str, str],
        auth_query: list[tuple[str, str]],
        auth_cookies: dict[str, str],
    ) -> tuple[
        str,
        str,
        dict[str, str],
        list[tuple[str, str]],
        dict[str, str],
        dict[str, Any],
    ]:
        input_schema = operation.input_schema or {}
        routing = input_schema.get(ROUTING_METADATA_KEY)
        if not isinstance(routing, dict):
            routing = self._fallback_routing(operation, input_schema)

        headers: dict[str, str] = {"Accept": "application/json"}
        query: list[tuple[str, str]] = []
        cookies: dict[str, str] = {}

        path_values: dict[str, str] = {}
        for param in routing.get("parameters") or []:
            if not isinstance(param, dict):
                continue
            arg = param.get("arg") or param.get("name")
            name = param.get("name") or arg
            location = str(param.get("in") or "query").lower()
            required = bool(param.get("required"))
            value = tool_input.get(arg) if arg is not None else None
            if value is None and name in tool_input:
                value = tool_input.get(name)
            if value is None:
                if required:
                    raise RestExecutorError(
                        f"Missing required {location} parameter '{name}'.",
                        code="missing_parameter",
                        http_status=422,
                    )
                continue
            if location == "path":
                path_values[str(name)] = urllib.parse.quote(
                    _scalar_to_str(value), safe=""
                )
            elif location == "query":
                for item in _param_values(value):
                    query.append((str(name), item))
            elif location == "header":
                headers[str(name)] = _scalar_to_str(value)
            elif location == "cookie":
                cookies[str(name)] = _scalar_to_str(value)

        # Substitute path parameters.
        path_template = operation.path or "/"
        missing_path: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key in path_values:
                return path_values[key]
            if key in tool_input and tool_input[key] is not None:
                return urllib.parse.quote(_scalar_to_str(tool_input[key]), safe="")
            missing_path.append(key)
            return match.group(0)

        path = re.sub(r"\{([^{}]+)\}", _replace, path_template)
        if missing_path:
            raise RestExecutorError(
                "Missing required path parameter(s): "
                + ", ".join(sorted(set(missing_path)))
                + ".",
                code="missing_parameter",
                http_status=422,
            )
        if not path.startswith("/"):
            path = "/" + path
        url = base_url.rstrip("/") + path

        # Body construction.
        request_kwargs: dict[str, Any] = {}
        body_meta = routing.get("body") if isinstance(routing.get("body"), dict) else {"mode": "none"}
        mode = body_meta.get("mode") or "none"
        if mode != "none":
            body: Any = None
            if mode == "flattened":
                body = {}
                for prop in body_meta.get("properties") or []:
                    if not isinstance(prop, dict):
                        continue
                    arg = prop.get("arg") or prop.get("name")
                    name = prop.get("name") or arg
                    value = tool_input.get(arg) if arg is not None else None
                    if value is None:
                        if prop.get("required"):
                            raise RestExecutorError(
                                f"Missing required request body field '{name}'.",
                                code="missing_parameter",
                                http_status=422,
                            )
                        continue
                    body[name] = value
                if not body and not body_meta.get("required"):
                    body = None
            else:
                entries = body_meta.get("properties") or []
                arg = None
                if entries and isinstance(entries[0], dict):
                    arg = entries[0].get("arg") or entries[0].get("name")
                arg = arg or "body"
                body = tool_input.get(arg)
                if body is None and arg != "body":
                    body = tool_input.get("body")
                if body is None and body_meta.get("required"):
                    raise RestExecutorError(
                        f"Missing required request body '{arg}'.",
                        code="missing_parameter",
                        http_status=422,
                    )
            content_type = str(
                body_meta.get("content_type") or "application/json"
            )
            if body is not None:
                lowered = content_type.lower()
                if "json" in lowered:
                    headers.setdefault("Content-Type", content_type)
                    request_kwargs["json"] = body
                elif lowered in (
                    "application/x-www-form-urlencoded",
                    "multipart/form-data",
                ):
                    if isinstance(body, dict):
                        request_kwargs["data"] = body
                    else:
                        headers.setdefault("Content-Type", content_type)
                        request_kwargs["content"] = _scalar_to_str(body)
                else:
                    headers.setdefault("Content-Type", content_type)
                    request_kwargs["content"] = (
                        body if isinstance(body, (str, bytes)) else _scalar_to_str(body)
                    )

        # Auth contributions are applied last so they cannot be overridden by
        # benign header parameters; query/cookie auth is added too.
        query.extend(auth_query)
        cookies.update(auth_cookies)
        headers.update(auth_headers)

        method = (
            operation.method.value
            if hasattr(operation.method, "value")
            else str(operation.method)
        ).upper()

        # De-duplicate explicit query parameters deterministically.
        return method, url, headers, query, cookies, request_kwargs

    def _fallback_routing(
        self, operation: ApiOperation, input_schema: dict[str, Any]
    ) -> dict[str, Any]:
        """Best-effort routing when metadata is absent (legacy rows)."""
        path_params = re.findall(r"\{([^{}]+)\}", operation.path or "")
        parameters = [
            {
                "arg": name,
                "in": "path",
                "name": name,
                "required": True,
            }
            for name in path_params
        ]
        properties = input_schema.get("properties")
        if isinstance(properties, dict):
            path_set = set(path_params)
            for name in properties:
                if name in path_set:
                    continue
                parameters.append(
                    {
                        "arg": name,
                        "in": "query",
                        "name": name,
                        "required": name in (input_schema.get("required") or []),
                    }
                )
        return {"parameters": parameters, "body": {"mode": "none"}}

    # ── Response mapping ──────────────────────────────────────────────────

    def _map_success_response(self, response: httpx.Response) -> dict[str, Any]:
        body: Any
        text = response.text
        parsed_json: Any = None
        content_type = (response.headers.get("content-type") or "").lower()
        if "json" in content_type or text.lstrip().startswith(("{", "[")):
            try:
                parsed_json = response.json()
            except ValueError:
                parsed_json = None
        if parsed_json is not None:
            body = parsed_json
            serialized = json.dumps(parsed_json, default=str)
        else:
            body = text
            serialized = text
        return {
            "success": True,
            "status_code": response.status_code,
            "body": body,
            "data": body,
            "headers": {
                "content-type": response.headers.get("content-type"),
            },
            "content": [{"type": "text", "text": serialized}],
        }
