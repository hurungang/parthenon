"""add_builtin_kind_classification

Revision ID: a4ee7228cdf0
Revises: 57c25f6b3639
Create Date: 2026-12-17 13:28:48.563447

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a4ee7228cdf0'
down_revision: str | None = '57c25f6b3639'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BUILTIN_KIND_ENUM = "builtin_kind_enum"

# Enum carried on columns with create_type=False — the type is created
# explicitly below (sa.Enum in column defs does not emit CREATE TYPE here).
_builtin_kind = postgresql.ENUM(
    "system", "control_center", name=_BUILTIN_KIND_ENUM, create_type=False
)


def upgrade() -> None:
    _builtin_kind.create(op.get_bind(), checkfirst=True)

    op.add_column("mcp_servers", sa.Column("builtin_kind", _builtin_kind, nullable=True))
    op.add_column("skills", sa.Column("builtin_kind", _builtin_kind, nullable=True))

    op.add_column(
        "sops",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("sops", sa.Column("builtin_kind", _builtin_kind, nullable=True))

    op.add_column(
        "agent_roles",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("agent_roles", sa.Column("builtin_kind", _builtin_kind, nullable=True))

    # Backfill builtin_kind from slug for existing server rows.
    op.execute("UPDATE mcp_servers SET builtin_kind = 'control_center' WHERE slug = 'cc'")
    op.execute(
        "UPDATE mcp_servers SET builtin_kind = 'system' WHERE slug IN ('system', 'decision')"
    )


def downgrade() -> None:
    op.drop_column("agent_roles", "builtin_kind")
    op.drop_column("agent_roles", "is_system")
    op.drop_column("sops", "builtin_kind")
    op.drop_column("sops", "is_system")
    op.drop_column("skills", "builtin_kind")
    op.drop_column("mcp_servers", "builtin_kind")
    postgresql.ENUM(name=_BUILTIN_KIND_ENUM).drop(op.get_bind(), checkfirst=True)
