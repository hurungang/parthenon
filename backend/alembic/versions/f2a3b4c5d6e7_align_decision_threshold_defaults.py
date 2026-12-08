"""align decision tool threshold column defaults

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-06

The product defaults for a new decision tool's outcome thresholds change from
act 0.9 / confirm 0.7 to act 0.6 / confirm 0.2. This only alters the column
server defaults — existing rows keep the thresholds their authors chose.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("decision_tools", "act_threshold", server_default="0.6")
    op.alter_column("decision_tools", "confirm_threshold", server_default="0.2")


def downgrade() -> None:
    op.alter_column("decision_tools", "act_threshold", server_default="0.9")
    op.alter_column("decision_tools", "confirm_threshold", server_default="0.7")
