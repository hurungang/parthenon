"""SQLAlchemy model for PlatformUser.

``email_status`` is the **sign-in admission gate** for platform-issued accounts,
not advisory or lifecycle state: an ``unverified`` account may not sign in and
has no workspace access.  Only redeeming an ``EmailVerificationRequest`` moves
it to ``verified`` (stamping ``email_verified_at`` in the same transaction).
Federated accounts (no ``password_credential``) are provider-owned and are not
gated by this field.  Accounts that existed when the gate shipped were
backfilled ``verified``; only new self-serve registrations start ``unverified``.

``credential_version`` is the **account-wide session invalidation point**: it is
a monotonic generation counter bumped by every password reset or change, and a
session carrying an older generation stops validating.  It lives on the account
(as a business fact) because sessions are stateless bearer credentials — no
session row is persisted and no session entity is introduced by this model.
Federated-ness is **derived** from the absence of ``password_credential``; it is
deliberately not stored as a flag.
"""
import enum
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, DateTime, Enum, Integer, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.session import Base


class EmailStatus(str, enum.Enum):
    """Email verification state — the sign-in admission gate."""

    unverified = "unverified"
    verified = "verified"


class PlatformUser(Base):
    __tablename__ = "platform_users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sub: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Platform-issued password credential (Phase 10 self-serve accounts) —
    # stored HASHED only (bcrypt, same scheme as the super admin).  NULL
    # for OIDC-federated users, who authenticate exclusively via their
    # identity provider and are unaffected by password sign-in.
    password_credential: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    # Sign-in admission gate (see the module docstring).  New self-serve
    # registrations start unverified; grandfathered accounts were backfilled
    # verified at migration time.
    email_status: Mapped[EmailStatus] = mapped_column(
        Enum(EmailStatus, name="email_status_enum"),
        nullable=False,
        default=EmailStatus.unverified,
        server_default=text("'unverified'"),
    )
    email_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Credential generation — the account-wide session invalidation point.
    # Every password reset or change advances this counter; a session carrying
    # an older generation is no longer valid.  This is one counter per account,
    # not a per-session row: sessions stay stateless and no session entity is
    # introduced.  Existing rows keep working because the default is 0.
    credential_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # When the account's password last changed — supports "password changed"
    # notifications and support questions.
    password_changed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When sessions at an older credential generation were last cut off; makes
    # "you were signed out elsewhere" explainable.
    credential_invalidated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    user_roles = relationship("UserRole", back_populates="user", cascade="all, delete-orphan")
    user_groups = relationship("UserGroup", back_populates="user", cascade="all, delete-orphan")
    groups_owned = relationship("Group", back_populates="owner", cascade="all, delete-orphan")
    access_requests = relationship("AccessRequest", back_populates="user", cascade="all, delete-orphan", foreign_keys="[AccessRequest.user_id]")
    access_request_batches = relationship("AccessRequestBatch", back_populates="user", cascade="all, delete-orphan")
    # Tenant presence is expressed via memberships — PlatformUser stays tenant-agnostic
    tenant_memberships = relationship("TenantUserMembership", back_populates="user", cascade="all, delete-orphan")
