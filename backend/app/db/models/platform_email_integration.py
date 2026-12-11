"""SQLAlchemy models for the platform email integration.

``PlatformEmailIntegration`` is the singleton, **platform-scoped** email sender
that carries account lifecycle mail (registration verification, password reset,
password-changed notices) and operator test sends.  It has no tenant reference:
the mail happens before a workspace exists or while an account spans several
workspaces.  Exactly one integration is in force at a time — the fixed
``singleton_key`` sentinel is the model-level guard.

**Availability is derived, never stored.**  There is deliberately no status
column: every surface computes the four-value availability (not configured /
configured-not-yet-verified / working / failing) from ``enabled`` plus the
recorded outcome of real sends (``last_success_at`` / ``last_failure_at`` /
``last_failure_reason``).  Nothing can assert a health state no attempt earned.

``PlatformEmailIntegrationProperty`` mirrors the tenant ``ChannelProperty``
shape (one row per configuration key) but is bound only to the integration.
Every value is protected at rest under the **platform scope** of the secret
envelope scheme — no tenant, no tenant parent — and registered in
``app.core.secret_registry``.  ``is_secret`` states disclosure policy only
(never returned in clear); it is not a claim about storage.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

#: Fixed sentinel stored in ``singleton_key``; the unique constraint on that
#: column enforces "at most one integration row exists".
PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY = "platform"


class PlatformEmailProviderFamily(str, enum.Enum):
    """Provider family carrying platform mail (same three as tenant channels)."""

    smtp = "smtp"
    sendgrid = "sendgrid"
    resend = "resend"


class PlatformEmailIntegration(Base):
    """The one platform-scoped email integration (objective facts only)."""

    __tablename__ = "platform_email_integrations"
    __table_args__ = (
        UniqueConstraint(
            "singleton_key",
            name="uq_platform_email_integrations_singleton_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Fixed sentinel value — the model-level singleton guard.
    singleton_key: Mapped[str] = mapped_column(
        String(64), nullable=False, default=PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY
    )
    provider_family: Mapped[PlatformEmailProviderFamily] = mapped_column(
        Enum(PlatformEmailProviderFamily, name="platform_email_provider_family_enum"),
        nullable=False,
    )
    # From address used for all platform mail.
    sender_address: Mapped[str] = mapped_column(String(320), nullable=False)
    sender_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Operator on/off switch; independent of the multi-tenancy switch.
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # Health facts of the last real send (a test send counts like any other).
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Provider-supplied failure reason; never a credential value.
    last_failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Platform admin who last changed the integration.
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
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
    properties: Mapped[list["PlatformEmailIntegrationProperty"]] = relationship(
        "PlatformEmailIntegrationProperty",
        back_populates="integration",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return (
            f"<PlatformEmailIntegration id={self.id} "
            f"family={self.provider_family} enabled={self.enabled}>"
        )


class PlatformEmailIntegrationProperty(Base):
    """One configuration key for the platform email integration.

    Every value in this table is protected at rest (platform scope); ``is_secret``
    governs API disclosure only.  Removing the integration cascades these rows,
    destroying the credential rather than orphaning it.
    """

    __tablename__ = "platform_email_integration_properties"
    __table_args__ = (
        UniqueConstraint(
            "integration_id",
            "key",
            name="uq_platform_email_integration_property_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("platform_email_integrations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False)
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
    integration: Mapped["PlatformEmailIntegration"] = relationship(
        "PlatformEmailIntegration", back_populates="properties"
    )

    def __repr__(self) -> str:
        return (
            f"<PlatformEmailIntegrationProperty id={self.id} "
            f"integration_id={self.integration_id} key={self.key}>"
        )
