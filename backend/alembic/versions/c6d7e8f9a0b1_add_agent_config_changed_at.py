"""add agent_types.config_changed_at

Push-based plan staleness: the agent configuration surfaces that feed the
implementation/optimization plans (agent row, bindings, role content/bindings,
bound SOP/skill content, input/output data types incl. one level of children)
stamp ``agent_types.config_changed_at`` when they change. Plan staleness then
becomes an O(1) timestamp comparison instead of traversing the whole config
surface on every agent read.

Revision ID: c6d7e8f9a0b1
Revises: b5c6d7e8f9a0
Create Date: 2026-12-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "c6d7e8f9a0b1"
down_revision: str | None = "b5c6d7e8f9a0"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "agent_types",
        sa.Column(
            "config_changed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # Backfill from the last recorded row update. Existing plans were already
    # stale under the previous signature check (the config surface composition
    # changed), so treating the agent row's updated_at as the last change is
    # the most accurate cheap value.
    op.execute("UPDATE agent_types SET config_changed_at = updated_at")


def downgrade() -> None:
    op.drop_column("agent_types", "config_changed_at")
