"""license tier defaults: plan limits per tier + backfill

Creates ``license_tier_defaults`` (one row per tier), seeds the built-in plan
defaults, and backfills the nullable built-in-identity limit on existing
active licenses so no tenant silently resolves to the wrong cap.

Downgrade drops the table. The data backfill is intentionally not reversed:
restoring NULL would re-introduce the ambiguous state this revision removes.

Revision ID: c4d5e6f7a8b9
Revises: ee6af96ab191
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4d5e6f7a8b9"
down_revision: str | None = "ee6af96ab191"
branch_labels = None
depends_on = None


# Must match DEFAULT_TIER_LIMITS in app/services/tenancy/license_tier_defaults_service.py
_TIER_DEFAULTS = (
    ("free", 10, 5, 100, 5),
    ("team", 50, 50, 5000, 25),
    ("enterprise", 500, 500, 50000, 100),
)


def upgrade() -> None:
    bind = op.get_bind()

    license_tier_enum = postgresql.ENUM(
        "free", "team", "enterprise", name="license_tier_enum", create_type=False
    )

    op.create_table(
        "license_tier_defaults",
        sa.Column("tier", license_tier_enum, primary_key=True, nullable=False),
        sa.Column("max_users", sa.Integer(), nullable=False),
        sa.Column("max_agent_types", sa.Integer(), nullable=False),
        sa.Column("monthly_agent_executions", sa.Integer(), nullable=False),
        sa.Column("max_builtin_agent_identities", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("identities.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    for tier, users, agent_types, executions, builtin in _TIER_DEFAULTS:
        bind.execute(
            sa.text(
                """
                INSERT INTO license_tier_defaults
                    (tier, max_users, max_agent_types,
                     monthly_agent_executions, max_builtin_agent_identities)
                VALUES
                    (CAST(:tier AS license_tier_enum), :users, :agent_types,
                     :executions, :builtin)
                ON CONFLICT (tier) DO NOTHING
                """
            ),
            {
                "tier": tier,
                "users": users,
                "agent_types": agent_types,
                "executions": executions,
                "builtin": builtin,
            },
        )

    # Backfill the only nullable licence dimension from the tier defaults.
    bind.execute(
        sa.text(
            """
            UPDATE tenant_licenses
               SET max_builtin_agent_identities = CASE tier
                     WHEN 'free' THEN 5
                     WHEN 'team' THEN 25
                     WHEN 'enterprise' THEN 100
                   END
             WHERE is_active = true
               AND max_builtin_agent_identities IS NULL
            """
        )
    )


def downgrade() -> None:
    op.drop_table("license_tier_defaults")
