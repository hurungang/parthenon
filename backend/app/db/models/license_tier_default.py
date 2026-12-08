"""SQLAlchemy model for LicenseTierDefault.

Per-tier default limits for tenant licensing. A tenant's active license may
override any limit; when it does not (or when the tenant has no active
license), the effective limit resolves from this table for the tenant's tier.

Exactly one row per :class:`~app.db.models.tenant_license.LicenseTier`. Rows
are seeded by migration and remain editable by platform administrators, so a
new tenant can be created from current plan defaults while each tenant's own
license stays directly editable.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.models.tenant_license import LicenseTier
from app.db.session import Base


class LicenseTierDefault(Base):
    """The default limits granted by one license tier."""

    __tablename__ = "license_tier_defaults"

    tier: Mapped[LicenseTier] = mapped_column(
        Enum(LicenseTier, name="license_tier_enum"),
        primary_key=True,
        nullable=False,
    )
    max_users: Mapped[int] = mapped_column(Integer, nullable=False)
    max_agent_types: Mapped[int] = mapped_column(Integer, nullable=False)
    monthly_agent_executions: Mapped[int] = mapped_column(Integer, nullable=False)
    max_builtin_agent_identities: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="Default cap on built-in agent identities for this tier",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identities.id", ondelete="SET NULL"),
        nullable=True,
    )

    def __repr__(self) -> str:
        return (
            f"<LicenseTierDefault tier={self.tier} "
            f"max_users={self.max_users} "
            f"max_builtin_agent_identities={self.max_builtin_agent_identities}>"
        )
