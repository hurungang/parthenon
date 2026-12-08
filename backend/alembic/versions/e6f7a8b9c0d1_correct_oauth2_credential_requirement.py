"""correct OAuth2 sessions to platform-held credentials

The initial credential-requirement backfill treated ``oauth2`` sessions as
per-identity. Runtime resolves OAuth2 credentials from the session's stored and
platform-refreshed token, so they are platform-held: a built-in agent identity
can use them. Only ``passthrough`` forwards the executing identity's own token.

This corrects existing rows. Tool-level ``requires_per_identity_credentials``
overrides are untouched.

Revision ID: e6f7a8b9c0d1
Revises: c1d2e3f4a5b6
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "e6f7a8b9c0d1"
down_revision: str | None = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            """
            UPDATE mcp_sessions
               SET credential_requirement = 'platform_held'
             WHERE auth_type = 'oauth2'
               AND credential_requirement = 'per_identity'
            """
        )
    )


def downgrade() -> None:
    # No-op: re-introducing the incorrect per-identity classification would
    # break built-in identities again. The corrected value is forward-only.
    pass
