"""SQLAlchemy model for PlatformEmailDelivery.

One immutable, **platform-scoped** record per platform email attempt.  This is a
dedicated record and deliberately does not reuse the tenant ``NotificationLog``:
there is no tenant, no channel, and — critically — no message content.  A
platform email carries the verification or reset link, so a delivery record
never stores a body, subject, link, token or credential; it answers only "did it
send, and why not?" (consumer, recipient, sender, outcome, failure reason, time).

Records are append-only evidence: the only permitted change is
``pending`` -> ``delivered`` / ``failed`` with ``delivered_at`` and ``error``.
Removing the integration cascades its properties but leaves these rows, with
``integration_id`` cleared to a historical null, so past sends stay answerable.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class PlatformEmailConsumer(str, enum.Enum):
    """Why a platform email was sent (platform taxonomy, not tenant source types)."""

    registration_verification = "registration_verification"
    password_reset = "password_reset"
    password_changed = "password_changed"
    test_send = "test_send"


class PlatformEmailDeliveryStatus(str, enum.Enum):
    """Attempt status; only a terminal status proves anything about delivery."""

    pending = "pending"
    delivered = "delivered"
    failed = "failed"


class PlatformEmailDelivery(Base):
    """Immutable metadata record of one platform email attempt."""

    __tablename__ = "platform_email_deliveries"
    __table_args__ = (
        Index("ix_platform_email_deliveries_created_at", "created_at"),
        Index("ix_platform_email_deliveries_consumer", "consumer"),
        Index("ix_platform_email_deliveries_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Historical reference: cleared to NULL (never cascaded away) when the
    # integration is removed, so the delivery evidence outlives configuration.
    integration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_email_integrations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    consumer: Mapped[PlatformEmailConsumer] = mapped_column(
        Enum(PlatformEmailConsumer, name="platform_email_consumer_enum"),
        nullable=False,
    )
    # Address the attempt was made to.
    recipient_address: Mapped[str] = mapped_column(String(320), nullable=False)
    # Sender identity in force at send time (null when no integration existed).
    sender_address: Mapped[str | None] = mapped_column(String(320), nullable=True)
    status: Mapped[PlatformEmailDeliveryStatus] = mapped_column(
        Enum(PlatformEmailDeliveryStatus, name="platform_email_delivery_status_enum"),
        nullable=False,
        default=PlatformEmailDeliveryStatus.pending,
    )
    # Provider failure reason; never a body, link, token or credential.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Nullable by design: the address may have no account (non-enumerable reset).
    platform_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Loose correlation to the verification/reset request this attempt carried;
    # not a foreign key (the request may expire or be superseded independently).
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def __repr__(self) -> str:
        return (
            f"<PlatformEmailDelivery id={self.id} consumer={self.consumer} "
            f"status={self.status}>"
        )
