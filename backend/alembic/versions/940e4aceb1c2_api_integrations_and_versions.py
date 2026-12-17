"""api integrations and versions

Phase 1 of ``api-to-mcp-integration``: generalise the shared tool server and
add the API-integration aggregate.

* ``mcp_servers.kind`` — new ``mcp_server_kind_enum`` (``mcp | api``),
  NOT NULL with server default ``mcp`` so every existing server reads as
  ``mcp``.
* ``mcp_server_status_enum`` gains ``draft`` (API-only; existing rows keep
  their non-draft status).
* ``mcp_tools.api_operation_id`` — optional unique FK to
  ``api_operations.id`` (``ON DELETE SET NULL`` so deleting a version /
  operation never cascades away the stable tool row, its permission grants
  or its skill bindings); unset for MCP tools.
* New tables ``api_integration_profiles`` (one-to-one on a tool server,
  ``active_version_id`` pointer to the single active version),
  ``api_integration_versions`` (ordered spec snapshots) and ``api_operations``
  (version-scoped full operation catalogue), plus the enum types
  ``api_version_status_enum``, ``api_spec_source_format_enum``,
  ``api_spec_parse_status_enum``, ``http_method_enum`` and
  ``api_operation_sync_status_enum``.

Notes (per AGENTS.md migration rules):
- The new enum types are guard-created here and referenced with
  ``postgresql.ENUM(..., create_type=False)`` so a ``create_all`` database and
  a migrated database converge.
- ``mcp_server_status_enum`` gains ``draft`` through a plain (non-parameterized)
  ``ALTER TYPE ... ADD VALUE IF NOT EXISTS``; PostgreSQL cannot drop enum
  values, so ``downgrade`` leaves it in place (unused).
- ``api_integration_profiles.active_version_id`` and
  ``api_integration_versions.profile_id`` form a circular FK pair; the
  ``active_version_id`` FK is added after both tables exist and dropped in
  ``downgrade`` before the tables are removed.

Revision ID: 940e4aceb1c2
Revises: 08cb23325fe1
Create Date: 2026-12-15 21:24:27.080872
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '940e4aceb1c2'
down_revision: str | None = '08cb23325fe1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SERVER_KIND_ENUM = "mcp_server_kind_enum"
_VERSION_STATUS_ENUM = "api_version_status_enum"
_SOURCE_FORMAT_ENUM = "api_spec_source_format_enum"
_PARSE_STATUS_ENUM = "api_spec_parse_status_enum"
_HTTP_METHOD_ENUM = "http_method_enum"
_OPERATION_SYNC_STATUS_ENUM = "api_operation_sync_status_enum"

_ACTIVE_VERSION_FK = "fk_api_integration_profiles_active_version_id"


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
    _create_enum_if_absent(_SERVER_KIND_ENUM, "'mcp', 'api'")
    _create_enum_if_absent(_VERSION_STATUS_ENUM, "'draft', 'active', 'inactive'")
    _create_enum_if_absent(_SOURCE_FORMAT_ENUM, "'json', 'yaml'")
    _create_enum_if_absent(
        _PARSE_STATUS_ENUM, "'valid', 'valid_with_warnings', 'invalid'"
    )
    _create_enum_if_absent(
        _HTTP_METHOD_ENUM, "'get', 'post', 'put', 'patch', 'delete', 'head', 'options'"
    )
    _create_enum_if_absent(
        _OPERATION_SYNC_STATUS_ENUM, "'pending', 'active', 'inactive'"
    )

    # 2. Extend the existing server status enum with ``draft`` (plain DDL).
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "ALTER TYPE mcp_server_status_enum ADD VALUE IF NOT EXISTS 'draft'"
        )

    # 3. Shared tool-server discriminator. Existing rows default to ``mcp``.
    op.add_column(
        "mcp_servers",
        sa.Column(
            "kind",
            postgresql.ENUM("mcp", "api", name=_SERVER_KIND_ENUM, create_type=False),
            server_default="mcp",
            nullable=False,
        ),
    )

    # 4. API integration profile (one-to-one on a kind=api tool server).
    op.create_table(
        "api_integration_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tool_server_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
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
            ["tool_server_id"], ["mcp_servers.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tool_server_id", name="uq_api_integration_profiles_tool_server_id"
        ),
    )

    # 5. Version snapshots (ordered, unique version_number per profile).
    op.create_table(
        "api_integration_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "draft", "active", "inactive",
                name=_VERSION_STATUS_ENUM, create_type=False,
            ),
            server_default="draft",
            nullable=False,
        ),
        sa.Column(
            "source_format",
            postgresql.ENUM(
                "json", "yaml", name=_SOURCE_FORMAT_ENUM, create_type=False
            ),
            nullable=False,
        ),
        sa.Column("spec_title", sa.String(length=500), nullable=False),
        sa.Column("spec_version", sa.String(length=100), nullable=False),
        sa.Column("base_url", sa.String(length=2000), nullable=False),
        sa.Column(
            "source_document",
            postgresql.JSON(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column(
            "parse_status",
            postgresql.ENUM(
                "valid", "valid_with_warnings", "invalid",
                name=_PARSE_STATUS_ENUM, create_type=False,
            ),
            server_default="valid",
            nullable=False,
        ),
        sa.Column(
            "parse_errors", postgresql.JSON(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "warnings", postgresql.JSON(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("base_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "change_summary", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("activated_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["base_version_id"], ["api_integration_versions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"], ["api_integration_profiles.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "profile_id",
            "version_number",
            name="uq_api_integration_versions_profile_version_number",
        ),
    )
    op.create_index(
        "ix_api_integration_versions_profile_id",
        "api_integration_versions",
        ["profile_id"],
        unique=False,
    )

    # 6. Version-scoped operation catalogue.
    op.create_table(
        "api_operations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "api_integration_version_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("operation_key", sa.String(length=400), nullable=False),
        sa.Column("operation_id", sa.String(length=400), nullable=True),
        sa.Column(
            "method",
            postgresql.ENUM(
                "get", "post", "put", "patch", "delete", "head", "options",
                name=_HTTP_METHOD_ENUM, create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("path", sa.String(length=2000), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("api_description", sa.Text(), nullable=True),
        sa.Column("curated_description", sa.Text(), nullable=True),
        sa.Column(
            "input_schema", postgresql.JSON(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "response_schema", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("tool_name", sa.String(length=600), nullable=False),
        sa.Column(
            "is_selected",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "sync_status",
            postgresql.ENUM(
                "pending", "active", "inactive",
                name=_OPERATION_SYNC_STATUS_ENUM, create_type=False,
            ),
            server_default="pending",
            nullable=False,
        ),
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
            ["api_integration_version_id"],
            ["api_integration_versions.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "api_integration_version_id",
            "operation_key",
            name="uq_api_operations_version_operation_key",
        ),
    )
    op.create_index(
        "ix_api_operations_version_id",
        "api_operations",
        ["api_integration_version_id"],
        unique=False,
    )
    op.create_index(
        "ix_api_operations_tool_name", "api_operations", ["tool_name"], unique=False
    )

    # 7. Deferred circular FK: profile points at its single active version.
    op.create_foreign_key(
        _ACTIVE_VERSION_FK,
        "api_integration_profiles",
        "api_integration_versions",
        ["active_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # 8. Stable projected-tool link (optional, unique, SET NULL).
    op.add_column(
        "mcp_tools",
        sa.Column("api_operation_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_mcp_tools_api_operation_id",
        "mcp_tools",
        "api_operations",
        ["api_operation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_mcp_tools_api_operation_id", "mcp_tools", ["api_operation_id"]
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_mcp_tools_api_operation_id", "mcp_tools", type_="unique"
    )
    op.drop_constraint(
        "fk_mcp_tools_api_operation_id", "mcp_tools", type_="foreignkey"
    )
    op.drop_column("mcp_tools", "api_operation_id")

    op.drop_constraint(
        _ACTIVE_VERSION_FK, "api_integration_profiles", type_="foreignkey"
    )
    op.drop_index("ix_api_operations_tool_name", table_name="api_operations")
    op.drop_index("ix_api_operations_version_id", table_name="api_operations")
    op.drop_table("api_operations")
    op.drop_index(
        "ix_api_integration_versions_profile_id",
        table_name="api_integration_versions",
    )
    op.drop_table("api_integration_versions")
    op.drop_table("api_integration_profiles")
    op.drop_column("mcp_servers", "kind")

    # PostgreSQL cannot drop enum values; ``draft`` stays in
    # ``mcp_server_status_enum`` unused. The new types are dropped defensively.
    _drop_enum_if_present(_OPERATION_SYNC_STATUS_ENUM)
    _drop_enum_if_present(_HTTP_METHOD_ENUM)
    _drop_enum_if_present(_PARSE_STATUS_ENUM)
    _drop_enum_if_present(_SOURCE_FORMAT_ENUM)
    _drop_enum_if_present(_VERSION_STATUS_ENUM)
    _drop_enum_if_present(_SERVER_KIND_ENUM)
