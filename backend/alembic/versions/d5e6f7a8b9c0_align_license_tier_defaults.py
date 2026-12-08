"""align active licenses with tier plan defaults

Raises any active license limit that sits below its tier's plan default up to
that default. Values that are already at or above the default are preserved,
so no tenant is ever downgraded and intentional higher caps survive.

Downgrade is a no-op: the previous (lower) values are not recorded and
lowering limits again would be a policy decision, not a schema rollback.

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: str | None = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            UPDATE tenant_licenses AS l
               SET max_users = GREATEST(l.max_users, d.max_users),
                   max_agent_types = GREATEST(l.max_agent_types, d.max_agent_types),
                   monthly_agent_executions = GREATEST(
                       l.monthly_agent_executions, d.monthly_agent_executions
                   ),
                   max_builtin_agent_identities = GREATEST(
                       COALESCE(l.max_builtin_agent_identities, 0),
                       d.max_builtin_agent_identities
                   )
              FROM license_tier_defaults AS d
             WHERE l.tier = d.tier
               AND l.is_active = true
            """
        )
    )


def downgrade() -> None:
    # No-op: the alignment only raises limits. Reversing it would require
    # per-row history that does not exist, and lowering tenant limits on a
    # rollback would be a product decision rather than a schema concern.
    pass
