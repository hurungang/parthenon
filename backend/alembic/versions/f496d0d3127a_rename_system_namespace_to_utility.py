"""rename_system_namespace_to_utility

Revision ID: f496d0d3127a
Revises: a4ee7228cdf0
Create Date: 2026-12-17 13:36:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f496d0d3127a'
down_revision: str | None = 'a4ee7228cdf0'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Hard rename of the built-in "System" entity to "Utility": the general
    # tool namespace moves ``system____<tool>`` → ``utility____<tool>`` and the
    # per-tenant server mirror slug moves ``system`` → ``utility`` (no legacy
    # alias).
    op.execute(
        "UPDATE mcp_tools SET name = replace(name, 'system____', 'utility____') "
        "WHERE name LIKE 'system____%'"
    )
    op.execute(
        "UPDATE mcp_servers SET slug = 'utility' WHERE slug = 'system'"
    )
    op.execute(
        "UPDATE mcp_servers SET name = 'Utility' WHERE slug = 'utility' "
        "AND name IN ('system', 'System')"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE mcp_tools SET name = replace(name, 'utility____', 'system____') "
        "WHERE name LIKE 'utility____%'"
    )
    op.execute(
        "UPDATE mcp_servers SET slug = 'system' WHERE slug = 'utility'"
    )
