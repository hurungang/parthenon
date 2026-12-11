"""platform email integration and verification

Adds the platform-scoped, tenant-less email entity family and the account email
verification state:

* ``platform_email_integrations`` — the singleton sender (objective facts only,
  no stored availability/status column).
* ``platform_email_integration_properties`` — per-key values, protected at rest
  under the platform scope (no tenant, no tenant parent).
* ``platform_email_deliveries`` — append-only, metadata-only delivery evidence
  (no body/subject/token/credential); ``integration_id`` clears to NULL on
  removal instead of cascading the row away.
* ``email_verification_requests`` — account-scoped, tenant-agnostic single-use
  verification requests storing only a unique one-way ``token_digest``.
* ``platform_users.email_status`` / ``email_verified_at`` — the sign-in
  admission gate for platform-issued accounts.
* seven new ``tenant_audit_event_type_enum`` members for platform email and
  verification events.

Notes (per AGENTS.md migration rules):
- The six new enum types are created by model import (metadata); each is
  guard-created here and then referenced with
  ``postgresql.ENUM(..., create_type=False)`` so a ``create_all`` database and a
  migrated database converge.
- The audit event enum gains its members through plain (non-parameterized)
  ``ALTER TYPE ... ADD VALUE IF NOT EXISTS`` statements; PostgreSQL cannot drop
  enum values, so ``downgrade`` leaves them in place (unused).
- ``downgrade`` is otherwise reversible and drops the new types defensively.
- **Grandfathering backfill**: every existing ``platform_users`` row becomes
  ``verified`` with ``email_verified_at`` stamped, so nobody who registered
  before the gate is retroactively locked out. The column default for new rows
  stays ``unverified``.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '8f3940ed743a'
down_revision: str | None = 'd1e2f3a4b5c6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_VERIFICATION_STATUS = "email_verification_request_status_enum"
_VERIFICATION_SOURCE = "email_verification_request_source_enum"
_PROVIDER_FAMILY = "platform_email_provider_family_enum"
_CONSUMER = "platform_email_consumer_enum"
_DELIVERY_STATUS = "platform_email_delivery_status_enum"
_EMAIL_STATUS = "email_status_enum"

_NEW_AUDIT_EVENT_VALUES = (
    "platform_email_integration_created",
    "platform_email_integration_updated",
    "platform_email_integration_tested",
    "platform_email_integration_disabled",
    "platform_email_integration_removed",
    "platform_email_verification_requested",
    "platform_email_verification_completed",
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
        _VERIFICATION_STATUS, "'pending', 'used', 'expired', 'superseded', 'revoked'"
    )
    _create_enum_if_absent(
        _VERIFICATION_SOURCE, "'registration', 'resend', 'operator_assisted'"
    )
    _create_enum_if_absent(_PROVIDER_FAMILY, "'smtp', 'sendgrid', 'resend'")
    _create_enum_if_absent(
        _CONSUMER,
        "'registration_verification', 'password_reset', 'password_changed', 'test_send'",
    )
    _create_enum_if_absent(_DELIVERY_STATUS, "'pending', 'delivered', 'failed'")
    _create_enum_if_absent(_EMAIL_STATUS, "'unverified', 'verified'")

    # 2. Platform audit vocabulary — plain statements, no parameterized DDL.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for value in _NEW_AUDIT_EVENT_VALUES:
            op.execute(
                f"ALTER TYPE tenant_audit_event_type_enum "
                f"ADD VALUE IF NOT EXISTS '{value}'"
            )

    # 3. Singleton platform email integration (no stored availability column).
    op.create_table(
        "platform_email_integrations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("singleton_key", sa.String(length=64), nullable=False),
        sa.Column(
            "provider_family",
            postgresql.ENUM(
                "smtp", "sendgrid", "resend",
                name=_PROVIDER_FAMILY, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("sender_address", sa.String(length=320), nullable=False),
        sa.Column("sender_name", sa.String(length=200), nullable=True),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "last_tested_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column(
            "last_success_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column(
            "last_failure_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("last_failure_reason", sa.Text(), nullable=True),
        sa.Column("updated_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"], ["platform_users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "singleton_key", name="uq_platform_email_integrations_singleton_key"
        ),
    )
    op.create_index(
        "ix_platform_email_integrations_updated_by_id",
        "platform_email_integrations",
        ["updated_by_id"],
        unique=False,
    )

    # 4. Per-key properties (protected at rest, platform scope, no tenant).
    op.create_table(
        "platform_email_integration_properties",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "integration_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("encrypted_value", sa.Text(), nullable=False),
        sa.Column("is_secret", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["platform_email_integrations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "integration_id",
            "key",
            name="uq_platform_email_integration_property_key",
        ),
    )
    op.create_index(
        "ix_platform_email_integration_properties_integration_id",
        "platform_email_integration_properties",
        ["integration_id"],
        unique=False,
    )

    # 5. Append-only, metadata-only delivery evidence.
    op.create_table(
        "platform_email_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("integration_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "consumer",
            postgresql.ENUM(
                "registration_verification", "password_reset",
                "password_changed", "test_send",
                name=_CONSUMER, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("recipient_address", sa.String(length=320), nullable=False),
        sa.Column("sender_address", sa.String(length=320), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM(
                "pending", "delivered", "failed",
                name=_DELIVERY_STATUS, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("platform_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("correlation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "delivered_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["platform_email_integrations.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["platform_user_id"], ["platform_users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_platform_email_deliveries_integration_id",
        "platform_email_deliveries",
        ["integration_id"],
        unique=False,
    )
    op.create_index(
        "ix_platform_email_deliveries_platform_user_id",
        "platform_email_deliveries",
        ["platform_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_platform_email_deliveries_created_at",
        "platform_email_deliveries",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_platform_email_deliveries_consumer",
        "platform_email_deliveries",
        ["consumer"],
        unique=False,
    )
    op.create_index(
        "ix_platform_email_deliveries_status",
        "platform_email_deliveries",
        ["status"],
        unique=False,
    )

    # 6. Account-scoped verification requests (digest only, no tenant).
    op.create_table(
        "email_verification_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "platform_user_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("token_digest", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "pending", "used", "expired", "superseded", "revoked",
                name=_VERIFICATION_STATUS, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "request_source",
            postgresql.ENUM(
                "registration", "resend", "operator_assisted",
                name=_VERIFICATION_SOURCE, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["platform_user_id"], ["platform_users.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "token_digest", name="uq_email_verification_requests_token_digest"
        ),
    )
    op.create_index(
        "ix_email_verification_requests_platform_user_id",
        "email_verification_requests",
        ["platform_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_email_verification_requests_account_email_status",
        "email_verification_requests",
        ["platform_user_id", "email", "status"],
        unique=False,
    )
    op.create_index(
        "ix_email_verification_requests_expires_at",
        "email_verification_requests",
        ["expires_at"],
        unique=False,
    )

    # 7. Account email verification state (the sign-in admission gate).
    op.add_column(
        "platform_users",
        sa.Column(
            "email_status",
            postgresql.ENUM(
                "unverified", "verified", name=_EMAIL_STATUS, create_type=False
            ),
            server_default=sa.text("'unverified'"),
            nullable=False,
        ),
    )
    op.add_column(
        "platform_users",
        sa.Column(
            "email_verified_at", sa.DateTime(timezone=True), nullable=True
        ),
    )

    # 8. Grandfathering backfill: every pre-existing account is verified so the
    #    new gate never locks out an address supplied before the feature.
    op.execute(
        sa.text(
            "UPDATE platform_users "
            "SET email_status = 'verified', email_verified_at = CURRENT_TIMESTAMP"
        )
    )


def downgrade() -> None:
    # Reverse the grandfathering backfill / drop the account gate columns.
    op.drop_column("platform_users", "email_verified_at")
    op.drop_column("platform_users", "email_status")

    op.drop_index(
        "ix_email_verification_requests_expires_at",
        table_name="email_verification_requests",
    )
    op.drop_index(
        "ix_email_verification_requests_account_email_status",
        table_name="email_verification_requests",
    )
    op.drop_index(
        "ix_email_verification_requests_platform_user_id",
        table_name="email_verification_requests",
    )
    op.drop_table("email_verification_requests")

    for index_name in (
        "ix_platform_email_deliveries_status",
        "ix_platform_email_deliveries_consumer",
        "ix_platform_email_deliveries_created_at",
        "ix_platform_email_deliveries_platform_user_id",
        "ix_platform_email_deliveries_integration_id",
    ):
        op.drop_index(index_name, table_name="platform_email_deliveries")
    op.drop_table("platform_email_deliveries")

    op.drop_index(
        "ix_platform_email_integration_properties_integration_id",
        table_name="platform_email_integration_properties",
    )
    op.drop_table("platform_email_integration_properties")

    op.drop_index(
        "ix_platform_email_integrations_updated_by_id",
        table_name="platform_email_integrations",
    )
    op.drop_table("platform_email_integrations")

    # Types are created by model import, so drop them defensively only after the
    # tables that reference them are gone. Audit enum members cannot be removed
    # in PostgreSQL and are intentionally left in place (unused).
    for type_name in (
        _VERIFICATION_STATUS,
        _VERIFICATION_SOURCE,
        _DELIVERY_STATUS,
        _CONSUMER,
        _PROVIDER_FAMILY,
        _EMAIL_STATUS,
    ):
        _drop_enum_if_present(type_name)
