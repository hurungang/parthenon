"""SQLAlchemy models for API Integrations: profile, versions, operations.

API integrations live on the shared tool-server identity (``McpServer.kind ==
"api"``) and inherit tenant ownership through it — none of these entities
carries its own tenant column. A profile is attached one-to-one to the tool
server; versions are ordered snapshots of an OpenAPI 3.x specification with a
version-scoped full operation catalogue. At most one version is active, pointed
to by ``ApiIntegrationProfile.active_version_id``.

Spec documents, version snapshots and base URLs never hold credentials; API
sessions remain the shared ``McpSession`` rows on the tool server.
"""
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
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


# ── Enums ─────────────────────────────────────────────────────────────────────


class ApiVersionStatus(str, enum.Enum):
    """Lifecycle status of an integration version.

    ``draft`` — never activated or saved awaiting activation; ``active`` — the
    single active version for the profile; ``inactive`` — previously active,
    superseded by another activation.
    """

    draft = "draft"
    active = "active"
    inactive = "inactive"


class ApiSpecSourceFormat(str, enum.Enum):
    """Format of the uploaded OpenAPI specification document."""

    json = "json"
    yaml = "yaml"


class ApiSpecParseStatus(str, enum.Enum):
    """Validation outcome recorded on a stored version.

    ``invalid`` is a validator-level value only and is never persisted: invalid
    specifications are rejected before any version exists.
    """

    valid = "valid"
    valid_with_warnings = "valid_with_warnings"
    invalid = "invalid"


class HttpMethod(str, enum.Enum):
    """HTTP method of a catalogue operation."""

    get = "get"
    post = "post"
    put = "put"
    patch = "patch"
    delete = "delete"
    head = "head"
    options = "options"


class ApiOperationSyncStatus(str, enum.Enum):
    """Projection state of a catalogue operation.

    ``active`` — version is active and operation is selected (tool projected
    active); ``pending`` — selected on a non-active version, awaiting
    activation; ``inactive`` — not projected. There is no ``removed`` state:
    an operation absent from a version simply has no row in that version.
    """

    pending = "pending"
    active = "active"
    inactive = "inactive"


# ── ApiIntegrationProfile ─────────────────────────────────────────────────────


class ApiIntegrationProfile(Base):
    """One-to-one API-integration profile attached to a ``kind=api`` tool server.

    Business identity, slug, name, description, lifecycle status and tenant
    ownership come from the owning ``McpServer``. ``active_version_id`` is the
    authoritative pointer to the single active version (null until the first
    activation); spec title/version metadata are read from that version rather
    than duplicated here.
    """

    __tablename__ = "api_integration_profiles"
    __table_args__ = (
        UniqueConstraint(
            "tool_server_id", name="uq_api_integration_profiles_tool_server_id"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tool_server_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_servers.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Circular FK to api_integration_versions.id (that table points back here);
    # use_alter defers the constraint so table creation is not cyclic.
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "api_integration_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_api_integration_profiles_active_version_id",
        ),
        nullable=True,
    )
    activated_at: Mapped[datetime | None] = mapped_column(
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
    tool_server: Mapped["McpServer"] = relationship(
        "McpServer", back_populates="profile"
    )
    active_version: Mapped["ApiIntegrationVersion | None"] = relationship(
        "ApiIntegrationVersion",
        foreign_keys=[active_version_id],
        post_update=True,
    )
    versions: Mapped[list["ApiIntegrationVersion"]] = relationship(
        "ApiIntegrationVersion",
        back_populates="profile",
        cascade="all, delete-orphan",
        foreign_keys="ApiIntegrationVersion.profile_id",
    )

    def __repr__(self) -> str:
        return (
            f"<ApiIntegrationProfile id={self.id} "
            f"tool_server_id={self.tool_server_id}>"
        )


# ── ApiIntegrationVersion ─────────────────────────────────────────────────────


class ApiIntegrationVersion(Base):
    """One saved snapshot of an API definition and its operation catalogue.

    ``base_url`` is the authoritative outbound call target for every call made
    under this version (the owning tool server's ``base_url`` is a display
    mirror only). ``parse_status`` is ``valid`` or ``valid_with_warnings`` for
    stored versions.
    """

    __tablename__ = "api_integration_versions"
    __table_args__ = (
        UniqueConstraint(
            "profile_id",
            "version_number",
            name="uq_api_integration_versions_profile_version_number",
        ),
        Index("ix_api_integration_versions_profile_id", "profile_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_integration_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ApiVersionStatus] = mapped_column(
        Enum(ApiVersionStatus, name="api_version_status_enum"),
        nullable=False,
        default=ApiVersionStatus.draft,
        server_default=ApiVersionStatus.draft.value,
    )
    source_format: Mapped[ApiSpecSourceFormat] = mapped_column(
        Enum(ApiSpecSourceFormat, name="api_spec_source_format_enum"),
        nullable=False,
    )
    spec_title: Mapped[str] = mapped_column(String(500), nullable=False)
    spec_version: Mapped[str] = mapped_column(String(100), nullable=False)
    #: Authoritative call-target snapshot (no embedded credentials).
    base_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    #: Optional saved source URL for retrieving the specification again on upgrade.
    source_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    #: Parsed OpenAPI snapshot (no embedded credentials).
    source_document: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    parse_status: Mapped[ApiSpecParseStatus] = mapped_column(
        Enum(ApiSpecParseStatus, name="api_spec_parse_status_enum"),
        nullable=False,
        default=ApiSpecParseStatus.valid,
        server_default=ApiSpecParseStatus.valid.value,
    )
    #: Empty for stored versions (invalid specifications never become versions).
    parse_errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: Structured non-blocking warnings.
    warnings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: Version compared against when this version was created (optional).
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_integration_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    #: Display-only changed-operation summary (changed keys + counts).
    change_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    activated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Relationships
    profile: Mapped["ApiIntegrationProfile"] = relationship(
        "ApiIntegrationProfile",
        back_populates="versions",
        foreign_keys=[profile_id],
    )
    operations: Mapped[list["ApiOperation"]] = relationship(
        "ApiOperation",
        back_populates="version",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            f"<ApiIntegrationVersion id={self.id} profile_id={self.profile_id} "
            f"version_number={self.version_number} status={self.status}>"
        )


# ── ApiOperation ──────────────────────────────────────────────────────────────


class ApiOperation(Base):
    """One catalogue operation belonging to a single integration version.

    Every operation of the version's specification is persisted (selected or
    not). ``operation_key`` is the stable operation identity within the
    version; ``tool_name`` is derived from that identity and is immutable for
    it across versions. Uniqueness of ``tool_name`` per tenant is enforced at
    the service layer (no tenant column on this entity).
    """

    __tablename__ = "api_operations"
    __table_args__ = (
        UniqueConstraint(
            "api_integration_version_id",
            "operation_key",
            name="uq_api_operations_version_operation_key",
        ),
        Index("ix_api_operations_version_id", "api_integration_version_id"),
        Index("ix_api_operations_tool_name", "tool_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    api_integration_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_integration_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: Stable operation identity (operationId else normalized method + path).
    operation_key: Mapped[str] = mapped_column(String(400), nullable=False)
    #: OpenAPI operationId when present.
    operation_id: Mapped[str | None] = mapped_column(String(400), nullable=True)
    method: Mapped[HttpMethod] = mapped_column(
        Enum(HttpMethod, name="http_method_enum"), nullable=False
    )
    path: Mapped[str] = mapped_column(String(2000), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Spec-provided description.
    api_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Author override; wins as the effective description when non-empty.
    curated_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Agent-facing input schema derived from parameters and request body.
    input_schema: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    #: Optional read-only view of the selected success response.
    response_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tool_name: Mapped[str] = mapped_column(String(600), nullable=False)
    is_selected: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    sync_status: Mapped[ApiOperationSyncStatus] = mapped_column(
        Enum(ApiOperationSyncStatus, name="api_operation_sync_status_enum"),
        nullable=False,
        default=ApiOperationSyncStatus.pending,
        server_default=ApiOperationSyncStatus.pending.value,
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
    version: Mapped["ApiIntegrationVersion"] = relationship(
        "ApiIntegrationVersion",
        back_populates="operations",
    )
    projected_tool: Mapped["McpTool | None"] = relationship(
        "McpTool",
        back_populates="api_operation",
        uselist=False,
        foreign_keys="McpTool.api_operation_id",
    )

    def __repr__(self) -> str:
        return (
            f"<ApiOperation id={self.id} method={self.method} "
            f"path={self.path} tool_name={self.tool_name}>"
        )


# Import McpServer/McpTool here to ensure forward references resolve when this
# module is imported directly.
from app.db.models.mcp_hub import McpServer, McpTool  # noqa: E402, F401
