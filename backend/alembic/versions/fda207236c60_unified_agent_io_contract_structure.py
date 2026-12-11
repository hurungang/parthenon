"""unified agent io contract — structure

Revision ID: fda207236c60
Revises: 7b1e4c2d9f03
Create Date: 2026-11-21 19:30:53.018494

Additive, reversible structure revision for the ``unified-agent-io-contract``
change. It only adds storage; no existing column, table or enum value is
dropped, so the running application is unaffected before cutover.

Data types
  * ``agent_data_types.schema`` — canonical JSON Schema definition, nullable
    (legacy rows carry only ``fields`` and derive a definition on read).
  * ``agent_data_types.schema_version`` — NOT NULL, default 1. Marks the
    definition dialect; not a schema history.
  * ``agent_data_types.is_guided_representable`` — NOT NULL, default true.
  * ``agent_data_type_child_references`` — projection entity for one-level
    child references. Child FK is ``ON DELETE RESTRICT`` (deletion
    protection); parent FK is ``ON DELETE CASCADE`` (deleting a parent removes
    only its own rows). Unique ``(parent_data_type_id, field_name)``; indexes
    on ``tenant_id`` and ``child_data_type_id``. The one-level / self-reference
    / same-tenant rules are enforced by the Control Center service layer, not
    by this projection.

Agent types / sessions / outputs
  * ``agent_types.input_data_type_id`` — nullable FK to ``agent_data_types``
    (ON DELETE SET NULL), indexed.
  * ``agent_output_type_enum`` gains ``text`` and ``json`` (legacy ``auto`` is
    kept). Added with separate ``ALTER TYPE ... ADD VALUE IF NOT EXISTS``
    calls because autogenerate cannot detect enum-value additions and
    parameterised DDL is not supported by PostgreSQL.
  * ``agent_result_validation_status_enum`` — new enum (``not_applicable``,
    ``valid``, ``validation_error``), guard-created here and referenced with
    ``create_type=False`` per project convention (the type may also be created
    by model import / ``metadata.create_all`` in tests).
  * ``agent_jobs.result_type`` / ``result_validation_status`` — nullable
    (pre-change rows read through the legacy adapter), plus
    ``(tenant_id, result_type)`` and ``(tenant_id, result_validation_status)``
    indexes for filtering.
  * ``agent_outputs.result_type`` — nullable, reusing the declared-result-type
    enum, plus a ``(tenant_id, result_type)`` index. Backfilled to ``typed``
    in the following data revision.

The historical session payload (``agent_jobs.output_data``) and the legacy
free-text schema columns (``agent_types.input_schema`` / ``output_schema``)
are untouched at every step.

Notes:
- Autogenerate also reported unrelated pre-existing drift (tenant_id
  nullability, ``super_admin_credentials``, identity-provider comments,
  role unique constraints, ``tenant_invitations`` index uniqueness); this
  revision was hand-reviewed and limited to the changes above.
- ``ALTER TYPE ... ADD VALUE`` is not reversible: the labels may remain unused
  after a downgrade (harmless). The new enum *type* is dropped defensively in
  ``downgrade()`` only when no remaining column uses it.

Revision ID: fda207236c60
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'fda207236c60'
down_revision: str | None = '7b1e4c2d9f03'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Shared declared-result-type enum. Created by the existing agent_types column;
# referenced here with create_type=False (never re-created by this revision).
_DECLARED_RESULT_TYPE = postgresql.ENUM(
    'auto', 'typed', 'markdown', 'text', 'json',
    name='agent_output_type_enum', create_type=False,
)

# New validation-status enum. Guard-created in upgrade(); dropped defensively
# in downgrade().
_RESULT_VALIDATION_STATUS = postgresql.ENUM(
    'not_applicable', 'valid', 'validation_error',
    name='agent_result_validation_status_enum', create_type=False,
)

_INPUT_DATA_TYPE_FK = 'fk_agent_types_input_data_type'


def upgrade() -> None:
    # ── Enums first: writers may only persist a label once it exists ─────────
    # PostgreSQL cannot USE a value added by ``ALTER TYPE ... ADD VALUE`` in the
    # same transaction that adds it. Alembic wraps the whole upgrade batch in a
    # single transaction by default, so a later revision (b8d3f1a2c4e6) that
    # references the new 'text'/'json' labels would fail on a from-scratch
    # upgrade with ``UnsafeNewEnumValueUsageError``. Commit these additions in
    # an autocommit block so they are visible to subsequent statements/revisions
    # (dev/prod already have this revision applied, so this only affects replays).
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE agent_output_type_enum ADD VALUE IF NOT EXISTS 'text'")
        op.execute("ALTER TYPE agent_output_type_enum ADD VALUE IF NOT EXISTS 'json'")
    # Guard-create: the type may already exist via model import.
    op.execute(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = "
        "'agent_result_validation_status_enum') THEN "
        "CREATE TYPE agent_result_validation_status_enum AS ENUM "
        "('not_applicable', 'valid', 'validation_error'); "
        "END IF; END $$;"
    )

    # ── Data types: canonical definition + projection ────────────────────────
    op.add_column(
        'agent_data_types',
        sa.Column('schema', postgresql.JSON(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        'agent_data_types',
        sa.Column(
            'schema_version',
            sa.Integer(),
            server_default='1',
            nullable=False,
        ),
    )
    op.add_column(
        'agent_data_types',
        sa.Column(
            'is_guided_representable',
            sa.Boolean(),
            server_default='true',
            nullable=False,
        ),
    )

    op.create_table(
        'agent_data_type_child_references',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=True),
        sa.Column('parent_data_type_id', sa.UUID(), nullable=False),
        sa.Column('child_data_type_id', sa.UUID(), nullable=False),
        sa.Column('field_name', sa.String(length=255), nullable=False),
        sa.Column('is_list', sa.Boolean(), server_default='false', nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['child_data_type_id'], ['agent_data_types.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['parent_data_type_id'], ['agent_data_types.id'], ondelete='CASCADE'
        ),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'parent_data_type_id',
            'field_name',
            name='uq_agent_data_type_child_references_parent_field',
        ),
    )
    op.create_index(
        'ix_agent_data_type_child_references_child_data_type_id',
        'agent_data_type_child_references',
        ['child_data_type_id'],
        unique=False,
    )
    op.create_index(
        'ix_agent_data_type_child_references_tenant_id',
        'agent_data_type_child_references',
        ['tenant_id'],
        unique=False,
    )

    # ── Agent types: optional input contract ─────────────────────────────────
    op.add_column(
        'agent_types',
        sa.Column('input_data_type_id', sa.UUID(), nullable=True),
    )
    op.create_index(
        'ix_agent_types_input_data_type_id',
        'agent_types',
        ['input_data_type_id'],
        unique=False,
    )
    op.create_foreign_key(
        _INPUT_DATA_TYPE_FK,
        'agent_types',
        'agent_data_types',
        ['input_data_type_id'],
        ['id'],
        ondelete='SET NULL',
    )

    # ── Agent sessions: recorded result envelope facts ───────────────────────
    op.add_column(
        'agent_jobs',
        sa.Column('result_type', _DECLARED_RESULT_TYPE, nullable=True),
    )
    op.add_column(
        'agent_jobs',
        sa.Column('result_validation_status', _RESULT_VALIDATION_STATUS, nullable=True),
    )
    op.create_index(
        'ix_agent_jobs_tenant_id_result_type',
        'agent_jobs',
        ['tenant_id', 'result_type'],
        unique=False,
    )
    op.create_index(
        'ix_agent_jobs_tenant_id_result_validation_status',
        'agent_jobs',
        ['tenant_id', 'result_validation_status'],
        unique=False,
    )

    # ── Typed outputs: self-describing result type ───────────────────────────
    op.add_column(
        'agent_outputs',
        sa.Column('result_type', _DECLARED_RESULT_TYPE, nullable=True),
    )
    op.create_index(
        'ix_agent_outputs_tenant_id_result_type',
        'agent_outputs',
        ['tenant_id', 'result_type'],
        unique=False,
    )


def downgrade() -> None:
    # Reverse order of upgrade(). Every new column is nullable or defaulted, so
    # dropping them cannot fail on data; the legacy fields/schema columns and
    # historical payloads are never touched.
    op.drop_index('ix_agent_outputs_tenant_id_result_type', table_name='agent_outputs')
    op.drop_column('agent_outputs', 'result_type')

    op.drop_index(
        'ix_agent_jobs_tenant_id_result_validation_status', table_name='agent_jobs'
    )
    op.drop_index('ix_agent_jobs_tenant_id_result_type', table_name='agent_jobs')
    op.drop_column('agent_jobs', 'result_validation_status')
    op.drop_column('agent_jobs', 'result_type')

    op.drop_constraint(_INPUT_DATA_TYPE_FK, 'agent_types', type_='foreignkey')
    op.drop_index('ix_agent_types_input_data_type_id', table_name='agent_types')
    op.drop_column('agent_types', 'input_data_type_id')

    op.drop_index(
        'ix_agent_data_type_child_references_tenant_id',
        table_name='agent_data_type_child_references',
    )
    op.drop_index(
        'ix_agent_data_type_child_references_child_data_type_id',
        table_name='agent_data_type_child_references',
    )
    op.drop_table('agent_data_type_child_references')

    op.drop_column('agent_data_types', 'is_guided_representable')
    op.drop_column('agent_data_types', 'schema_version')
    op.drop_column('agent_data_types', 'schema')

    # Non-reversible nuance: ALTER TYPE ... ADD VALUE cannot be withdrawn, so
    # 'text'/'json' remain on agent_output_type_enum after a downgrade (unused
    # and harmless). Drop the new enum type only when nothing references it.
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_type WHERE typname = "
        "'agent_result_validation_status_enum') AND NOT EXISTS ("
        "SELECT 1 FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE t.typname = 'agent_result_validation_status_enum' "
        "AND a.attnum > 0 AND NOT a.attisdropped) THEN "
        "DROP TYPE agent_result_validation_status_enum; "
        "END IF; END $$;"
    )
