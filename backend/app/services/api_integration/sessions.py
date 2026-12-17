"""API integration session service (shared ``McpSession`` rows, API auth subset).

Sessions belong to the integration's shared tool server (``kind=api``) and
are shared across all versions — version switches never change sessions or
credentials. This service reuses the existing ``McpSession`` model, the
default-session rule, the configured-indicator serializer, and the existing
envelope-protected ``mcp_sessions.encrypted_credentials`` location.

Supported auth subset: ``api_key``, ``bearer_token``, ``basic_auth``, ``none``.
``oauth2`` and ``passthrough`` remain MCP-only and are rejected.

Credential values are write-only: no response or management result ever
contains a credential, ciphertext or hash — only configured indicators.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.api_masking import configured_indicator
from app.db.models.mcp_hub import (
    CredentialRequirement,
    McpServer,
    McpServerKind,
    McpSession,
    McpSessionAuthType,
)
from app.schemas.mcp_hub import derive_credential_requirement
from app.services.mcp.oauth_secret import encrypt_session_credentials

#: Allowed auth types for API integration sessions.
API_SESSION_AUTH_TYPES: tuple[McpSessionAuthType, ...] = (
    McpSessionAuthType.api_key,
    McpSessionAuthType.bearer_token,
    McpSessionAuthType.basic_auth,
    McpSessionAuthType.none,
)
_API_SESSION_AUTH_SET = frozenset(API_SESSION_AUTH_TYPES)

#: Non-secret credential configuration keys accepted for API sessions.
_ALLOWED_CREDENTIAL_CONFIG_KEYS = frozenset(
    {
        "in",
        "location",
        "name",
        "header",
        "header_name",
        "api_key_header",
        "query_param",
        "param_name",
        "as_bearer",
        "prefix",
        "scheme",
        "value_template",
    }
)

_UNSET = object()


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _problem(code: str, field: str, problem: str, remedy: str) -> dict[str, str]:
    return {"code": code, "field": field, "problem": problem, "remedy": remedy}


class ApiSessionError(Exception):
    """Structured API session failure mapped to a 4xx response."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "api_session_error",
        errors: list[dict[str, str]] | None = None,
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.errors = list(errors or [])
        self.status_code = status_code

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": self.errors,
        }


def coerce_api_auth_type(raw: Any) -> McpSessionAuthType:
    """Coerce a raw value to an allowed API session auth type."""
    if isinstance(raw, McpSessionAuthType):
        value = raw
    else:
        try:
            value = McpSessionAuthType(str(raw).strip().lower())
        except (ValueError, TypeError) as exc:
            valid = ", ".join(t.value for t in API_SESSION_AUTH_TYPES)
            raise ApiSessionError(
                "Unsupported API session auth type.",
                code="unsupported_auth_type",
                errors=[
                    _problem(
                        "unsupported_auth_type",
                        "auth_type",
                        f"'{raw}' is not a supported API session auth type.",
                        f"Use one of: {valid}. oauth2 and passthrough are MCP-only.",
                    )
                ],
            ) from exc
    if value not in _API_SESSION_AUTH_SET:
        valid = ", ".join(t.value for t in API_SESSION_AUTH_TYPES)
        raise ApiSessionError(
            "Unsupported API session auth type.",
            code="unsupported_auth_type",
            errors=[
                _problem(
                    "unsupported_auth_type",
                    "auth_type",
                    f"'{value.value}' is not supported for API integrations.",
                    f"Use one of: {valid}. oauth2 and passthrough are MCP-only.",
                )
            ],
        )
    return value


def validate_credential_config(config: Any) -> dict[str, Any] | None:
    """Validate and normalise the non-secret ``credential_config`` shape."""
    if config is None:
        return None
    if not isinstance(config, dict):
        raise ApiSessionError(
            "credential_config must be a JSON object.",
            code="validation_failed",
            errors=[
                _problem(
                    "invalid_credential_config",
                    "credential_config",
                    "credential_config must be a JSON object.",
                    "Provide non-secret carrier metadata such as "
                    "{'in': 'header', 'name': 'X-API-Key'} or omit it.",
                )
            ],
        )
    unknown = sorted(set(config) - _ALLOWED_CREDENTIAL_CONFIG_KEYS)
    if unknown:
        raise ApiSessionError(
            "credential_config contains unsupported keys.",
            code="validation_failed",
            errors=[
                _problem(
                    "invalid_credential_config",
                    "credential_config",
                    f"Unsupported credential_config key(s): {', '.join(unknown)}.",
                    "Only non-secret carrier metadata is allowed: "
                    + ", ".join(sorted(_ALLOWED_CREDENTIAL_CONFIG_KEYS))
                    + ". Credential values belong in the credentials field.",
                )
            ],
        )
    cleaned: dict[str, Any] = {}
    for key, value in config.items():
        if value is None:
            continue
        if key in ("in", "location"):
            loc = str(value).strip().lower()
            if loc not in ("header", "query", "cookie"):
                raise ApiSessionError(
                    "Invalid credential_config location.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_credential_config",
                            f"credential_config.{key}",
                            f"Unsupported location '{value}'.",
                            "Use 'header', 'query' or 'cookie'.",
                        )
                    ],
                )
            cleaned["in"] = loc
        elif key == "as_bearer":
            if not isinstance(value, bool):
                raise ApiSessionError(
                    "credential_config.as_bearer must be a boolean.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_credential_config",
                            "credential_config.as_bearer",
                            "as_bearer must be true or false.",
                            "Provide a JSON boolean.",
                        )
                    ],
                )
            cleaned["as_bearer"] = value
        elif key == "value_template":
            text = str(value).strip()
            if not text:
                raise ApiSessionError(
                    "credential_config.value_template must not be empty.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_credential_config",
                            "credential_config.value_template",
                            "value_template must not be empty.",
                            "Provide a header value template containing {api_key}.",
                        )
                    ],
                )
            if "{api_key}" not in text:
                raise ApiSessionError(
                    "credential_config.value_template must include {api_key}.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_credential_config",
                            "credential_config.value_template",
                            "value_template must include the {api_key} placeholder so the "
                            "stored secret is never persisted in non-secret configuration.",
                            "Use e.g. 'Bearer {api_key}' or 'Token {api_key}'.",
                        )
                    ],
                )
            cleaned["value_template"] = text
        else:
            cleaned[key] = str(value)
    return cleaned or None


def _credential_value(creds: dict[str, Any], alternatives: tuple[str, ...]) -> str | None:
    for key in alternatives:
        value = creds.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if value is not None and not isinstance(value, (dict, list)):
            return str(value)
    return None


def validate_credentials_for_auth(
    auth_type: McpSessionAuthType, credentials: Any
) -> dict[str, Any]:
    """Validate the credential payload shape for *auth_type*."""
    if auth_type == McpSessionAuthType.none:
        if credentials:
            raise ApiSessionError(
                "The 'none' auth type does not accept credentials.",
                code="validation_failed",
                errors=[
                    _problem(
                        "invalid_credentials",
                        "credentials",
                        "auth_type 'none' must not include credentials.",
                        "Omit credentials for a no-authentication session.",
                    )
                ],
            )
        return {}
    if not isinstance(credentials, dict) or not credentials:
        raise ApiSessionError(
            "Credentials are required for this auth type.",
            code="validation_failed",
            errors=[
                _problem(
                    "invalid_credentials",
                    "credentials",
                    f"auth_type '{auth_type.value}' requires credentials.",
                    "Provide the credential fields for the chosen auth type.",
                )
            ],
        )
    if auth_type == McpSessionAuthType.api_key:
        if _credential_value(credentials, ("api_key", "key")) is None:
            raise ApiSessionError(
                "API key credentials are incomplete.",
                code="validation_failed",
                errors=[
                    _problem(
                        "invalid_credentials",
                        "credentials.api_key",
                        "An API key value is required.",
                        "Provide credentials={'api_key': '<value>'}.",
                    )
                ],
            )
    elif auth_type == McpSessionAuthType.bearer_token:
        if _credential_value(credentials, ("token", "bearer_token", "access_token")) is None:
            raise ApiSessionError(
                "Bearer token credentials are incomplete.",
                code="validation_failed",
                errors=[
                    _problem(
                        "invalid_credentials",
                        "credentials.token",
                        "A bearer token value is required.",
                        "Provide credentials={'token': '<value>'}.",
                    )
                ],
            )
    elif auth_type == McpSessionAuthType.basic_auth:
        missing: list[dict[str, str]] = []
        if _credential_value(credentials, ("username", "user")) is None:
            missing.append(
                _problem(
                    "invalid_credentials",
                    "credentials.username",
                    "A username is required for basic auth.",
                    "Provide credentials={'username': ..., 'password': ...}.",
                )
            )
        if _credential_value(credentials, ("password", "pass")) is None:
            missing.append(
                _problem(
                    "invalid_credentials",
                    "credentials.password",
                    "A password is required for basic auth.",
                    "Provide credentials={'username': ..., 'password': ...}.",
                )
            )
        if missing:
            raise ApiSessionError(
                "Basic auth credentials are incomplete.",
                code="validation_failed",
                errors=missing,
            )
    return dict(credentials)


def credentials_configured_for_auth(
    auth_type: McpSessionAuthType, credentials: dict[str, Any] | None
) -> bool:
    """True when a decrypted credential dict satisfies *auth_type*."""
    if auth_type == McpSessionAuthType.none:
        return True
    if not isinstance(credentials, dict):
        return False
    try:
        validate_credentials_for_auth(auth_type, credentials)
        return True
    except ApiSessionError:
        return False


def session_is_usable(session: McpSession) -> bool:
    """True when an active session has a supported auth type and credentials.

    ``auth_type=none`` is always usable. Stored-credential types require the
    encrypted credential envelope to be present. Inactive sessions and MCP-only
    auth types (oauth2/passthrough) are never usable for API integration calls.
    """
    if not bool(getattr(session, "is_active", True)):
        return False
    auth_type = session.auth_type
    if not isinstance(auth_type, McpSessionAuthType):
        try:
            auth_type = McpSessionAuthType(str(auth_type))
        except (ValueError, TypeError):
            return False
    if auth_type not in _API_SESSION_AUTH_SET:
        return False
    if auth_type == McpSessionAuthType.none:
        return True
    return configured_indicator(getattr(session, "encrypted_credentials", None))


def _safe_attr(obj: Any, attr: str, default: Any = None) -> Any:
    """Read a loaded scalar attribute without triggering async expired reloads."""
    try:
        from sqlalchemy import inspect as _sa_inspect

        state = _sa_inspect(obj)
        if attr in state.dict:
            return state.dict[attr]
        if attr in state.expired_attributes:
            return default
    except Exception:  # noqa: BLE001 — plain/mocked objects
        pass
    try:
        return getattr(obj, attr, default)
    except Exception:  # noqa: BLE001
        return default


def serialize_session(session: McpSession) -> dict[str, Any]:
    """Response-safe session read model: indicators only, never a credential."""
    configured = configured_indicator(
        getattr(session, "encrypted_credentials", None)
    )
    raw_config = getattr(session, "credential_config", None)
    clean_config = (
        {
            key: value
            for key, value in raw_config.items()
            if key in _ALLOWED_CREDENTIAL_CONFIG_KEYS
        }
        if isinstance(raw_config, dict)
        else None
    )
    auth_type = session.auth_type
    return {
        "id": str(session.id),
        "server_id": str(session.server_id),
        "integration_id": str(session.server_id),
        "name": session.name,
        "description": session.description,
        "auth_type": _enum_value(auth_type),
        "credential_requirement": _enum_value(session.credential_requirement),
        "credential_config": clean_config or None,
        "credentials_configured": bool(configured),
        "has_credentials": bool(configured),
        "is_active": bool(session.is_active),
        "is_default": bool(session.is_default),
        "usable_for_activation": session_is_usable(session),
        "identity_subject": session.identity_subject,
        "identity_binding": session.identity_binding,
        "created_at": _iso(_safe_attr(session, "created_at")),
        "updated_at": _iso(_safe_attr(session, "updated_at")),
    }


class ApiSessionService:
    """CRUD over integration-level ``McpSession`` rows for ``kind=api`` servers."""

    async def _require_api_server(
        self, db: AsyncSession, server: McpServer
    ) -> McpServer:
        if server is None:
            raise ApiSessionError(
                "API integration not found.",
                code="not_found",
                status_code=404,
            )
        kind = getattr(server, "kind", McpServerKind.mcp)
        if kind != McpServerKind.api and _enum_value(kind) != "api":
            raise ApiSessionError(
                "API integration not found.",
                code="not_found",
                status_code=404,
            )
        return server

    async def list_sessions(
        self, db: AsyncSession, server: McpServer
    ) -> list[McpSession]:
        await self._require_api_server(db, server)
        result = await db.execute(
            select(McpSession)
            .where(McpSession.server_id == server.id)
            .order_by(McpSession.name, McpSession.id)
        )
        return list(result.scalars().all())

    async def count_sessions(self, db: AsyncSession, server: McpServer) -> int:
        result = await db.execute(
            select(func.count())
            .select_from(McpSession)
            .where(McpSession.server_id == server.id)
        )
        return int(result.scalar_one())

    async def get_session(
        self, db: AsyncSession, server: McpServer, session_id: uuid.UUID | str
    ) -> McpSession:
        parsed = session_id
        if not isinstance(parsed, uuid.UUID):
            try:
                parsed = uuid.UUID(str(session_id))
            except (ValueError, TypeError) as exc:
                raise ApiSessionError(
                    "API session not found.",
                    code="session_not_found",
                    status_code=404,
                ) from exc
        result = await db.execute(
            select(McpSession)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .where(
                McpSession.id == parsed,
                McpSession.server_id == server.id,
            )
        )
        session = result.scalar_one_or_none()
        if session is None:
            raise ApiSessionError(
                "API session not found.",
                code="session_not_found",
                status_code=404,
            )
        return session

    async def _clear_other_defaults(
        self, db: AsyncSession, server_id: uuid.UUID, exclude_id: uuid.UUID
    ) -> None:
        await db.execute(
            update(McpSession)
            .where(
                McpSession.server_id == server_id,
                McpSession.id != exclude_id,
                McpSession.is_default == True,  # noqa: E712
            )
            .values(is_default=False)
        )
        await db.flush()

    async def create_session(
        self,
        db: AsyncSession,
        server: McpServer,
        *,
        name: str,
        description: str | None = None,
        auth_type: Any = McpSessionAuthType.api_key,
        credentials: dict[str, Any] | None = None,
        credential_config: dict[str, Any] | None = None,
        credential_requirement: CredentialRequirement | None = None,
        identity_subject: str | None = None,
        identity_binding: dict[str, Any] | None = None,
        is_default: bool | None = None,
        is_active: bool = True,
        require_credentials: bool = False,
    ) -> McpSession:
        """Create a named session on a ``kind=api`` integration.

        ``credentials`` is write-only and encrypted before storage. When
        omitted the session is created unconfigured (configured indicator
        false) — activation prerequisites will refuse to activate until the
        required auth details exist. The sole session is automatically the
        default.
        """
        server = await self._require_api_server(db, server)
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ApiSessionError(
                "Session name is required.",
                code="validation_failed",
                errors=[
                    _problem(
                        "missing_name",
                        "name",
                        "A session name is required.",
                        "Provide a non-empty session name.",
                    )
                ],
            )
        if len(clean_name) > 200:
            raise ApiSessionError(
                "Session name is too long.",
                code="validation_failed",
                errors=[
                    _problem(
                        "invalid_name",
                        "name",
                        "Session names are limited to 200 characters.",
                        "Use a shorter name.",
                    )
                ],
            )
        duplicate = (
            await db.execute(
                select(McpSession.id).where(
                    McpSession.server_id == server.id,
                    McpSession.name == clean_name,
                )
            )
        ).first()
        if duplicate is not None:
            raise ApiSessionError(
                f"A session named '{clean_name}' already exists on this integration.",
                code="session_name_exists",
                errors=[
                    _problem(
                        "session_name_exists",
                        "name",
                        f"A session named '{clean_name}' already exists on this integration.",
                        "Choose a different session name (session names are unique per integration).",
                    )
                ],
                status_code=409,
            )

        auth = coerce_api_auth_type(auth_type)
        config = validate_credential_config(credential_config)

        validated_creds: dict[str, Any] | None = None
        if credentials is not None and credentials != {}:
            validated_creds = validate_credentials_for_auth(auth, credentials)
        elif require_credentials and auth != McpSessionAuthType.none:
            validate_credentials_for_auth(auth, credentials)

        requirement = credential_requirement or derive_credential_requirement(auth)
        existing_count = (
            await db.execute(
                select(func.count())
                .select_from(McpSession)
                .where(McpSession.server_id == server.id)
            )
        ).scalar_one()
        session_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        session = McpSession(
            id=session_id,
            server_id=server.id,
            name=clean_name,
            description=description,
            auth_type=auth,
            credential_requirement=requirement,
            credential_config=config,
            identity_subject=identity_subject,
            identity_binding=identity_binding,
            encrypted_credentials=None,
            requires_reauth=False,
            is_active=bool(is_active),
            is_default=(existing_count == 0) or bool(is_default),
            created_at=now,
            updated_at=now,
        )
        if validated_creds is not None:
            session.encrypted_credentials = await encrypt_session_credentials(
                session_id,
                json.dumps(validated_creds),
                server.tenant_id,
                db,
            )
        db.add(session)
        await db.flush()
        if session.is_default:
            await self._clear_other_defaults(db, server.id, session.id)
        await db.refresh(session)
        return session

    async def update_session(
        self,
        db: AsyncSession,
        server: McpServer,
        session_id: uuid.UUID | str,
        *,
        name: Any = _UNSET,
        description: Any = _UNSET,
        auth_type: Any = _UNSET,
        credentials: Any = _UNSET,
        credential_config: Any = _UNSET,
        identity_subject: Any = _UNSET,
        identity_binding: Any = _UNSET,
        is_default: Any = _UNSET,
        is_active: Any = _UNSET,
    ) -> McpSession:
        """Update a session in place (omission preserves stored credentials)."""
        server = await self._require_api_server(db, server)
        session = await self.get_session(db, server, session_id)

        if name is not _UNSET and name is not None:
            clean_name = str(name).strip()
            if not clean_name:
                raise ApiSessionError(
                    "Session name is required.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "missing_name",
                            "name",
                            "A session name must not be empty.",
                            "Provide a non-empty session name.",
                        )
                    ],
                )
            if len(clean_name) > 200:
                raise ApiSessionError(
                    "Session name is too long.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_name",
                            "name",
                            "Session names are limited to 200 characters.",
                            "Use a shorter name.",
                        )
                    ],
                )
            if clean_name != session.name:
                duplicate = (
                    await db.execute(
                        select(McpSession.id).where(
                            McpSession.server_id == server.id,
                            McpSession.name == clean_name,
                            McpSession.id != session.id,
                        )
                    )
                ).first()
                if duplicate is not None:
                    raise ApiSessionError(
                        f"A session named '{clean_name}' already exists on this integration.",
                        code="session_name_exists",
                        errors=[
                            _problem(
                                "session_name_exists",
                                "name",
                                f"A session named '{clean_name}' already exists on this integration.",
                                "Choose a different session name.",
                            )
                        ],
                        status_code=409,
                    )
                session.name = clean_name

        if description is not _UNSET:
            session.description = description
        if identity_subject is not _UNSET:
            session.identity_subject = identity_subject
        if identity_binding is not _UNSET:
            if identity_binding is not None and not isinstance(identity_binding, dict):
                raise ApiSessionError(
                    "identity_binding must be a JSON object.",
                    code="validation_failed",
                    errors=[
                        _problem(
                            "invalid_identity_binding",
                            "identity_binding",
                            "identity_binding must be a JSON object.",
                            "Provide a JSON object or omit it.",
                        )
                    ],
                )
            session.identity_binding = identity_binding
        if credential_config is not _UNSET:
            session.credential_config = validate_credential_config(credential_config)
        if is_active is not _UNSET and is_active is not None:
            session.is_active = bool(is_active)

        old_auth_type = session.auth_type
        new_auth_type = (
            coerce_api_auth_type(auth_type)
            if auth_type is not _UNSET and auth_type is not None
            else old_auth_type
        )

        credentials_provided = (
            credentials is not _UNSET
            and credentials is not None
            and credentials != {}
        )
        if new_auth_type == McpSessionAuthType.none:
            if credentials_provided:
                validate_credentials_for_auth(new_auth_type, credentials)
            session.auth_type = new_auth_type
            session.credential_requirement = derive_credential_requirement(new_auth_type)
            session.encrypted_credentials = None
        else:
            if credentials_provided:
                validated = validate_credentials_for_auth(new_auth_type, credentials)
                session.encrypted_credentials = await encrypt_session_credentials(
                    session.id,
                    json.dumps(validated),
                    server.tenant_id,
                    db,
                )
                session.auth_type = new_auth_type
                session.credential_requirement = derive_credential_requirement(new_auth_type)
            elif new_auth_type != old_auth_type:
                # Auth type changed without new credentials: keep existing
                # encrypted credentials only when they satisfy the new shape.
                if session.encrypted_credentials:
                    from app.services.mcp.oauth_secret import decrypt_session_credentials

                    try:
                        decrypted = await decrypt_session_credentials(
                            session.id,
                            session.encrypted_credentials,
                            server.tenant_id,
                            db,
                        )
                        existing_creds = json.loads(decrypted)
                    except Exception as exc:  # noqa: BLE001 — never leak details
                        raise ApiSessionError(
                            "Existing credentials could not be read for the new auth type.",
                            code="validation_failed",
                            errors=[
                                _problem(
                                    "invalid_credentials",
                                    "credentials",
                                    "Unable to reuse the stored credentials for the new auth type.",
                                    "Provide the credentials required by the new auth type.",
                                )
                            ],
                        ) from exc
                    if not credentials_configured_for_auth(new_auth_type, existing_creds):
                        raise ApiSessionError(
                            "Stored credentials do not satisfy the new auth type.",
                            code="validation_failed",
                            errors=[
                                _problem(
                                    "invalid_credentials",
                                    "credentials",
                                    "The stored credentials do not match the new auth type.",
                                    "Provide the credentials required by the new auth type.",
                                )
                            ],
                        )
                session.auth_type = new_auth_type
                session.credential_requirement = derive_credential_requirement(new_auth_type)

        if is_default is not _UNSET and is_default is not None:
            session.is_default = bool(is_default)

        session.updated_at = datetime.now(timezone.utc)
        await db.flush()
        if session.is_default:
            await self._clear_other_defaults(db, server.id, session.id)
        await db.refresh(session)
        return session

    async def delete_session(
        self,
        db: AsyncSession,
        server: McpServer,
        session_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        """Delete a session and its encrypted credentials.

        Mirrors the existing MCP Hub rule: the default session cannot be
        deleted while other sessions exist (designate another default first).
        A sole session (default by definition) can always be deleted.
        """
        server = await self._require_api_server(db, server)
        session = await self.get_session(db, server, session_id)
        others = (
            await db.execute(
                select(McpSession).where(
                    McpSession.server_id == server.id,
                    McpSession.id != session.id,
                )
            )
        ).scalars().all()
        if session.is_default and others:
            raise ApiSessionError(
                "The default session cannot be deleted while other sessions exist.",
                code="default_session_protected",
                errors=[
                    _problem(
                        "default_session_protected",
                        "session_id",
                        "The default session cannot be deleted while other sessions exist.",
                        "Designate another session as default first.",
                    )
                ],
                status_code=409,
            )
        await db.delete(session)
        await db.flush()
        remaining = await self.list_sessions(db, server)
        default_session = next((s for s in remaining if s.is_default), None)
        return {
            "deleted_id": str(session.id),
            "session_count": len(remaining),
            "default_session_id": str(default_session.id) if default_session else None,
        }
