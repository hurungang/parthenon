"""SQLAlchemy model for EmailVerificationRequest.

A single-use, time-limited request to confirm the address a platform account
registered with.  It is **account-scoped**: the request belongs to a platform
account and the address it registered with.  This is the mechanism behind the
mandatory sign-in admission gate — a platform-issued account is admitted only
once one of these requests is redeemed (which flips
``PlatformUser.email_status`` to ``verified`` in the same transaction).

``tenant_id`` is **optional context, never proof**: it records the workspace the
verification was issued for so the email, the landing page and the follow-on
login can name and target it.  The token remains the sole authority — a
presented token confirms the account regardless of any stored workspace, and
requests issued before the column existed (``tenant_id IS NULL``) keep working
(confirmation then derives the workspace from the account's active membership).

Only a **one-way digest** of the token is modelled; the raw token appears once
in the outbound mail and is never stored, logged or returned.  Digests are
unique, so a presented token maps to at most one request.  At most one
``pending`` request may exist per (account, address) — enforced by service logic
(the newer registration/resend supersedes the earlier one); this model indexes
that lookup rather than imposing a partial unique index.

Terminal requests are retained as business records of a security event; they
expire by fact (``expires_at``) rather than being deleted on use.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class EmailVerificationRequestStatus(str, enum.Enum):
    """Lifecycle of a verification request; exactly one terminal state."""

    pending = "pending"
    used = "used"
    expired = "expired"
    superseded = "superseded"
    revoked = "revoked"


class EmailVerificationRequestSource(str, enum.Enum):
    """Why the verification request was issued."""

    registration = "registration"
    resend = "resend"
    operator_assisted = "operator_assisted"


class EmailVerificationRequest(Base):
    """A single-use verification request bound to a platform account + address."""

    __tablename__ = "email_verification_requests"
    __table_args__ = (
        # Per-account pending lookup (supersede + status reads).
        Index(
            "ix_email_verification_requests_account_email_status",
            "platform_user_id",
            "email",
            "status",
        ),
        Index("ix_email_verification_requests_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Owning platform account.
    platform_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Optional workspace this verification was issued for (sign-in context
    # only — never proof).  NULL for pre-change rows and for requests issued
    # while no workspace was known; confirmation then derives it from the
    # account's active membership.  ``ON DELETE SET NULL`` keeps the request
    # (the security record) when its workspace is deleted.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Address being verified, copied at issue time.
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # One-way digest of the single-use token; never the token. Unique, so a
    # presented token resolves to at most one request.
    token_digest: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True
    )
    status: Mapped[EmailVerificationRequestStatus] = mapped_column(
        Enum(EmailVerificationRequestStatus, name="email_verification_request_status_enum"),
        nullable=False,
        default=EmailVerificationRequestStatus.pending,
    )
    request_source: Mapped[EmailVerificationRequestSource] = mapped_column(
        Enum(EmailVerificationRequestSource, name="email_verification_request_source_enum"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Stamped only on a real pending -> used transition.
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def __repr__(self) -> str:
        return (
            f"<EmailVerificationRequest id={self.id} "
            f"platform_user_id={self.platform_user_id} status={self.status}>"
        )
