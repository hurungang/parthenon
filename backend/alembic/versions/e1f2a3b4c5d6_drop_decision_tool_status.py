"""drop decision tool lifecycle status

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-12-06

A decision tool had two independent-looking flags: ``enabled`` (the real
runtime gate — every resolution path filters on it) and ``status``
(draft/active/disabled). ``status`` was only ever read as a list filter; it
gated nothing. It is removed so callability has exactly one meaning.

Downgrade restores the column with the historical default (``active``) and
recreates the enum type — original per-row values are not recoverable, which
is acceptable because the values never influenced behaviour.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d0e1f2a3b4c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENUM_NAME = "decision_tool_status_enum"


def upgrade() -> None:
    op.drop_column("decision_tools", "status")
    op.execute(f"DROP TYPE IF EXISTS {_ENUM_NAME}")


def downgrade() -> None:
    op.execute(
        f"CREATE TYPE {_ENUM_NAME} AS ENUM ('draft', 'active', 'disabled')"
    )
    op.add_column(
        "decision_tools",
        sa.Column(
            "status",
            sa.Enum("draft", "active", "disabled", name=_ENUM_NAME),
            nullable=False,
            server_default="active",
        ),
    )
