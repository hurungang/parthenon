"""unified agent io contract — repeated_tool_call stop reason

Revision ID: a2b3c4d5e6f7
Revises: e9a1b2c3d4f5
Create Date: 2026-11-29

Adds the ``repeated_tool_call`` label to ``agent_job_stop_reason_enum`` so the
repeated-identical-call guard (enabled for ALL task runs under the
skill-scoped lazy tool-loading design) can persist its guardrail stop on the
session row. Without this label, the failure-envelope status PATCH 500s and
the job records the PATCH error instead of the real guardrail reason.

PostgreSQL cannot withdraw enum labels, so the downgrade leaves the label in
place (unused if the guard is later disabled — harmless).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a2b3c4d5e6f7"
down_revision: str | None = "e9a1b2c3d4f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE agent_job_stop_reason_enum ADD VALUE IF NOT EXISTS "
        "'repeated_tool_call'"
    )


def downgrade() -> None:
    # PostgreSQL cannot remove enum labels. The value stays (harmless, unused).
    pass
