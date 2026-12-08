"""SQLAlchemy model for TenantDataKey.

The per-tenant (or platform-scope) wrapped data encryption key. Only the
**wrapped** key material is ever persisted — the operator-held external key
(KEK) never enters the database, and a database copy without it yields
nothing decryptable.

Scopes:

* ``tenant`` — one wrapped data key per tenant (``tenant_id`` set).
* ``platform`` — the wrapped data key used for rows carrying no tenant
  assignment (pre-adoption and tenancy-disabled data; ``tenant_id`` NULL).

Exactly one ``active`` key exists per scope, enforced by two partial unique
indexes. Superseded keys move to ``retired`` (never deleted) so ciphertext
still carrying an older generation keeps decrypting.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class TenantDataKeyScope(str, enum.Enum):
    """Which scope a wrapped data key protects."""

    platform = "platform"
    tenant = "tenant"


class TenantDataKeyStatus(str, enum.Enum):
    """Lifecycle state of a wrapped data key."""

    active = "active"
    rotating = "rotating"
    retired = "retired"


class TenantDataKey(Base):
    """A wrapped per-tenant / platform-scope data encryption key."""

    __tablename__ = "tenant_data_keys"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "key_version", name="uq_tenant_data_keys_tenant_version"
        ),
        # One active key per tenant scope.
        Index(
            "uq_tenant_data_keys_active_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'active' AND tenant_id IS NOT NULL"),
            # Test dialect (SQLite) needs the partial predicate too; without it
            # the unique index would collapse to a single row per scope.
            sqlite_where=text("status = 'active' AND tenant_id IS NOT NULL"),
        ),
        # One active key for the platform (tenant-less) scope.
        Index(
            "uq_tenant_data_keys_active_platform",
            "scope",
            unique=True,
            postgresql_where=text("status = 'active' AND tenant_id IS NULL"),
            sqlite_where=text("status = 'active' AND tenant_id IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    #: NULL means the platform (tenant-less) scope.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    #: ``platform`` or ``tenant`` — non-native enum (VARCHAR + CHECK).
    scope: Mapped[TenantDataKeyScope] = mapped_column(
        Enum(
            TenantDataKeyScope,
            name="tenant_data_key_scope",
            native_enum=False,
            length=20,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    #: Generation of this data key; increments on tenant re-key.
    key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    #: Identifier of the external KEK generation that wrapped this data key.
    external_key_generation: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The wrapped data key only — never a readable key.
    wrapped_key_material: Mapped[str] = mapped_column(Text, nullable=False)
    #: ``active`` / ``rotating`` / ``retired`` — non-native enum (VARCHAR + CHECK).
    status: Mapped[TenantDataKeyStatus] = mapped_column(
        Enum(
            TenantDataKeyStatus,
            name="tenant_data_key_status",
            native_enum=False,
            length=20,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=TenantDataKeyStatus.active,
        server_default=TenantDataKeyStatus.active.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def __repr__(self) -> str:
        # Never print wrapped key material.
        return (
            f"<TenantDataKey id={self.id} scope={self.scope} "
            f"tenant_id={self.tenant_id} key_version={self.key_version} "
            f"status={self.status}>"
        )
