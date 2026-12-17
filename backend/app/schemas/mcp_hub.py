"""Pydantic v2 schemas for MCP Hub."""
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from typing import Annotated

from app.db.models.mcp_hub import (
    SYSTEM_MANAGED_SERVER_SLUGS,
    CredentialRequirement,
    McpServerKind,
    McpServerStatus,
    McpSessionAuthType,
)


def _safe_enum(
    value: Any, enum_cls: Any, default: Any
) -> Any:
    """Coerce a raw/enum/mock value to *enum_cls*, falling back to *default*."""
    if isinstance(value, enum_cls):
        return value
    if hasattr(value, "value"):
        value = value.value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except (ValueError, TypeError):
            return default
    return default


def _safe_loaded_attr(obj: Any, attr: str) -> Any:
    """Read a relationship only when loaded (never triggers async lazy I/O)."""
    try:
        from sqlalchemy import inspect as _sa_inspect

        if attr in _sa_inspect(obj).unloaded:
            return None
    except Exception:  # noqa: BLE001 — plain/mocked objects
        pass
    return getattr(obj, attr, None)


def _validate_server_base_url(value: str | None) -> str | None:
    """Reject credentials embedded in an MCP server base address."""
    if value is None:
        return None
    from app.core.url_sanitizer import UnsafeURLError, sanitize_base_url

    stripped = value.strip()
    if not stripped:
        return stripped
    try:
        return sanitize_base_url(stripped)
    except UnsafeURLError as exc:
        raise ValueError(str(exc)) from exc


def derive_credential_requirement(
    auth_type: McpSessionAuthType,
) -> CredentialRequirement:
    """Derive the effective credential requirement from a session auth type.

    Only ``passthrough`` forwards the executing identity's own token
    (``per_identity``). Every stored-credential scheme — API key, bearer token,
    basic auth, and **OAuth2** — is held and refreshed by the platform
    (``platform_held``); ``none`` needs no credential.
    """
    if auth_type == McpSessionAuthType.passthrough:
        return CredentialRequirement.per_identity
    if auth_type == McpSessionAuthType.none:
        return CredentialRequirement.none
    return CredentialRequirement.platform_held


class McpServerCreate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[a-z0-9\-]+$")]
    slug: Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[a-z0-9\-]+$")]
    description: str | None = None
    base_url: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    #: Non-secret OAuth discovery parameters. A legacy ``client_secret`` key
    #: supplied here is moved to the protected column and stripped (backward
    #: compatibility) — it is never stored in the blob.
    oauth_config: dict[str, Any] | None = None
    #: Write-only confidential OAuth client secret. Never echoed in a
    #: response and never stored in ``oauth_config``.
    oauth_client_secret: str | None = None

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, value: str) -> str:
        cleaned = _validate_server_base_url(value)
        assert cleaned is not None
        return cleaned


class McpServerUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    base_url: str | None = None
    #: Non-secret OAuth discovery parameters. A legacy ``client_secret`` key
    #: supplied here is moved to the protected column and stripped.
    oauth_config: dict[str, Any] | None = None
    #: Write-only confidential OAuth client secret. Omission leaves the stored
    #: secret unchanged; the value is never echoed in a response.
    oauth_client_secret: str | None = None
    status: McpServerStatus | None = None

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, value: str | None) -> str | None:
        return _validate_server_base_url(value)


class McpServerRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    base_url: str
    #: Source kind discriminator (shared tool server registry). Existing MCP
    #: rows default to ``mcp``; API integrations never surface on MCP routes.
    kind: McpServerKind = McpServerKind.mcp
    #: Non-secret OAuth discovery parameters only — the confidential
    #: ``client_secret`` key is stripped even for not-yet-backfilled rows.
    oauth_config: dict[str, Any] | None
    status: McpServerStatus
    last_synced_at: datetime | None
    session_count: int = 0
    #: Derived indicator: a protected OAuth client secret is configured (or a
    #: legacy blob still carries one). The secret itself is never returned.
    has_oauth_client_secret: bool = False
    # FIX-20261101-090438: derived from the slug convention (see
    # SYSTEM_MANAGED_SERVER_SLUGS) — True for system/decision/cc.
    is_system_managed: bool = False
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _strip_oauth_secret(cls, data: Any) -> Any:
        """Never serialise a plaintext OAuth client secret from the blob."""
        if isinstance(data, dict):
            config = data.get("oauth_config")
            if isinstance(config, dict):
                from app.core.api_masking import strip_secret_keys

                stripped = strip_secret_keys(config)
                if stripped != config:
                    data = {**data, "oauth_config": stripped or None}
        return data

    @model_validator(mode="after")
    def _derive_system_managed(self) -> "McpServerRead":
        if self.slug in SYSTEM_MANAGED_SERVER_SLUGS:
            self.is_system_managed = True
        return self

    @classmethod
    def from_model(
        cls, server: Any, session_count: int | None = None
    ) -> "McpServerRead":
        """Build a response-safe read model from an ``McpServer`` row.

        Strips a legacy plaintext ``client_secret`` from ``oauth_config`` and
        derives the ``has_oauth_client_secret`` indicator from either the
        protected column or the (read-only) legacy blob.
        """
        raw_config = getattr(server, "oauth_config", None)
        from app.core.api_masking import configured_indicator, strip_secret_keys

        config = (
            strip_secret_keys(raw_config)
            if isinstance(raw_config, dict)
            else None
        )
        has_secret = configured_indicator(
            getattr(server, "encrypted_oauth_client_secret", None)
        ) or configured_indicator(
            raw_config.get("client_secret")
            if isinstance(raw_config, dict)
            else None
        )
        return cls(
            id=server.id,
            name=server.name,
            slug=server.slug,
            description=server.description,
            base_url=server.base_url,
            kind=_safe_enum(
                getattr(server, "kind", None), McpServerKind, McpServerKind.mcp
            ),
            oauth_config=config or None,
            status=server.status,
            last_synced_at=server.last_synced_at,
            session_count=session_count if session_count is not None else 0,
            has_oauth_client_secret=has_secret,
            created_at=server.created_at,
            updated_at=server.updated_at,
        )


class McpSessionCreate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: str | None = None
    auth_type: McpSessionAuthType = McpSessionAuthType.api_key
    #: Optional configuration-time credential declaration. When omitted the
    #: effective value is derived from ``auth_type`` (see
    #: :func:`derive_credential_requirement`) so existing clients keep working.
    credential_requirement: CredentialRequirement | None = None
    # Plaintext credentials — will be encrypted before storage
    credentials: dict[str, Any] | None = None
    identity_subject: str | None = None
    identity_binding: dict[str, Any] | None = None
    credential_config: dict[str, Any] | None = None
    is_default: bool | None = None

    @model_validator(mode="after")
    def validate_passthrough_no_credentials(self) -> "McpSessionCreate":
        """Passthrough sessions must not include credentials."""
        if self.auth_type == McpSessionAuthType.passthrough and self.credentials is not None:
            raise ValueError(
                "Passthrough sessions forward the agent JWT directly — credentials must be omitted."
            )
        return self

    @model_validator(mode="after")
    def validate_credential_requirement(self) -> "McpSessionCreate":
        """Keep the credential declaration coherent with the auth type.

        - ``passthrough`` forwards the executing identity's token, so it must
          declare ``per_identity``.
        - Stored-credential sessions (API key, bearer, basic, OAuth2) are held
          by the platform, so they cannot declare ``per_identity`` — a specific
          tool can still be marked with its own override.
        - ``none`` carries no credential.
        Omitting the field stays valid (derived from ``auth_type``).
        """
        if self.credential_requirement is None:
            return self
        if (
            self.auth_type == McpSessionAuthType.passthrough
            and self.credential_requirement is not CredentialRequirement.per_identity
        ):
            raise ValueError(
                "passthrough sessions forward the agent's own token and must "
                "declare per-identity credentials."
            )
        if (
            self.auth_type
            in (
                McpSessionAuthType.oauth2,
                McpSessionAuthType.api_key,
                McpSessionAuthType.bearer_token,
                McpSessionAuthType.basic_auth,
            )
            and self.credential_requirement is CredentialRequirement.per_identity
        ):
            raise ValueError(
                "Sessions with stored credentials are platform-held. Mark the "
                "specific tool with its per-identity override instead."
            )
        if (
            self.auth_type == McpSessionAuthType.none
            and self.credential_requirement is CredentialRequirement.per_identity
        ):
            raise ValueError(
                "Sessions without credentials cannot require per-identity credentials."
            )
        return self


class McpSessionUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    auth_type: McpSessionAuthType | None = None
    #: Optional configuration-time credential declaration. Omitted leaves the
    #: stored value unchanged (or re-derives it when ``auth_type`` changes).
    credential_requirement: CredentialRequirement | None = None
    credentials: dict[str, Any] | None = None
    identity_subject: str | None = None
    is_active: bool | None = None
    is_default: bool | None = None
    identity_binding: dict[str, Any] | None = None
    credential_config: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_credential_requirement(self) -> "McpSessionUpdate":
        """Same coherence rules as create, when both fields are supplied."""
        if self.auth_type is None or self.credential_requirement is None:
            return self
        if (
            self.auth_type == McpSessionAuthType.passthrough
            and self.credential_requirement is not CredentialRequirement.per_identity
        ):
            raise ValueError(
                "passthrough sessions forward the agent's own token and must "
                "declare per-identity credentials."
            )
        if (
            self.auth_type
            in (
                McpSessionAuthType.oauth2,
                McpSessionAuthType.api_key,
                McpSessionAuthType.bearer_token,
                McpSessionAuthType.basic_auth,
            )
            and self.credential_requirement is CredentialRequirement.per_identity
        ):
            raise ValueError(
                "Sessions with stored credentials are platform-held. Mark the "
                "specific tool with its per-identity override instead."
            )
        if (
            self.auth_type == McpSessionAuthType.none
            and self.credential_requirement is CredentialRequirement.per_identity
        ):
            raise ValueError(
                "Sessions without credentials cannot require per-identity credentials."
            )
        return self


class McpSessionRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    server_id: uuid.UUID
    name: str
    description: str | None
    auth_type: McpSessionAuthType
    #: Effective configuration-time credential declaration (authoritative).
    credential_requirement: CredentialRequirement
    identity_subject: str | None
    is_active: bool
    is_default: bool
    identity_binding: dict[str, Any] | None
    credential_config: dict[str, Any] | None
    oauth_expires_at: datetime | None = None
    oauth_refresh_expires_at: datetime | None = None
    requires_reauth: bool = False
    last_refresh_error: str | None = None
    created_at: datetime
    updated_at: datetime
    # Connection test result (only present during creation/update)
    connection_test: dict[str, Any] | None = None
    # Note: encrypted_credentials is intentionally excluded


class McpToolRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    server_id: uuid.UUID
    server_slug: str | None = None
    server_name: str | None = None
    #: Owner metadata derived from the owning shared tool server.
    server_kind: McpServerKind = McpServerKind.mcp
    server_status: McpServerStatus | None = None
    #: Operation/tool availability applicable to the active version:
    #: ``available`` or ``unavailable``.
    availability: str = "available"
    is_available: bool = True
    name: str
    original_name: str
    description: str | None
    input_schema: dict[str, Any] | None
    #: Optional per-tool override of the owning server's credential
    #: requirement. Null means "inherit from the owning server's sessions".
    requires_per_identity_credentials: bool | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    @field_validator("server_kind", mode="before")
    @classmethod
    def _coerce_server_kind(cls, value: Any) -> Any:
        return _safe_enum(value, McpServerKind, McpServerKind.mcp)

    @field_validator("server_status", mode="before")
    @classmethod
    def _coerce_server_status(cls, value: Any) -> Any:
        return _safe_enum(value, McpServerStatus, None)

    @field_validator("availability", mode="before")
    @classmethod
    def _coerce_availability(cls, value: Any) -> Any:
        return value if isinstance(value, str) else "available"

    @field_validator("is_available", mode="before")
    @classmethod
    def _coerce_is_available(cls, value: Any) -> Any:
        return value if isinstance(value, bool) else True

    @classmethod
    def __get_validators__(cls):  # noqa: D105
        yield cls.model_validate

    @classmethod
    def from_orm_with_server(cls, tool: Any) -> "McpToolRead":
        obj = cls.model_validate(tool)
        server = _safe_loaded_attr(tool, "server")
        if server is not None:
            obj.server_slug = getattr(server, "slug", None)
            obj.server_name = getattr(server, "name", None)
            kind = _safe_enum(
                getattr(server, "kind", None),
                McpServerKind,
                McpServerKind.mcp,
            )
            status = _safe_enum(
                getattr(server, "status", None), McpServerStatus, None
            )
            obj.server_kind = kind
            obj.server_status = status
            if kind == McpServerKind.api:
                api_op = _safe_loaded_attr(tool, "api_operation")
                op_selected = bool(getattr(api_op, "is_selected", False)) if api_op is not None else False
                available = bool(
                    getattr(tool, "is_active", False)
                    and status == McpServerStatus.active
                    and op_selected
                )
            else:
                available = bool(getattr(tool, "is_active", False))
            obj.availability = "available" if available else "unavailable"
            obj.is_available = available
        else:
            obj.availability = (
                "available" if bool(getattr(tool, "is_active", False)) else "unavailable"
            )
            obj.is_available = obj.availability == "available"
        return obj


class ToolPermissionCreate(BaseModel):
    role_id: uuid.UUID


class ToolPermissionRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tool_id: uuid.UUID
    role_id: uuid.UUID
    created_at: datetime


class SyncResult(BaseModel):
    server_id: uuid.UUID
    tools_added: int
    tools_updated: int
    tools_deactivated: int
    total_active: int
    warnings: list[str] = []


class TestToolRequest(BaseModel):
    """Request to test an MCP tool invocation."""
    
    session_id: uuid.UUID | None = None
    """The MCP session ID to use for authentication. Required for non-passthrough sessions."""
    
    agent_subject: str | None = None
    """Agent identity UUID or username (realm_username) to use for passthrough testing. Required for passthrough sessions. The agent's access token will be retrieved/refreshed and forwarded to the MCP server."""
    
    tool_input: dict[str, Any]
    """The input arguments for the tool."""


class TestToolResponse(BaseModel):
    """Response from testing an MCP tool."""
    
    success: bool
    """Whether the tool invocation succeeded."""
    
    result: dict[str, Any] | None = None
    """The tool result if successful."""
    
    error: str | None = None
    """Error message if failed."""
    
    raw_response: dict[str, Any] | None = None
    """The complete raw response from the MCP server."""
