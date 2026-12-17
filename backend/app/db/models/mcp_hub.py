"""SQLAlchemy models for MCP Hub: McpServer, McpSession, McpTool, ToolPermission."""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.token_health import TokenHealthState, TokenRefreshOutcome
from app.db.session import Base


class McpServerKind(str, enum.Enum):
    """Source kind of a shared tool server.

    ``mcp`` — a native MCP server. ``api`` — a REST API integration; its
    outbound call target is the active version's ``base_url`` snapshot (see
    ``ApiIntegrationVersion``), while the tool server's own ``base_url`` is a
    display mirror updated on activation/rollback only.
    """

    mcp = "mcp"
    api = "api"


class McpServerStatus(str, enum.Enum):
    """Lifecycle/connection status of a shared tool server.

    MCP servers use ``active`` / ``inactive`` / ``error``. ``draft`` is used by
    API integrations only (a draft integration exposes nothing).
    """

    draft = "draft"
    active = "active"
    inactive = "inactive"
    error = "error"


class BuiltinKind(str, enum.Enum):
    """Classification of a platform-built-in component.

    ``system`` — built-in, open: the Utility (formerly System) and Decision
    MCP entities and their related skills/SOPs/roles.
    ``control_center`` — built-in, restricted: the Control Center MCP entity
    and the cc-assistant role / routing SOP / module skills.
    A NULL column value means user-defined.
    """

    system = "system"
    control_center = "control_center"


# FIX-20261101-090438 — slugs that denote SYSTEM-MANAGED MCP entities.
# This is the existing marking convention (the virtual "utility"/"decision"
# entities are recognised by slug; creating rows with these slugs is
# blocked by the router).  The per-tenant Control Center entity (``cc``,
# seeded by assistant_seeder) is the only DB-backed member: it cannot be
# edited, deleted, synced, OAuth-configured, and supports NO sessions —
# the seeder is its only writer; access flows through role/skill grants.
SYSTEM_MANAGED_SERVER_SLUGS = frozenset({"utility", "decision", "cc"})


class McpServer(Base):
    """A registered external tool server.

    Tenant ownership is mandatory (strict tenant isolation): every server
    belongs to exactly one tenant and ``slug`` is unique **per tenant**
    (business identity is ``(tenant_id, slug)``) — the platform-wide slug
    uniqueness was retired. The ORM column stays nullable for legacy
    code paths; the database enforces NOT NULL via migration
    ``b8c9d0e1f2a3`` after NULL-tenant rows are adopted into the root
    tenant.
    """

    __tablename__ = "mcp_servers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_mcp_servers_tenant_slug"),
        Index("ix_mcp_servers_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Source-kind discriminator (shared tool registry across MCP servers and
    #: API integrations). Existing rows default to ``mcp``.
    kind: Mapped[McpServerKind] = mapped_column(
        Enum(McpServerKind, name="mcp_server_kind_enum"),
        nullable=False,
        default=McpServerKind.mcp,
        server_default=McpServerKind.mcp.value,
    )
    #: Built-in classification (platform-provided entities). NULL = user-defined.
    #: ``system`` = Utility/Decision entities (open); ``control_center`` = the
    #: Control Center entity (restricted). Backfilled from slug at migration time.
    builtin_kind: Mapped[BuiltinKind | None] = mapped_column(
        Enum(BuiltinKind, name="builtin_kind_enum"),
        nullable=True,
    )
    #: For ``kind=api`` this is a display mirror updated on activation/rollback;
    #: the authoritative call target is the active version's ``base_url``.
    base_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    # OAuth configuration for server-level authentication (auto-discovered or
    # manually configured). Holds NON-SECRET discovery parameters only
    # (authorisation/token endpoint, client identifier, scopes, grant type) —
    # the confidential client secret lives in
    # ``encrypted_oauth_client_secret``, never in this blob.
    oauth_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Protected (envelope) OAuth client secret bound to this server record.
    # Never plaintext, never returned to a client — write-only at the API.
    encrypted_oauth_client_secret: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    status: Mapped[McpServerStatus] = mapped_column(
        Enum(McpServerStatus, name="mcp_server_status_enum"),
        nullable=False,
        default=McpServerStatus.active,
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    sessions: Mapped[list["McpSession"]] = relationship(
        "McpSession", back_populates="server", cascade="all, delete-orphan"
    )
    tools: Mapped[list["McpTool"]] = relationship(
        "McpTool", back_populates="server", cascade="all, delete-orphan"
    )
    #: One-to-one API-integration profile (present only for ``kind=api``).
    profile: Mapped["ApiIntegrationProfile | None"] = relationship(
        "ApiIntegrationProfile",
        back_populates="tool_server",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<McpServer id={self.id} slug={self.slug} kind={self.kind}>"


class McpSessionAuthType(str, enum.Enum):
    """How credentials are provided for an MCP session."""

    api_key = "api_key"
    bearer_token = "bearer_token"
    basic_auth = "basic_auth"
    oauth2 = "oauth2"
    none = "none"
    passthrough = "passthrough"


class CredentialRequirement(str, enum.Enum):
    """How an MCP server/session expects to be given credentials.

    This is a *configuration-time declaration*: it is written once when the
    session is configured and read only by the save-time binding guard. It is
    never inferred at run time and never derived from a live call.

    ``platform_held`` — the platform holds the credential (API key, bearer
        token, basic auth, or a stored and platform-refreshed OAuth2 token).
    ``per_identity`` — the credential must belong to the executing identity
        (``passthrough`` forwards the agent's own token); a built-in identity
        cannot satisfy it.
    ``none`` — the server needs no credential at all.
    """

    platform_held = "platform_held"
    per_identity = "per_identity"
    none = "none"


class McpSession(Base):
    """A named connection configuration on an MCP server with encrypted credentials.

    Structurally unchanged and shared: sessions on a ``kind=api`` tool server
    are integration-level and shared across all versions (never versioned).
    For API integrations the allowed ``auth_type`` subset is ``api_key``,
    ``bearer_token``, ``basic_auth`` and ``none`` (enforced at the service
    layer); ``oauth2`` and ``passthrough`` remain MCP-only.

    ``credential_requirement`` is the authoritative, configuration-time
    declaration of how the server expects credentials. It is written once when
    the session is configured (defaulted from ``auth_type`` when a client omits
    it) and read only by the save-time binding guard — never inferred at run
    time. Only ``passthrough`` is per-identity; stored credentials (including
    OAuth2) are platform-held.
    """

    __tablename__ = "mcp_sessions"
    __table_args__ = (
        UniqueConstraint("server_id", "name", name="uq_mcp_session_server_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_servers.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_type: Mapped[McpSessionAuthType] = mapped_column(
        Enum(McpSessionAuthType, name="mcp_session_auth_type_enum"),
        nullable=False,
        default=McpSessionAuthType.api_key,
    )
    #: Authoritative configuration-time credential declaration. Defaults to
    #: ``platform_held``; existing rows are backfilled from ``auth_type`` at
    #: migration time. Never inferred at run time.
    credential_requirement: Mapped[CredentialRequirement] = mapped_column(
        Enum(CredentialRequirement, name="credential_requirement_enum"),
        nullable=False,
        default=CredentialRequirement.platform_held,
        server_default=CredentialRequirement.platform_held.value,
    )
    # AES-256 encrypted credential payload (JSON blob)
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional binding to an agent identity or role
    identity_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Structured binding info for agent identity/role (extends identity_subject)
    identity_binding: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Session-specific credential configuration (field shape, required keys)
    credential_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # OAuth token expiry tracking
    oauth_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    oauth_refresh_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Token expiry health tracking (token-expiry-alerting)
    last_token_refresh_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_token_refresh_outcome: Mapped[TokenRefreshOutcome | None] = mapped_column(
        Enum(
            TokenRefreshOutcome,
            name="token_refresh_outcome_enum",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=True,
    )
    token_health_state: Mapped[TokenHealthState | None] = mapped_column(
        Enum(TokenHealthState, name="token_health_state_enum"), nullable=True
    )
    #: Non-secret OAuth metadata only (token endpoint, client identifier,
    #: scopes, expiry hints). The confidential client secret lives in
    #: ``encrypted_oauth_client_secret``, never in this blob.
    oauth_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Protected (envelope) OAuth client secret bound to this session record.
    # Never plaintext, never returned to a client.
    encrypted_oauth_client_secret: Mapped[str | None] = mapped_column(
        Text, nullable=True
    )
    # OAuth re-auth state (unrecoverable refresh failures)
    requires_reauth: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_refresh_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    server: Mapped["McpServer"] = relationship("McpServer", back_populates="sessions")

    def __repr__(self) -> str:
        return f"<McpSession id={self.id} name={self.name} server_id={self.server_id}>"


class McpTool(Base):
    """A tool in the shared registry, namespaced under the server slug.

    Source kind is derived from the owning tool server's ``kind``. For API
    integrations, a tool row is stable per integration + operation identity
    across versions: ``api_operation_id`` points at the operation row in the
    **active version** (re-pointed on activation/rollback, cleared when the
    operation is absent) and hidden tools keep their row, permission grants
    and skill bindings. ``server_id`` remains mandatory for both kinds.

    Carries a denormalized ``tenant_id`` (defense in depth — tool lookups
    in hot paths do not need to join through the server to prove tenant
    containment). The server remains the source of truth; the tool's
    tenant always equals its server's tenant (kept consistent by tool
    sync). NOT NULL is enforced at the database level by migration
    ``b8c9d0e1f2a3``; the ORM column stays nullable for legacy paths.
    """

    __tablename__ = "mcp_tools"
    __table_args__ = (
        UniqueConstraint("server_id", "name", name="uq_mcp_tool_server_name"),
        UniqueConstraint(
            "api_operation_id", name="uq_mcp_tools_api_operation_id"
        ),
        Index("ix_mcp_tools_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_servers.id", ondelete="CASCADE"), nullable=False
    )
    #: Optional link to the active version's operation row for API-integration
    #: tools (unset for MCP tools). ``SET NULL`` so removing a version/catalogue
    #: row never cascades away the stable tool row (and its grants/bindings).
    api_operation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "api_operations.id",
            ondelete="SET NULL",
            name="fk_mcp_tools_api_operation_id",
        ),
        nullable=True,
    )
    # Denormalized tenant binding — must always equal the owning server's tenant.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    # Namespaced name: "{slug}/{tool_name}"
    name: Mapped[str] = mapped_column(String(400), nullable=False)
    # Original tool name on the server
    original_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON Schema for the tool's input parameters
    input_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: Optional per-tool override of the owning server's credential
    #: requirement. NULL means "inherit from the owning server's sessions".
    #: A configuration-time declaration only — never inferred at run time.
    requires_per_identity_credentials: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    server: Mapped["McpServer"] = relationship("McpServer", back_populates="tools")
    api_operation: Mapped["ApiOperation | None"] = relationship(
        "ApiOperation",
        back_populates="projected_tool",
        foreign_keys=[api_operation_id],
    )
    permissions: Mapped[list["ToolPermission"]] = relationship(
        "ToolPermission", back_populates="tool", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<McpTool id={self.id} name={self.name}>"


class ToolPermission(Base):
    """Grants a Role or Identity access to a specific MCP tool."""

    __tablename__ = "tool_permissions"
    __table_args__ = (
        UniqueConstraint("tool_id", "role_id", name="uq_tool_permission_tool_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_tools.id", ondelete="CASCADE"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    tool: Mapped["McpTool"] = relationship("McpTool", back_populates="permissions")
    role: Mapped["Role"] = relationship("Role")

    def __repr__(self) -> str:
        return f"<ToolPermission id={self.id} tool_id={self.tool_id} role_id={self.role_id}>"


# Import Role here to avoid circular imports at module load time
from app.db.models.identity import Role  # noqa: E402, F401
