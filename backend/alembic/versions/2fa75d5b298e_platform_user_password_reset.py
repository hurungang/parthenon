"""platform user password reset

Phase 1 data foundation for the ``platform-user-password-reset`` change:

* ``password_reset_requests`` — account-scoped, tenant-agnostic single-use reset
  requests storing only an opaque one-way ``token_reference`` (never the token).
* ``platform_users.credential_version`` — monotonic credential generation, the
  account-wide session invalidation point; existing rows backfilled to ``0``.
* ``platform_users.password_changed_at`` / ``credential_invalidated_at`` —
  nullable password-lifecycle timestamps.
* four new ``tenant_audit_event_type_enum`` members for password lifecycle
  events.

Notes (per AGENTS.md migration rules):
- The two new enum types are created by model import (metadata); each is
  guard-created here and then referenced with
  ``postgresql.ENUM(..., create_type=False)`` so a ``create_all`` database and a
  migrated database converge.
- The audit event enum gains its members through plain (non-parameterized)
  ``ALTER TYPE ... ADD VALUE IF NOT EXISTS`` statements; PostgreSQL cannot drop
  enum values, so ``downgrade`` leaves them in place (unused).
- No plaintext-token column exists; ``token_reference`` is a keyed digest only.
- Password-lifecycle mail is carried by the platform email integration's
  ``PlatformEmailDelivery`` record; the tenant ``NotificationLog`` source types
  are deliberately **not** extended by this revision.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '2fa75d5b298e'
down_revision: str | None = '8f3940ed743a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_RESET_STATUS = "password_reset_status_enum"
_RESET_SOURCE = "password_reset_source_enum"

_NEW_AUDIT_EVENT_VALUES = (
    "password_reset_requested",
    "password_reset_completed",
    "password_reset_failed",
    "password_changed",
)


def _create_enum_if_absent(name: str, values: str) -> None:
    """Guard-create an enum type (it may already exist from model import)."""
    op.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = "
        f"'{name}') THEN CREATE TYPE {name} AS ENUM ({values}); END IF; END $$;"
    )


def _drop_enum_if_present(name: str) -> None:
    """Drop an enum type defensively (only after referencing tables are gone)."""
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_type WHERE typname = "
        f"'{name}') THEN DROP TYPE {name}; END IF; END $$;"
    )


def upgrade() -> None:
    # 1. New enum types (idempotent — model import may have created them).
    _create_enum_if_absent(
        _RESET_STATUS, "'pending', 'consumed', 'expired', 'revoked'"
    )
    _create_enum_if_absent(
        _RESET_SOURCE, "'sign_in_self_service', 'resend_link', 'operator_assisted'"
    )

    # 2. Password-lifecycle audit vocabulary — plain statements, no
    #    parameterized DDL.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for value in _NEW_AUDIT_EVENT_VALUES:
            op.execute(
                f"ALTER TYPE tenant_audit_event_type_enum "
                f"ADD VALUE IF NOT EXISTS '{value}'"
            )

    # 3. Account-scoped reset requests (keyed digest only, no tenant).
    op.create_table(
        "password_reset_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "platform_user_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("token_reference", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "pending", "consumed", "expired", "revoked",
                name=_RESET_STATUS, create_type=False,
            ),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "request_source",
            postgresql.ENUM(
                "sign_in_self_service", "resend_link", "operator_assisted",
                name=_RESET_SOURCE, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("request_context", sa.String(length=255), nullable=True),
        sa.Column(
            "is_superseded",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["platform_user_id"], ["platform_users.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_password_reset_requests_platform_user_id",
        "password_reset_requests",
        ["platform_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_password_reset_requests_token_reference",
        "password_reset_requests",
        ["token_reference"],
        unique=True,
    )
    op.create_index(
        "ix_password_reset_requests_account_status",
        "password_reset_requests",
        ["platform_user_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_password_reset_requests_expires_at",
        "password_reset_requests",
        ["expires_at"],
        unique=False,
    )

    # 4. Credential generation / password-lifecycle fields on the account.
    op.add_column(
        "platform_users",
        sa.Column(
            "credential_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "platform_users",
        sa.Column(
            "password_changed_at", sa.DateTime(timezone=True), nullable=True
        ),
    )
    op.add_column(
        "platform_users",
        sa.Column(
            "credential_invalidated_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    # 5. Explicit backfill: every pre-existing account is credential generation 0.
    op.execute(sa.text("UPDATE platform_users SET credential_version = 0"))


def downgrade() -> None:
    op.drop_column("platform_users", "credential_invalidated_at")
    op.drop_column("platform_users", "password_changed_at")
    op.drop_column("platform_users", "credential_version")

    op.drop_index(
        "ix_password_reset_requests_expires_at",
        table_name="password_reset_requests",
    )
    op.drop_index(
        "ix_password_reset_requests_account_status",
        table_name="password_reset_requests",
    )
    op.drop_index(
        "ix_password_reset_requests_token_reference",
        table_name="password_reset_requests",
    )
    op.drop_index(
        "ix_password_reset_requests_platform_user_id",
        table_name="password_reset_requests",
    )
    op.drop_table("password_reset_requests")

    # Types are created by model import, so drop them defensively only after the
    # table that references them is gone. Audit enum members cannot be removed
    # in PostgreSQL and are intentionally left in place (unused).
    for type_name in (_RESET_STATUS, _RESET_SOURCE):
        _drop_enum_if_present(type_name)
