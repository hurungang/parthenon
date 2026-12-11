"""email verification workspace

Phase 1 of ``workspace-signin-and-config-clarity``: the verification request
records the **workspace it was issued for** as optional context, so the email,
the landing page and the follow-on login can name and target it.

* ``email_verification_requests.tenant_id`` — NULLABLE, indexed FK to
  ``tenants.id`` with ``ON DELETE SET NULL``.  Additive and safe for existing
  rows: a request without a workspace (pre-change emails, or issuance while no
  workspace was known) keeps working — the token stays the sole authority and
  confirmation then derives the workspace from the account's active membership.
* ``tenant_audit_event_type_enum`` gains ``workspace_sign_in`` so a password
  sign-in that resolved a workspace is auditable through the existing
  ``TenantAuditEvent`` table (no new table, no new column).  The recorded
  detail names the phase and a count only — never a credential or password.

Notes (per AGENTS.md migration rules):
- Autogenerate against the development database also reported unrelated
  drift from other uncommitted model work (tenant_id nullability flips, index
  and comment churn, a ``super_admin_credentials`` drop); ALL of it is
  deliberately excluded — this revision contains only the two changes above.
- PostgreSQL cannot drop enum values, so ``downgrade`` leaves
  ``workspace_sign_in`` in place (unused once the application stops writing
  it); enum DDL is plain, non-parameterised SQL.

Revision ID: 08cb23325fe1
Revises: 2fa75d5b298e
Create Date: 2026-12-10 07:53:07.754986
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "08cb23325fe1"
down_revision: str | None = "2fa75d5b298e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "fk_email_verification_requests_tenant_id_tenants"
_INDEX_NAME = "ix_email_verification_requests_tenant_id"
_AUDIT_EVENT_ENUM = "tenant_audit_event_type_enum"
_WORKSPACE_SIGN_IN_EVENT = "workspace_sign_in"


def upgrade() -> None:
    op.add_column(
        "email_verification_requests",
        sa.Column("tenant_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        _FK_NAME,
        "email_verification_requests",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        _INDEX_NAME,
        "email_verification_requests",
        ["tenant_id"],
        unique=False,
    )

    # PostgreSQL uses a native enum; SQLite (test suite) stores enums as plain
    # strings, so there is nothing to alter there.
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(
                f"ALTER TYPE {_AUDIT_EVENT_ENUM} "
                f"ADD VALUE IF NOT EXISTS '{_WORKSPACE_SIGN_IN_EVENT}'"
            )
        )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="email_verification_requests")
    _drop_tenant_fk()
    op.drop_column("email_verification_requests", "tenant_id")

    # PostgreSQL cannot drop enum values; the additive ``workspace_sign_in``
    # value is left in place and is simply unused once the application stops
    # writing it.


def _drop_tenant_fk() -> None:
    """Drop the tenant_id foreign key by column, not by assumed name.

    ``upgrade`` names the constraint explicitly, but a database whose schema
    was built from the ORM metadata (``create_all`` — the test harness) carries
    SQLAlchemy's conventional name instead.  Resolving the constraint that
    actually constrains ``tenant_id`` keeps the downgrade reversible in both.
    """
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        op.drop_constraint(
            _FK_NAME, "email_verification_requests", type_="foreignkey"
        )
        return
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE constraint_name text;
            BEGIN
              SELECT c.conname INTO constraint_name
              FROM pg_constraint c
              WHERE c.conrelid = 'email_verification_requests'::regclass
                AND c.contype = 'f'
                AND c.conkey = ARRAY[(
                  SELECT a.attnum FROM pg_attribute a
                  WHERE a.attrelid = 'email_verification_requests'::regclass
                    AND a.attname = 'tenant_id'
                )]::smallint[];
              IF constraint_name IS NOT NULL THEN
                EXECUTE 'ALTER TABLE email_verification_requests '
                        'DROP CONSTRAINT ' || quote_ident(constraint_name);
              END IF;
            END $$;
            """
        )
    )
