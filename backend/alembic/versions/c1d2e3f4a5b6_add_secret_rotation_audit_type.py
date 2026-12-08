"""add secret_rotation tenant audit event type

Extends ``tenant_audit_event_type_enum`` with a ``secret_rotation`` value so
operator-invoked rotation runs (platform master-key re-wrap and per-tenant
data-key re-encryption) are auditable through the existing ``TenantAuditEvent``
table — no new table, no new column. Records name the operation, scope, key
versions, and counts only, never a secret value.

Additive only — no table or column changes, no existing values removed.

Revision ID: c1d2e3f4a5b6
Revises: d5e6f7a8b9c0
Create Date: 2026-12-08
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "d5e6f7a8b9c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # PostgreSQL uses a native enum; SQLite (test suite) stores enums as plain
    # strings, so there is nothing to alter there.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(
                "ALTER TYPE tenant_audit_event_type_enum "
                "ADD VALUE IF NOT EXISTS 'secret_rotation'"
            )
        )


def downgrade() -> None:
    # PostgreSQL cannot drop enum values; the additive value is left in place
    # and is simply unused once the application stops writing it.
    pass
