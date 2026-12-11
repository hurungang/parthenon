"""SQLAlchemy model for PasswordResetRequest.

A single, one-time request by a platform account holder to recover access.
It is **account-scoped, not workspace-scoped**: it belongs to a platform
account, carries no tenant reference, and membership is looked up at
redemption time rather than stored on the request.

Only a **keyed digest** of the reset token is modelled (``token_reference``);
the raw token appears once in the outbound mail and is never stored, logged or
returned.  ``token_reference`` is unique, so a presented token resolves to at
most one request.

Multiple requests per account are allowed, but a newer request invalidates
every older pending one (``revoked`` + ``is_superseded = true``), so at most
one request per account is redeemable at any moment.  Terminal requests are
retained as business records of a security event; they expire by fact
(``expires_at``) rather than being deleted on use.

Password-lifecycle mail for these requests is carried by the platform email
integration's ``PlatformEmailDelivery`` record (see the ``platform-email-integration``
change) — this change does not extend the tenant ``NotificationLog`` source
types and does not create a second delivery entity.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class PasswordResetStatus(str, enum.Enum):
    """Lifecycle of a reset request; exactly one terminal state."""

    pending = "pending"
    consumed = "consumed"
    expired = "expired"
    revoked = "revoked"


class PasswordResetSource(str, enum.Enum):
    """Why the reset request was issued."""

    sign_in_self_service = "sign_in_self_service"
    resend_link = "resend_link"
    operator_assisted = "operator_assisted"


class PasswordResetRequest(Base):
    """A single-use, one-time password reset request for a platform account."""

    __tablename__ = "password_reset_requests"
    __table_args__ = (
        # Per-account status lookup (supersede + "is there a live request").
        Index(
            "ix_password_reset_requests_account_status",
            "platform_user_id",
            "status",
        ),
        Index("ix_password_reset_requests_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Owning platform account; no tenant, no workspace.
    platform_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Opaque one-way reference (keyed digest) to the issued token; never the
    # token itself.  Unique, so a presented token maps to at most one request.
    token_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True, index=True
    )
    status: Mapped[PasswordResetStatus] = mapped_column(
        Enum(PasswordResetStatus, name="password_reset_status_enum"),
        nullable=False,
        default=PasswordResetStatus.pending,
        server_default=text("'pending'"),
    )
    request_source: Mapped[PasswordResetSource] = mapped_column(
        Enum(PasswordResetSource, name="password_reset_source_enum"),
        nullable=False,
    )
    # Coarse origin context (client family / channel); no raw address history.
    request_context: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # True once a newer request invalidated this one.
    is_superseded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # Stamped only on a real pending -> consumed transition.
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Stamped when superseded or operator-revoked.
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f"<PasswordResetRequest id={self.id} "
            f"platform_user_id={self.platform_user_id} status={self.status}>"
        )
