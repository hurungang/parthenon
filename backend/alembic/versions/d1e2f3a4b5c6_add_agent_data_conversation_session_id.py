"""add agent_data.conversation_session_id

Conversation turns execute without a backing ``AgentJob`` (sessionless by
design), so the conversation id forwarded by Communication Hub as
``session_id`` could not satisfy ``agent_data.session_id → agent_jobs.id``
and every ``save_data`` call in a conversation failed with a foreign-key
violation (HTTP 500).

This additive, reversible revision links those records to their conversation
instead. ``session_id`` keeps its ``agent_jobs`` FK for task-agent runs; a
delegated child executing inside a conversation may carry both links.

Revision ID: d1e2f3a4b5c6
Revises: e6f7a8b9c0d1
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_data",
        sa.Column(
            "conversation_session_id",
            UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "agent_data_conversation_session_id_fkey",
        "agent_data",
        "conversation_sessions",
        ["conversation_session_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_agent_data_conversation_session_id",
        "agent_data",
        ["conversation_session_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_agent_data_conversation_session_id",
        table_name="agent_data",
    )
    op.drop_constraint(
        "agent_data_conversation_session_id_fkey",
        "agent_data",
        type_="foreignkey",
    )
    op.drop_column("agent_data", "conversation_session_id")
