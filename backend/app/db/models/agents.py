"""SQLAlchemy models for Agent management: AgentRole, AgentIdentity, AgentType, AgentJob."""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.token_health import TokenHealthState, TokenRefreshOutcome
from app.db.session import Base
from app.db.models.mcp_hub import BuiltinKind


# ── Enums ─────────────────────────────────────────────────────────────────────


class AgentIdentityType(str, enum.Enum):
    """Type of OIDC principal representing an agent's credentials."""

    realm_user = "realm_user"
    # Legacy values retained for migration compatibility
    oauth = "oauth"
    service_account = "service_account"
    user_delegate = "user_delegate"


class AgentIdentityKind(str, enum.Enum):
    """What backs an agent identity (the kind discriminator).

    ``provider_backed`` — a principal backed by the tenant's identity
    provider (OIDC). Token, realm and refresh attributes are meaningful.

    ``built_in`` — a token-free, provider-free principal for evaluation and
    internal execution. Every token, realm and refresh attribute stays empty
    and is never written.

    This is *not* ``AgentIdentityType``: that field keeps describing the
    principal flavour of a provider-backed identity and is never overloaded
    as the kind discriminator.
    """

    provider_backed = "provider_backed"
    built_in = "built_in"


class AgentIdentityStatus(str, enum.Enum):
    """Lifecycle status of an agent identity."""

    active = "active"
    suspended = "suspended"
    deprovisioned = "deprovisioned"


class AgentInputType(str, enum.Enum):
    """How an agent accepts input.

    ``text`` was added by the vocabulary simplification amendment: free-text
    input described by a required ``input_description``.
    """

    none = "none"
    typed = "typed"
    conversation = "conversation"
    text = "text"


class AgentOutputType(str, enum.Enum):
    """Declared result type of an agent type (stored in ``output_type``).

    Product/API vocabulary: "declared result type". The column is still named
    ``output_type`` for backward compatibility — do not rename it.

    Simplified vocabulary (operator amendment): ``typed`` and ``text`` are the
    only values a new or edited configuration may hold; ``text`` covers what
    ``markdown`` used to. ``auto``, ``markdown`` and ``json`` are legacy
    values: they are never offered for new or edited configurations and read
    through the adapter as ``text``. They are retained here so existing rows
    stay readable; no value is removed.
    """

    auto = "auto"
    typed = "typed"
    markdown = "markdown"
    text = "text"
    json = "json"


class AgentResultValidationStatus(str, enum.Enum):
    """Contract verdict recorded on a session result envelope.

    ``not_applicable`` covers text, markdown and contract-less JSON results;
    ``valid`` / ``validation_error`` record the outcome of validating a typed
    payload against its resolved data type. Historical sessions predating
    ``unified-agent-io-contract`` keep NULL and read through the adapter.
    """

    not_applicable = "not_applicable"
    valid = "valid"
    validation_error = "validation_error"


class AgentJobStatus(str, enum.Enum):
    """Lifecycle status of an agent job.

    Allowed transitions:
      queued -> running
      running -> completed | failed | terminated | waiting_for_human
      waiting_for_human -> running | terminated | failed
    """

    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    terminated = "terminated"
    waiting_for_human = "waiting_for_human"


class ModelProvider(str, enum.Enum):
    """LLM provider type for a ModelConfig."""

    openai = "openai"
    anthropic = "anthropic"
    litellm_proxy = "litellm_proxy"
    azure_openai = "azure_openai"
    gemini = "gemini"
    mistral = "mistral"
    cohere = "cohere"
    groq = "groq"
    together = "together"
    fireworks = "fireworks"
    perplexity = "perplexity"
    deepseek = "deepseek"


class AgentInstanceStatus(str, enum.Enum):
    """Lifecycle status of a legacy agent instance."""

    created = "created"
    active = "active"
    closed = "closed"
    error = "error"


class AgentPlanStatus(str, enum.Enum):
    """Lifecycle status of an agent plan generation attempt."""

    pending = "pending"
    success = "success"
    failed = "failed"


class GuardrailTokenEnforcementMode(str, enum.Enum):
    """Token budget behavior for non-conversational and automated execution modes."""

    observe = "observe"
    enforce = "enforce"


class GuardrailTokenFallbackMode(str, enum.Enum):
    """Fallback behavior when provider hard token enforcement is unavailable."""

    observe_and_log = "observe_and_log"
    stop_on_next_hard_guardrail = "stop_on_next_hard_guardrail"


class GuardrailConversationalTokenVisibilityMode(str, enum.Enum):
    """Whether conversational token usage snapshots are emitted."""

    enabled = "enabled"
    disabled = "disabled"


class GuardrailConversationalContinuationPolicy(str, enum.Enum):
    """Conversational continuation behavior after token threshold is reached."""

    allow = "allow"


class SessionStopCategory(str, enum.Enum):
    """Session terminal category used for operational triage."""

    functional_failure = "functional_failure"
    guardrail_stop = "guardrail_stop"


class SessionStopReason(str, enum.Enum):
    """Canonical stop-reason taxonomy for runtime/session propagation."""

    cycle_detected = "cycle_detected"
    iteration_limit_exceeded = "iteration_limit_exceeded"
    delegation_depth_exceeded = "delegation_depth_exceeded"
    delegated_steps_exceeded = "delegated_steps_exceeded"
    execution_timeout_exceeded = "execution_timeout_exceeded"
    token_budget_exceeded_non_conversational = "token_budget_exceeded_non_conversational"
    token_guardrail_fallback_applied = "token_guardrail_fallback_applied"
    # Degenerate loop: same tool + same arguments repeated without progress
    # (repeated-identical-call guard). Enabled for all task runs under the
    # skill-scoped lazy tool-loading design.
    repeated_tool_call = "repeated_tool_call"


class AgentTerminationCategory(str, enum.Enum):
    """Normalized termination attribution for runtime dashboards."""

    none = "none"
    user_requested = "user_requested"
    cascade_parent_terminated = "cascade_parent_terminated"
    policy_blocked = "policy_blocked"


class AgentRecursionValidationMode(str, enum.Enum):
    """Recursion validation behavior used by create/update/run prechecks."""

    strict_block = "strict_block"
    warn_only = "warn_only"


class AgentRecursionValidationStatus(str, enum.Enum):
    """Most recent recursion validation result snapshot."""

    pass_ = "pass"
    fail = "fail"


class AgentTokenStatus(str, enum.Enum):
    """Status of the stored OAuth token for an agent identity."""

    active = "active"
    expired = "expired"
    refresh_failed = "refresh_failed"


# ── Role Models ───────────────────────────────────────────────────────────────


class AgentRole(Base):
    """A named permission set granting access to specific SOPs and/or Skills.

    Tenant ownership is mandatory; the NULL-tenant global name variant is
    retired. NOT NULL on ``tenant_id`` is enforced at the database level
    by migration ``b8c9d0e1f2a3``; the ORM column stays nullable for
    legacy paths.
    """

    __tablename__ = "agent_roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agent_roles_tenant_name"),
        Index("ix_agent_roles_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: System-seeded / not user-editable roles (e.g. the cc-assistant role).
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Built-in classification. NULL = user-defined; ``system`` = open built-in;
    #: ``control_center`` = restricted (cc management).
    builtin_kind: Mapped[BuiltinKind | None] = mapped_column(
        Enum(BuiltinKind, name="builtin_kind_enum"),
        nullable=True,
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
    sop_assignments: Mapped[list["AgentRoleSOP"]] = relationship(
        "AgentRoleSOP", back_populates="role", cascade="all, delete-orphan"
    )
    skill_assignments: Mapped[list["AgentRoleSkill"]] = relationship(
        "AgentRoleSkill", back_populates="role", cascade="all, delete-orphan"
    )
    identity_assignments: Mapped[list["AgentRoleIdentity"]] = relationship(
        "AgentRoleIdentity", back_populates="role", cascade="all, delete-orphan"
    )
    mcp_session_assignments: Mapped[list["AgentRoleMcpSession"]] = relationship(
        "AgentRoleMcpSession", back_populates="role", cascade="all, delete-orphan"
    )
    agent_types: Mapped[list["AgentType"]] = relationship(
        "AgentType", back_populates="role"
    )

    def __repr__(self) -> str:
        return f"<AgentRole id={self.id} name={self.name}>"


class AgentRoleSOP(Base):
    """Join table linking an AgentRole to a Sop."""

    __tablename__ = "agent_role_sops"
    __table_args__ = (
        UniqueConstraint("role_id", "sop_id", name="uq_agent_role_sop"),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    sop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sops.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Relationships
    role: Mapped["AgentRole"] = relationship("AgentRole", back_populates="sop_assignments")
    sop: Mapped["Sop"] = relationship("Sop")

    def __repr__(self) -> str:
        return f"<AgentRoleSOP role_id={self.role_id} sop_id={self.sop_id}>"


class AgentRoleSkill(Base):
    """Join table linking an AgentRole to a Skill."""

    __tablename__ = "agent_role_skills"
    __table_args__ = (
        UniqueConstraint("role_id", "skill_id", name="uq_agent_role_skill"),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skills.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Relationships
    role: Mapped["AgentRole"] = relationship("AgentRole", back_populates="skill_assignments")
    skill: Mapped["Skill"] = relationship("Skill")

    def __repr__(self) -> str:
        return f"<AgentRoleSkill role_id={self.role_id} skill_id={self.skill_id}>"


class AgentRoleIdentity(Base):
    """Join table: explicit assignment of an AgentIdentity to an AgentRole.

    This is the authoritative source for identity-role access control.
    Only identities listed here can use the role for agent execution.
    """

    __tablename__ = "agent_role_identities"
    __table_args__ = (
        UniqueConstraint("role_id", "identity_id", name="uq_agent_role_identity"),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    identity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_identities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    # Relationships
    role: Mapped["AgentRole"] = relationship("AgentRole", back_populates="identity_assignments")
    identity: Mapped["AgentIdentity"] = relationship("AgentIdentity", back_populates="role_assignments")

    def __repr__(self) -> str:
        return f"<AgentRoleIdentity role_id={self.role_id} identity_id={self.identity_id}>"


class AgentRoleMcpSession(Base):
    """Join table: explicit assignment of an MCP Session to an AgentRole.

    Each role can have at most one session per MCP server (enforced by constraint).
    This provides the MCP resource context (credentials, project IDs, etc.) when
    agents execute with this role.
    """

    __tablename__ = "agent_role_mcp_sessions"
    __table_args__ = (
        UniqueConstraint("role_id", "server_id", name="uq_agent_role_mcp_session_server"),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_roles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    mcp_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_sessions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Denormalized for constraint: which MCP server this session belongs to
    server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_servers.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    # Relationships
    role: Mapped["AgentRole"] = relationship("AgentRole", back_populates="mcp_session_assignments")
    mcp_session: Mapped["McpSession"] = relationship("McpSession")
    server: Mapped["McpServer"] = relationship("McpServer")

    def __repr__(self) -> str:
        return f"<AgentRoleMcpSession role_id={self.role_id} session_id={self.mcp_session_id}>"


# ── Identity Model ────────────────────────────────────────────────────────────


class AgentIdentity(Base):
    """A first-class agent principal — either provider-backed or built-in.

    Two kinds share this one record shape, discriminated by
    ``identity_kind``:

    * ``provider_backed`` — an OIDC principal representing an agent's
      credentials in the tenant's identity provider.
    * ``built_in`` — a token-free, provider-free principal (evaluation and
      internal execution) with full parity on roles, agent-type bindings and
      execution/audit history.

    Provider-backed-only attributes
    -------------------------------
    The token, realm and refresh attributes — ``identity_type``,
    ``realm_name``, ``realm_username``, ``access_token``, ``refresh_token``,
    ``token_expires_at``, ``encrypted_refresh_token``,
    ``last_token_refresh_at``, ``refresh_token_expires_at``,
    ``last_token_refresh_outcome``, ``token_health_state``,
    ``token_status``, ``client_id`` and ``auth_provider`` — are only
    meaningful for a ``provider_backed`` identity. For a ``built_in``
    identity they stay empty and are never written.

    Delete restriction
    ------------------
    An identity may not be deleted while any ``AgentType`` still references
    it (``AgentType.identity_id``); the tenant retires it through the
    lifecycle ``status`` instead.

    Tenant ownership is mandatory; the NULL-tenant global name variant is
    retired. NOT NULL on ``tenant_id`` is enforced at the database level
    by migration ``b8c9d0e1f2a3``; the ORM column stays nullable for
    legacy paths.
    """

    __tablename__ = "agent_identities"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agent_identities_tenant_name"),
        Index("ix_agent_identities_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Kind discriminator. Every pre-existing row is ``provider_backed``; a
    #: missing value is read as ``provider_backed``. Never NULL.
    identity_kind: Mapped[AgentIdentityKind] = mapped_column(
        Enum(AgentIdentityKind, name="agent_identity_kind_enum"),
        nullable=False,
        default=AgentIdentityKind.provider_backed,
        server_default=AgentIdentityKind.provider_backed.value,
    )
    identity_type: Mapped[AgentIdentityType] = mapped_column(
        Enum(AgentIdentityType, name="agent_identity_type_enum"), nullable=False
    )
    # ── Provider-backed-only attributes ───────────────────────────────────
    # The fields below are meaningful for ``identity_kind = provider_backed``
    # only. A ``built_in`` identity leaves all of them empty; none is ever
    # written for it.
    # OAuth agent realm fields (used when identity_type = realm_user)
    realm_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    realm_username: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # AES-256 encrypted OAuth tokens (nullable until OAuth flow completes)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Encrypted refresh token for automatic token renewal (agent-runtime-security-segregation)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_token_refresh_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Token expiry health tracking (token-expiry-alerting)
    refresh_token_expires_at: Mapped[datetime | None] = mapped_column(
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
    token_status: Mapped[AgentTokenStatus | None] = mapped_column(
        Enum(AgentTokenStatus, name="agent_token_status_enum"), nullable=True
    )
    # Legacy fields (kept for backward compatibility with existing records)
    client_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    auth_provider: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[AgentIdentityStatus] = mapped_column(
        Enum(AgentIdentityStatus, name="agent_identity_status_enum"),
        nullable=False,
        default=AgentIdentityStatus.active,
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
    agent_types: Mapped[list["AgentType"]] = relationship(
        "AgentType", back_populates="identity"
    )
    role_assignments: Mapped[list["AgentRoleIdentity"]] = relationship(
        "AgentRoleIdentity", back_populates="identity", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<AgentIdentity id={self.id} name={self.name} status={self.status}>"


# ── ModelConfig ──────────────────────────────────────────────────────────────


class ModelConfig(Base):
    """LLM provider configuration: credentials and endpoint for a specific provider.

    Tenant ownership is mandatory; the NULL-tenant global display-name
    variant is retired. NOT NULL on ``tenant_id`` is enforced at the
    database level by migration ``b8c9d0e1f2a3``; the ORM column stays
    nullable for legacy paths.
    """

    __tablename__ = "model_configs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "display_name", name="uq_model_configs_tenant_display_name"),
        Index("ix_model_configs_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    provider_type: Mapped[ModelProvider] = mapped_column(
        Enum(ModelProvider, name="model_provider_enum"), nullable=False
    )
    api_base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # AES-256 encrypted JSON of provider-specific API credentials (e.g., {"api_key": "..."})
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Allowlist of model IDs available through this config (empty = all models allowed by provider)
    enabled_models: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Vendor-level enable/disable toggle (Phase 3.8). When true, every
    # ModelAvailability row for this vendor cascades to is_disabled=True and
    # disabled_reason=vendor_cascaded. Pre-execution availability checks
    # block dispatch on the cascaded models.
    is_disabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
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

    def __repr__(self) -> str:
        return (
            f"<ModelConfig id={self.id} display_name={self.display_name} "
            f"provider_type={self.provider_type} is_disabled={self.is_disabled}>"
        )


# ── AgentType ─────────────────────────────────────────────────────────────────


class AgentType(Base):
    """Definition of an agent: role, identity, model binding, and input/output configuration.

    Tenant ownership is mandatory; bindings (skills, SOPs, input/output data
    type) resolve within the same tenant only, and A2A delegation names
    resolve by ``(tenant, name)``. NOT NULL on ``tenant_id`` is enforced
    at the database level by migration ``b8c9d0e1f2a3``; the ORM column
    stays nullable for legacy paths.

    Declared result type
    --------------------
    The stored column is still ``output_type``; in product/API terms it is the
    **declared result type** (``text``, ``markdown``, ``json``, ``typed``).
    It is not renamed here to avoid a flag day; the read adapter normalises the
    legacy ``auto`` value and validates the typed↔data-type invariant on save.
    """

    __tablename__ = "agent_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agent_types_tenant_name"),
        Index("ix_agent_types_tenant_id", "tenant_id"),
        Index("ix_agent_types_input_data_type_id", "input_data_type_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Identity and role
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_identities.id", ondelete="SET NULL"),
        nullable=True,
    )
    role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_roles.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Model identifier — a provider-scoped model name (e.g., "gpt-4o") resolved by ModelBindingLayer
    # to a ModelConfig that lists it in its enabled_models allowlist.
    model_id: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Instruction and I/O configuration
    system_instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_type: Mapped[AgentInputType] = mapped_column(
        Enum(AgentInputType, name="agent_input_type_enum"),
        nullable=False,
        default=AgentInputType.none,
    )
    input_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: Free-text input description (required when ``input_type='text'``) —
    #: explains what the caller must provide; appended to the system prompt.
    input_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_type: Mapped[AgentOutputType] = mapped_column(
        Enum(AgentOutputType, name="agent_output_type_enum"),
        nullable=False,
        default=AgentOutputType.auto,
    )
    output_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Typed output data type reference (non-conversational agents)
    output_data_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_data_types.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Optional input contract (non-conversational agents). Null keeps the
    # free-prompt behaviour; the assigned data type must resolve in the same
    # tenant (reference error otherwise, enforced by the service layer).
    input_data_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_data_types.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Guardrail policy profile (owned by Control Center and resolved by runtime context)
    guardrail_max_iterations: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=10,
    )
    guardrail_max_delegation_depth: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
    )
    guardrail_max_delegated_steps: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=20,
    )
    guardrail_execution_timeout_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=300,
    )
    guardrail_token_budget: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    guardrail_token_enforcement_mode: Mapped[GuardrailTokenEnforcementMode] = mapped_column(
        Enum(GuardrailTokenEnforcementMode, name="guardrail_token_enforcement_mode_enum"),
        nullable=False,
        default=GuardrailTokenEnforcementMode.observe,
    )
    guardrail_token_fallback_mode: Mapped[GuardrailTokenFallbackMode] = mapped_column(
        Enum(GuardrailTokenFallbackMode, name="guardrail_token_fallback_mode_enum"),
        nullable=False,
        default=GuardrailTokenFallbackMode.observe_and_log,
    )
    guardrail_conversational_token_visibility_mode: Mapped[
        GuardrailConversationalTokenVisibilityMode
    ] = mapped_column(
        Enum(
            GuardrailConversationalTokenVisibilityMode,
            name="guardrail_conversational_token_visibility_mode_enum",
        ),
        nullable=False,
        default=GuardrailConversationalTokenVisibilityMode.enabled,
    )
    guardrail_conversational_continuation_policy: Mapped[
        GuardrailConversationalContinuationPolicy
    ] = mapped_column(
        Enum(
            GuardrailConversationalContinuationPolicy,
            name="guardrail_conversational_continuation_policy_enum",
        ),
        nullable=False,
        default=GuardrailConversationalContinuationPolicy.allow,
    )
    recursion_validation_mode: Mapped[AgentRecursionValidationMode] = mapped_column(
        Enum(AgentRecursionValidationMode, name="agent_recursion_validation_mode_enum"),
        nullable=False,
        default=AgentRecursionValidationMode.strict_block,
        server_default=AgentRecursionValidationMode.strict_block.value,
    )
    last_recursion_validation_status: Mapped[AgentRecursionValidationStatus | None] = mapped_column(
        Enum(
            AgentRecursionValidationStatus,
            name="agent_last_recursion_validation_status_enum",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=True,
    )
    last_recursion_validation_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # System-provided agent types (e.g. the Control Center Assistant) are
    # surfaced specially in the UI and protected from user edit/delete,
    # mirroring the ``Skill.is_system`` / ``Role.is_system`` convention.
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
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
    #: Last impacting configuration change (agent row fields, bindings, bound
    #: SOP/skill content, role content/bindings, input/output data types and
    #: their children). PUSH-STAMPED by ``AgentConfigChangeService`` at the
    #: write path so plan staleness is a cheap timestamp comparison on reads —
    #: never a traversal of the whole config surface.
    config_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    # Relationships
    identity: Mapped["AgentIdentity | None"] = relationship(
        "AgentIdentity", back_populates="agent_types"
    )
    role: Mapped["AgentRole | None"] = relationship(
        "AgentRole", back_populates="agent_types"
    )
    sop_bindings: Mapped[list["AgentTypeSopBinding"]] = relationship(
        "AgentTypeSopBinding", back_populates="agent_type", cascade="all, delete-orphan"
    )
    skill_bindings: Mapped[list["AgentTypeSkillBinding"]] = relationship(
        "AgentTypeSkillBinding", back_populates="agent_type", cascade="all, delete-orphan"
    )
    instances: Mapped[list["AgentInstance"]] = relationship(
        "AgentInstance", back_populates="agent_type", cascade="all, delete-orphan"
    )
    jobs: Mapped[list["AgentJob"]] = relationship(
        "AgentJob", back_populates="agent_type", cascade="all, delete-orphan"
    )
    plan: Mapped["AgentPlan | None"] = relationship(
        "AgentPlan", back_populates="agent_type", uselist=False, cascade="all, delete-orphan"
    )
    output_data_type: Mapped["AgentDataType | None"] = relationship(
        "AgentDataType", back_populates="agent_types", foreign_keys=[output_data_type_id]
    )
    input_data_type: Mapped["AgentDataType | None"] = relationship(
        "AgentDataType", back_populates="input_agent_types", foreign_keys=[input_data_type_id]
    )
    # Third-party integration: clients that grant access to this type's input interface.
    clients: Mapped[list["AgentClient"]] = relationship(
        "AgentClient", back_populates="agent_type", cascade="all, delete-orphan"
    )
    # Software 3.0: scripts owned by this agent type (script inherits its identity/permissions)
    script_definitions: Mapped[list["ScriptDefinition"]] = relationship(
        "ScriptDefinition",
        back_populates="agent_type",
        cascade="all, delete-orphan",
        foreign_keys="ScriptDefinition.agent_type_id",
    )
    # Software 3.0 two-layer plan model: optimized plans authored for this type
    optimized_plans: Mapped[list["OptimizedImplementationPlan"]] = relationship(
        "OptimizedImplementationPlan",
        back_populates="agent_type",
        cascade="all, delete-orphan",
        foreign_keys="OptimizedImplementationPlan.agent_type_id",
    )

    def __repr__(self) -> str:
        return f"<AgentType id={self.id} name={self.name}>"


# ── AgentType Binding Join Tables ─────────────────────────────────────────────


class AgentTypeSopBinding(Base):
    """Join entity linking an AgentType to a Sop with ordering."""

    __tablename__ = "agent_type_sop_bindings"
    __table_args__ = (
        UniqueConstraint("agent_type_id", "sop_id", name="uq_agent_type_sop_binding"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    agent_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    sop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sops.id", ondelete="CASCADE"),
        nullable=False,
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    agent_type: Mapped["AgentType"] = relationship("AgentType", back_populates="sop_bindings")
    sop: Mapped["Sop"] = relationship("Sop")

    def __repr__(self) -> str:
        return f"<AgentTypeSopBinding agent_type_id={self.agent_type_id} sop_id={self.sop_id}>"


class AgentTypeSkillBinding(Base):
    """Join entity linking an AgentType to a Skill with ordering."""

    __tablename__ = "agent_type_skill_bindings"
    __table_args__ = (
        UniqueConstraint("agent_type_id", "skill_id", name="uq_agent_type_skill_binding"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    agent_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("skills.id", ondelete="CASCADE"),
        nullable=False,
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    agent_type: Mapped["AgentType"] = relationship("AgentType", back_populates="skill_bindings")
    skill: Mapped["Skill"] = relationship("Skill")

    def __repr__(self) -> str:
        return f"<AgentTypeSkillBinding agent_type_id={self.agent_type_id} skill_id={self.skill_id}>"


# ── AgentInstance (legacy — superseded by AgentJob in Phase 5) ───────────────


class AgentInstance(Base):
    """Legacy runtime instance of an AgentType. Superseded by AgentJob in Phase 5."""

    __tablename__ = "agent_instances"
    __table_args__ = (
        Index("ix_agent_instances_tenant_id", "tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    agent_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_types.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[AgentInstanceStatus] = mapped_column(
        Enum(AgentInstanceStatus, name="agent_instance_status_enum"),
        nullable=False,
        default=AgentInstanceStatus.created,
    )
    # Session handle token returned to the caller
    session_handle: Mapped[str] = mapped_column(
        String(200), nullable=False, unique=True, default=lambda: str(uuid.uuid4())
    )
    # External caller identifier
    initiator_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    agent_type: Mapped["AgentType"] = relationship("AgentType", back_populates="instances")

    def __repr__(self) -> str:
        return f"<AgentInstance id={self.id} type_id={self.agent_type_id} status={self.status}>"


# ── AgentJob ──────────────────────────────────────────────────────────────────


class AgentJob(Base):
    """Tracks a single agent execution session from submission through completion.

    Result envelope
    ---------------
    ``output_data`` is the result **payload**; ``result_type`` records the
    declared result type as it was at execution time (so a later edit of the
    agent type cannot retroactively change what a past result was) and
    ``result_validation_status`` records the contract verdict for every result,
    including those with no typed output record.

    Both are nullable: rows recorded before ``unified-agent-io-contract`` keep
    NULL and are read through the single legacy adapter (which resolves the
    declared type from the agent type, normalising ``auto``). They are never
    rewritten by the migration.
    """

    __tablename__ = "agent_jobs"
    __table_args__ = (
        Index("ix_agent_jobs_tenant_id", "tenant_id"),
        Index(
            "ix_agent_jobs_tenant_id_result_type",
            "tenant_id",
            "result_type",
        ),
        Index(
            "ix_agent_jobs_tenant_id_result_validation_status",
            "tenant_id",
            "result_validation_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    agent_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_types.id", ondelete="CASCADE"), nullable=False
    )
    triggered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="SET NULL"), nullable=True
    )
    # Third-party client invocation provenance (integration gateway).
    # Null for user/schedule-triggered jobs.
    triggered_by_client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_clients.id", ondelete="SET NULL"),
        nullable=True,
    )
    parent_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_jobs.id", ondelete="SET NULL"), nullable=True
    )
    root_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_jobs.id", ondelete="SET NULL"), nullable=True
    )
    delegation_depth: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    model_guardrail_configuration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("model_guardrail_configurations.id", ondelete="SET NULL"),
        nullable=True,
    )
    terminated_by_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("termination_requests.id", ondelete="SET NULL"), nullable=True
    )
    # Convenience FK link to the typed output record for this session
    output_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_outputs.id", ondelete="SET NULL"),
        nullable=True,
    )
    termination_category: Mapped[AgentTerminationCategory] = mapped_column(
        Enum(AgentTerminationCategory, name="agent_termination_category_enum"),
        nullable=False,
        default=AgentTerminationCategory.none,
        server_default=AgentTerminationCategory.none.value,
    )
    input_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    @property
    def is_optimization(self) -> bool:
        """True for the dedicated optimization command run (not a business run).

        The marker lives in ``input_data['__command']`` (set by the optimize
        trigger); exposing it as a property lets list/detail schemas flag
        optimization sessions without leaking the raw mission prompt.
        """
        data = self.input_data
        return isinstance(data, dict) and data.get("__command") == "optimize-and-verify"

    status: Mapped[AgentJobStatus] = mapped_column(
        Enum(AgentJobStatus, name="agent_job_status_enum"),
        nullable=False,
        default=AgentJobStatus.queued,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    output_data: Mapped[dict | str | list | None] = mapped_column(JSON, nullable=True)
    # Declared result type as recorded at execution time. NULL only for rows
    # recorded before unified-agent-io-contract (read through the adapter).
    result_type: Mapped[AgentOutputType | None] = mapped_column(
        Enum(AgentOutputType, name="agent_output_type_enum"),
        nullable=True,
    )
    # Contract verdict for this result; NULL only for pre-change rows.
    result_validation_status: Mapped[AgentResultValidationStatus | None] = mapped_column(
        Enum(
            AgentResultValidationStatus,
            name="agent_result_validation_status_enum",
        ),
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stop_category: Mapped[SessionStopCategory | None] = mapped_column(
        Enum(SessionStopCategory, name="agent_job_stop_category_enum"),
        nullable=True,
    )
    stop_reason: Mapped[SessionStopReason | None] = mapped_column(
        Enum(SessionStopReason, name="agent_job_stop_reason_enum"),
        nullable=True,
    )
    stop_details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Ordered message thread for conversational sessions: [{"role": "user"|"assistant"|"tool", "content": "..."}]
    conversation_history: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    agent_type: Mapped["AgentType"] = relationship("AgentType", back_populates="jobs")
    output: Mapped["AgentOutput | None"] = relationship(
        "AgentOutput", back_populates="agent_jobs", foreign_keys=[output_id]
    )
    intervene_requests: Mapped[list["InterveneRequest"]] = relationship(
        "InterveneRequest", back_populates="agent_session", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<AgentJob id={self.id} type_id={self.agent_type_id} status={self.status}>"


# ── AgentPromptLog ────────────────────────────────────────────────────────────


class AgentPromptLog(Base):
    """Captures the full system instruction and user prompt before the first LLM call.

    Written by AgentRuntimeExecutor once per session immediately before the first
    Reason phase.  Enables complete auditability of what was sent to the LLM.
    """

    __tablename__ = "execution_logs"
    __table_args__ = (
        Index("ix_execution_logs_session_id", "session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    system_instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    logged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<AgentPromptLog id={self.id} session_id={self.session_id}>"


# ── AgentPlan ─────────────────────────────────────────────────────────────────


class AgentPlan(Base):
    """Stores the most recent LLM-generated implementation plan for an agent type."""

    __tablename__ = "agent_plans"
    __table_args__ = (
        UniqueConstraint("agent_type_id", name="uq_agent_plans_agent_type_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    agent_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_types.id", ondelete="CASCADE"),
        nullable=False,
    )
    plan_steps: Mapped[list | None] = mapped_column(JSON, nullable=True)
    topology: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Execution semantics (product decision): plan-generation LLM marks the
    # plan fully_scripted when no/typed input AND a SINGLE script can achieve
    # the requirement end-to-end. Only then does the dispatcher serve the
    # compiled script directly (zero-LLM software mode).
    fully_scripted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    generation_status: Mapped[AgentPlanStatus] = mapped_column(
        Enum(AgentPlanStatus, name="agent_plan_status_enum"), nullable=False
    )
    generation_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    agent_config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(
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
    agent_type: Mapped["AgentType"] = relationship(
        "AgentType", back_populates="plan"
    )
    # Software 3.0 lineage: script definitions compiled from this plan (G1)
    script_definitions: Mapped[list["ScriptDefinition"]] = relationship(
        "ScriptDefinition",
        back_populates="source_plan",
        foreign_keys="ScriptDefinition.source_plan_id",
    )
    # Software 3.0 two-layer plan model: optimized plans generated from this base plan
    optimized_plans: Mapped[list["OptimizedImplementationPlan"]] = relationship(
        "OptimizedImplementationPlan",
        back_populates="base_plan",
        cascade="all, delete-orphan",
        foreign_keys="OptimizedImplementationPlan.agent_plan_id",
    )

    def __repr__(self) -> str:
        return f"<AgentPlan id={self.id} agent_type_id={self.agent_type_id} status={self.generation_status}>"


# ── A2A Session Link Model ────────────────────────────────────────────────────


class A2ASessionStatus(str, enum.Enum):
    """Lifecycle status of an A2A session link."""

    active = "active"
    completed = "completed"
    failed = "failed"


class AgentA2ASession(Base):
    """Tracks A2A (Agent-to-Agent) communication sessions linking requester and receiver agents.

    Used to maintain shared session context across delegation steps and manage cleanup
    of dynamically provisioned receiver agents.
    """

    __tablename__ = "agent_a2a_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    requester_instance_id: Mapped[str] = mapped_column(String(200), nullable=False)
    receiver_instance_id: Mapped[str] = mapped_column(String(200), nullable=False)
    receiver_is_dynamic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    session_link_id: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    status: Mapped[A2ASessionStatus] = mapped_column(
        Enum(A2ASessionStatus, name="a2a_session_status_enum"),
        nullable=False,
        default=A2ASessionStatus.active,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    disconnect_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("ix_agent_a2a_sessions_requester", "requester_instance_id"),
        Index("ix_agent_a2a_sessions_receiver", "receiver_instance_id"),
        Index("ix_agent_a2a_sessions_tenant_id", "tenant_id"),
    )

    def __repr__(self) -> str:
        return f"<AgentA2ASession id={self.id} requester={self.requester_instance_id} receiver={self.receiver_instance_id} status={self.status}>"


# Resolve forward references
from app.db.models.skills import Skill, Sop  # noqa: E402, F401
