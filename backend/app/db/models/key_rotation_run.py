"""SQLAlchemy model for KeyRotationRun.

Operator-visible progress of a secret-key renewal, in one of two shapes:

* ``platform_key`` — a platform-wide external-KEK re-wrap. No data moves;
  only the stored data-key rows are re-wrapped. Carries no ``data_key_id``.
* ``tenant_data_key`` — one tenant's data-key re-encryption. That tenant's
  secret envelopes are re-encrypted in resumable batches and progress is
  reported via the record counters.

A run never blocks normal traffic. ``resume_cursor`` makes an interrupted run
resumable, ``last_error`` keeps the reason for a ``failed`` run, and at most
one ``running`` run exists per scope (enforced by a partial unique index).
"""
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class KeyRotationScope(str, enum.Enum):
    """Which kind of renewal a run performs."""

    platform_key = "platform_key"
    tenant_data_key = "tenant_data_key"


class KeyRotationStatus(str, enum.Enum):
    """Lifecycle state of a rotation run."""

    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class KeyRotationRun(Base):
    """Progress record for a secret-key rotation run."""

    __tablename__ = "key_rotation_runs"
    __table_args__ = (
        # Find the (single) run per scope by status.
        Index("ix_key_rotation_runs_scope_status", "scope", "status"),
        # At most one running run per scope at a time.
        Index(
            "uq_key_rotation_runs_one_running_per_scope",
            "scope",
            unique=True,
            postgresql_where=text("status = 'running'"),
            # Test dialect (SQLite) needs the partial predicate too; without
            # it the unique index would collapse to a single row per scope.
            sqlite_where=text("status = 'running'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    #: NULL means a platform-wide run.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    #: NULL for a platform-wide key re-wrap.
    data_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_data_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    #: ``platform_key`` or ``tenant_data_key`` — non-native enum (VARCHAR + CHECK).
    scope: Mapped[KeyRotationScope] = mapped_column(
        Enum(
            KeyRotationScope,
            name="key_rotation_scope",
            native_enum=False,
            length=30,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    #: ``queued`` / ``running`` / ``completed`` / ``failed`` / ``cancelled``.
    status: Mapped[KeyRotationStatus] = mapped_column(
        Enum(
            KeyRotationStatus,
            name="key_rotation_status",
            native_enum=False,
            length=20,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=KeyRotationStatus.queued,
        server_default=KeyRotationStatus.queued.value,
    )
    from_key_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_key_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    processed_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    failed_records: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    is_dry_run: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    #: Batch checkpoint; NULL once finished.
    resume_cursor: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Operator who triggered the run. No FK — a super admin operator may not
    #: be present in ``platform_users``.
    triggered_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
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

    def __repr__(self) -> str:
        return (
            f"<KeyRotationRun id={self.id} scope={self.scope} "
            f"status={self.status} tenant_id={self.tenant_id}>"
        )
