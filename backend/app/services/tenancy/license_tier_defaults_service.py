"""License Tier Defaults Service — plan limits and per-tier defaults.

The platform defines the limits each commercial tier grants by default. Those
defaults:

- seed a **new tenant's** active license (so every tenant is managed by an
  explicit, editable license row), and
- resolve any limit that a tenant's license does not override (legacy rows,
  or a nullable dimension such as built-in agent identities).

A tenant's own license remains directly editable through the existing
license-assignment path; editing a tier default does not rewrite existing
tenant licenses.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.license_tier_default import LicenseTierDefault
from app.db.models.tenant_audit_event import TenantAuditActorType, TenantAuditEventType
from app.db.models.tenant_license import LicenseTier
from app.services.tenancy.tenant_audit_service import TenantAuditService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TierDefaultLimits:
    """The default limits granted by one tier."""

    tier: LicenseTier
    max_users: int
    max_agent_types: int
    monthly_agent_executions: int
    max_builtin_agent_identities: int

    def as_dict(self) -> dict[str, object]:
        return {
            "tier": self.tier.value,
            "max_users": self.max_users,
            "max_agent_types": self.max_agent_types,
            "monthly_agent_executions": self.monthly_agent_executions,
            "max_builtin_agent_identities": self.max_builtin_agent_identities,
        }


#: Built-in plan defaults. Seeded by migration, then editable by platform
#: administrators. These are also the safe fallback when a row is missing.
DEFAULT_TIER_LIMITS: dict[LicenseTier, TierDefaultLimits] = {
    LicenseTier.free: TierDefaultLimits(
        tier=LicenseTier.free,
        max_users=10,
        max_agent_types=5,
        monthly_agent_executions=100,
        max_builtin_agent_identities=5,
    ),
    LicenseTier.team: TierDefaultLimits(
        tier=LicenseTier.team,
        max_users=50,
        max_agent_types=50,
        monthly_agent_executions=5000,
        max_builtin_agent_identities=25,
    ),
    LicenseTier.enterprise: TierDefaultLimits(
        tier=LicenseTier.enterprise,
        max_users=500,
        max_agent_types=500,
        monthly_agent_executions=50000,
        max_builtin_agent_identities=100,
    ),
}

#: Per-dimension hard validation bounds (mirror the platform API bounds).
_DIMENSION_BOUNDS: dict[str, tuple[int, int]] = {
    "max_users": (1, 1_000_000),
    "max_agent_types": (1, 1_000_000),
    "monthly_agent_executions": (1, 1_000_000_000),
    "max_builtin_agent_identities": (0, 1_000_000),
}


class LicenseTierDefaultError(Exception):
    """Raised when tier-default input fails validation."""


def _validate_dimension(name: str, value: int) -> None:
    minimum, maximum = _DIMENSION_BOUNDS[name]
    if not isinstance(value, int) or isinstance(value, bool):
        raise LicenseTierDefaultError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise LicenseTierDefaultError(
            f"{name} must be between {minimum} and {maximum}"
        )


class LicenseTierDefaultsService:
    """Reads and edits per-tier plan defaults, and seeds missing rows."""

    def __init__(self, audit_service: TenantAuditService | None = None) -> None:
        self._audit = audit_service or TenantAuditService()

    async def ensure_seeded(self, db: AsyncSession) -> None:
        """Insert any missing tier rows with the built-in defaults (idempotent)."""
        existing = set(
            (
                await db.execute(select(LicenseTierDefault.tier))
            ).scalars().all()
        )
        for tier, limits in DEFAULT_TIER_LIMITS.items():
            if tier in existing:
                continue
            db.add(
                LicenseTierDefault(
                    tier=tier,
                    max_users=limits.max_users,
                    max_agent_types=limits.max_agent_types,
                    monthly_agent_executions=limits.monthly_agent_executions,
                    max_builtin_agent_identities=limits.max_builtin_agent_identities,
                )
            )
        await db.flush()

    async def get_defaults(
        self, db: AsyncSession, tier: LicenseTier
    ) -> TierDefaultLimits:
        """Current defaults for *tier*, falling back to the built-in constant."""
        row = await db.get(LicenseTierDefault, tier)
        if row is None:
            return DEFAULT_TIER_LIMITS[tier]
        return TierDefaultLimits(
            tier=row.tier,
            max_users=row.max_users,
            max_agent_types=row.max_agent_types,
            monthly_agent_executions=row.monthly_agent_executions,
            max_builtin_agent_identities=row.max_builtin_agent_identities,
        )

    async def list_defaults(self, db: AsyncSession) -> list[TierDefaultLimits]:
        """All tier defaults in a stable free → team → enterprise order."""
        await self.ensure_seeded(db)
        rows = (
            await db.execute(select(LicenseTierDefault))
        ).scalars().all()
        by_tier = {row.tier: row for row in rows}
        return [
            TierDefaultLimits(
                tier=tier,
                max_users=by_tier[tier].max_users,
                max_agent_types=by_tier[tier].max_agent_types,
                monthly_agent_executions=by_tier[tier].monthly_agent_executions,
                max_builtin_agent_identities=by_tier[tier].max_builtin_agent_identities,
            )
            if tier in by_tier
            else DEFAULT_TIER_LIMITS[tier]
            for tier in (
                LicenseTier.free,
                LicenseTier.team,
                LicenseTier.enterprise,
            )
        ]

    async def update_defaults(
        self,
        db: AsyncSession,
        tier: LicenseTier,
        *,
        max_users: int,
        max_agent_types: int,
        monthly_agent_executions: int,
        max_builtin_agent_identities: int,
        actor_id: uuid.UUID | None = None,
    ) -> TierDefaultLimits:
        """Create or update one tier's defaults (audited, idempotent)."""
        values = {
            "max_users": max_users,
            "max_agent_types": max_agent_types,
            "monthly_agent_executions": monthly_agent_executions,
            "max_builtin_agent_identities": max_builtin_agent_identities,
        }
        for name, value in values.items():
            _validate_dimension(name, value)

        row = await db.get(LicenseTierDefault, tier)
        previous = None if row is None else {
            "max_users": row.max_users,
            "max_agent_types": row.max_agent_types,
            "monthly_agent_executions": row.monthly_agent_executions,
            "max_builtin_agent_identities": row.max_builtin_agent_identities,
        }
        if row is None:
            row = LicenseTierDefault(
                tier=tier,
                updated_by_id=actor_id,
                **values,
            )
            db.add(row)
        else:
            row.max_users = max_users
            row.max_agent_types = max_agent_types
            row.monthly_agent_executions = monthly_agent_executions
            row.max_builtin_agent_identities = max_builtin_agent_identities
            row.updated_by_id = actor_id

        await db.flush()
        await self._audit.record_safe(
            db,
            TenantAuditEventType.platform_setting_updated,
            tenant_id=None,
            actor_type=TenantAuditActorType.platform_admin,
            actor_id=actor_id,
            target_resource=f"license_tier_default:{tier.value}",
            detail={
                "tier": tier.value,
                "previous": previous,
                "current": values,
            },
        )
        logger.info(
            "License tier defaults updated: tier=%s values=%s", tier.value, values
        )
        return TierDefaultLimits(tier=tier, **values)


_service: LicenseTierDefaultsService | None = None


def get_license_tier_defaults_service() -> LicenseTierDefaultsService:
    """Return the module-level service singleton."""
    global _service
    if _service is None:
        _service = LicenseTierDefaultsService()
    return _service
