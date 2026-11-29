"""unified agent io contract — contract_mismatch fallback trigger

Revision ID: e9a1b2c3d4f5
Revises: d7e8f9a0b1c2
Create Date: 2026-11-26

Adds the ``contract_mismatch`` label to ``fallback_trigger_reason_enum`` so
the Agent Runtime fallback controller can report a script result that
mismatches its declared output contract (Phase 3.5) without the report call
failing validation. PostgreSQL cannot withdraw enum labels, so the downgrade
leaves the label in place (unused and harmless).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e9a1b2c3d4f5"
down_revision: str | None = "d7e8f9a0b1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE fallback_trigger_reason_enum ADD VALUE IF NOT EXISTS "
        "'contract_mismatch'"
    )


def downgrade() -> None:
    # PostgreSQL cannot remove enum labels. The value stays (harmless, unused).
    pass
