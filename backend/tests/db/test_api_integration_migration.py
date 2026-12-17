"""Real-PostgreSQL schema & migration verification (Task 5.1 / S1–S8, S119).

Runs against the migration-applied ``parthenon_test`` database via
``information_schema`` / ``pg_catalog`` and proves the migration round-trip and
pre-existing MCP backfill on a disposable scratch database:

* new tables/columns/enums/FKs/unique constraints;
* ``mcp_servers.kind`` default ``mcp`` and non-draft status for existing rows;
* optional unique ``mcp_tools.api_operation_id``;
* absence of import-review/change-set tables and of any new secret column;
* no own tenant column on profile/versions/operations;
* downgrade → upgrade round-trip preserving existing MCP data.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
TEST_DB_URL = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
REVISION = "940e4aceb1c2"
DOWN_REVISION = "08cb23325fe1"


def _db_url() -> str:
    return os.environ.get("PARTHENON_API_INTEGRATION_SCHEMA_DB_URL", TEST_DB_URL)


def _alembic(args: list[str], database_url: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        capture_output=True,
        text=True,
        cwd=str(_BACKEND_ROOT),
        env={**os.environ, "DATABASE_URL": database_url},
        check=False,
    )


@pytest_asyncio.fixture
async def db():
    try:
        engine = create_async_engine(_db_url())
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 — skip reported, never silent
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


async def _scalar(db: AsyncSession, sql: str, params: dict | None = None):
    row = (await db.execute(text(sql), params or {})).fetchone()
    return row[0] if row else None


async def _columns(db: AsyncSession, table: str) -> dict[str, dict]:
    result = await db.execute(
        text(
            "SELECT column_name, data_type, is_nullable, column_default, udt_name "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t"
        ),
        {"t": table},
    )
    return {
        row[0]: {
            "type": row[1],
            "nullable": row[2],
            "default": row[3],
            "udt": row[4],
        }
        for row in result.fetchall()
    }


async def _enum_values(db: AsyncSession, name: str) -> set[str]:
    result = await db.execute(
        text(
            "SELECT e.enumlabel FROM pg_enum e "
            "JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = :n"
        ),
        {"n": name},
    )
    return {row[0] for row in result.fetchall()}


async def _constraint_columns(db: AsyncSession, name: str) -> list[str]:
    result = await db.execute(
        text(
            "SELECT a.attname "
            "FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(c.conkey) "
            "WHERE c.conname = :n "
            "ORDER BY array_position(c.conkey, a.attnum)"
        ),
        {"n": name},
    )
    return [row[0] for row in result.fetchall()]


async def _fk_delete_rule(db: AsyncSession, name: str) -> str | None:
    value = await _scalar(
        db,
        "SELECT confdeltype FROM pg_constraint WHERE conname = :n",
        {"n": name},
    )
    if isinstance(value, (bytes, bytearray)):
        return value.decode()
    return value


class TestMigrationFile:
    def test_migration_exists_and_chains(self):
        versions = _BACKEND_ROOT / "alembic" / "versions"
        files = list(versions.glob(f"{REVISION}_*.py"))
        assert files, f"migration {REVISION} missing"
        content = files[0].read_text()
        assert (
            f'revision: str = "{REVISION}"' in content
            or f"revision: str = '{REVISION}'" in content
        )
        assert (
            f'down_revision: str | None = "{DOWN_REVISION}"' in content
            or f"down_revision: str | None = '{DOWN_REVISION}'" in content
        )
        assert "create_type=False" in content
        assert "bindparams" not in content
        assert "def downgrade()" in content
        assert "DROP TABLE" not in content.upper() or "drop_table" in content


class TestSchemaObjects:
    @pytest.mark.parametrize(
        "table",
        ["api_integration_profiles", "api_integration_versions", "api_operations"],
    )
    async def test_new_tables_exist(self, db, table):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name=:t",
            {"t": table},
        )
        assert count == 1

    @pytest.mark.parametrize(
        "table",
        ["api_spec_imports", "api_operation_changes", "api_change_sets"],
    )
    async def test_no_import_review_or_change_set_tables(self, db, table):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name=:t",
            {"t": table},
        )
        assert count == 0

    async def test_profile_columns(self, db):
        cols = await _columns(db, "api_integration_profiles")
        assert set(cols) == {
            "id",
            "tool_server_id",
            "active_version_id",
            "activated_at",
            "created_at",
            "updated_at",
        }
        assert cols["tool_server_id"]["nullable"] == "NO"
        assert cols["active_version_id"]["nullable"] == "YES"
        assert cols["activated_at"]["nullable"] == "YES"
        assert "tenant_id" not in cols

    async def test_version_columns_and_defaults(self, db):
        cols = await _columns(db, "api_integration_versions")
        required = {
            "id", "profile_id", "version_number", "status", "source_format",
            "spec_title", "spec_version", "base_url", "source_url", "source_document",
            "content_hash", "parse_status", "parse_errors", "warnings",
            "base_version_id", "change_summary", "created_by_id", "created_at",
            "activated_by_id", "activated_at",
        }
        assert required <= set(cols)
        assert "tenant_id" not in cols
        assert cols["version_number"]["nullable"] == "NO"
        assert cols["status"]["nullable"] == "NO"
        assert "draft" in (cols["status"]["default"] or "")
        assert cols["parse_status"]["nullable"] == "NO"
        assert "valid" in (cols["parse_status"]["default"] or "")
        assert cols["base_url"]["nullable"] == "NO"
        assert cols["source_url"]["nullable"] == "YES"
        assert cols["base_version_id"]["nullable"] == "YES"
        assert cols["change_summary"]["nullable"] == "YES"
        assert cols["activated_at"]["nullable"] == "YES"
        assert cols["created_by_id"]["nullable"] == "YES"
        assert cols["activated_by_id"]["nullable"] == "YES"

    async def test_operation_columns_and_defaults(self, db):
        cols = await _columns(db, "api_operations")
        required = {
            "id", "api_integration_version_id", "operation_key", "operation_id",
            "method", "path", "summary", "api_description",
            "curated_description", "input_schema", "response_schema",
            "tool_name", "is_selected", "sync_status", "created_at", "updated_at",
        }
        assert required <= set(cols)
        assert "tenant_id" not in cols
        assert cols["is_selected"]["nullable"] == "NO"
        assert "false" in (cols["is_selected"]["default"] or "").lower()
        assert cols["sync_status"]["nullable"] == "NO"
        assert "pending" in (cols["sync_status"]["default"] or "")

    async def test_mcp_server_kind_column_default_mcp(self, db):
        cols = await _columns(db, "mcp_servers")
        kind = cols["kind"]
        assert kind["nullable"] == "NO"
        assert kind["udt"] == "mcp_server_kind_enum"
        assert "mcp" in (kind["default"] or "")

    async def test_mcp_tool_api_operation_link_optional_and_unique(self, db):
        cols = await _columns(db, "mcp_tools")
        link = cols["api_operation_id"]
        assert link["nullable"] == "YES"
        assert link["default"] is None
        assert await _constraint_columns(db, "uq_mcp_tools_api_operation_id") == [
            "api_operation_id"
        ]
        server_col = cols["server_id"]
        assert server_col["nullable"] == "NO"

    async def test_tenant_inheritance_columns_absent(self, db):
        for table in (
            "api_integration_profiles",
            "api_integration_versions",
            "api_operations",
        ):
            cols = await _columns(db, table)
            assert "tenant_id" not in cols, table

    async def test_no_new_secret_columns_in_new_tables(self, db):
        forbidden_fragments = (
            "secret", "credential", "password", "encrypted", "token", "api_key",
        )
        for table in (
            "api_integration_profiles",
            "api_integration_versions",
            "api_operations",
        ):
            cols = await _columns(db, table)
            bad = [
                name
                for name in cols
                if any(frag in name.lower() for frag in forbidden_fragments)
            ]
            assert bad == [], (table, bad)
        # Session credentials stay on the existing protected envelope column.
        session_cols = await _columns(db, "mcp_sessions")
        assert "encrypted_credentials" in session_cols


class TestEnums:
    @pytest.mark.parametrize(
        ("enum_name", "expected"),
        [
            ("mcp_server_kind_enum", {"mcp", "api"}),
            ("api_version_status_enum", {"draft", "active", "inactive"}),
            ("api_spec_source_format_enum", {"json", "yaml"}),
            (
                "api_spec_parse_status_enum",
                {"valid", "valid_with_warnings", "invalid"},
            ),
            (
                "http_method_enum",
                {"get", "post", "put", "patch", "delete", "head", "options"},
            ),
            ("api_operation_sync_status_enum", {"pending", "active", "inactive"}),
        ],
    )
    async def test_enum_values(self, db, enum_name, expected):
        assert await _enum_values(db, enum_name) == expected

    async def test_server_status_enum_gained_draft(self, db):
        values = await _enum_values(db, "mcp_server_status_enum")
        assert "draft" in values
        assert {"active", "inactive", "error"} <= values

    async def test_sync_status_has_no_removed_state(self, db):
        values = await _enum_values(db, "api_operation_sync_status_enum")
        assert "removed" not in values


class TestConstraintsAndForeignKeys:
    @pytest.mark.parametrize(
        ("constraint", "columns"),
        [
            (
                "uq_api_integration_profiles_tool_server_id",
                ["tool_server_id"],
            ),
            (
                "uq_api_integration_versions_profile_version_number",
                ["profile_id", "version_number"],
            ),
            (
                "uq_api_operations_version_operation_key",
                ["api_integration_version_id", "operation_key"],
            ),
            ("uq_mcp_tools_api_operation_id", ["api_operation_id"]),
            ("uq_mcp_session_server_name", ["server_id", "name"]),
        ],
    )
    async def test_unique_constraints(self, db, constraint, columns):
        assert await _constraint_columns(db, constraint) == columns

    @pytest.mark.parametrize(
        ("constraint", "rule"),
        [
            ("api_integration_profiles_tool_server_id_fkey", "c"),
            ("api_integration_versions_profile_id_fkey", "c"),
            ("api_operations_api_integration_version_id_fkey", "c"),
            ("api_integration_versions_base_version_id_fkey", "n"),
            ("fk_api_integration_profiles_active_version_id", "n"),
            ("fk_mcp_tools_api_operation_id", "n"),
        ],
    )
    async def test_foreign_key_delete_rules(self, db, constraint, rule):
        assert await _fk_delete_rule(db, constraint) == rule


class TestPreExistingMcpBackfillAndRoundTrip:
    async def test_upgrade_backfill_and_downgrade_upgrade_round_trip(self):
        admin_url = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/postgres"
        scratch_name = f"parthenon_apiint_mig_{uuid.uuid4().hex[:8]}"
        scratch_url = (
            "postgresql+asyncpg://parthenon:parthenon@localhost:5432/" + scratch_name
        )

        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                await conn.execute(text(f'CREATE DATABASE "{scratch_name}"'))
        except Exception as exc:  # noqa: BLE001
            await admin.dispose()
            pytest.skip(f"cannot create a scratch database: {exc}")

        try:
            parent = _alembic(["upgrade", DOWN_REVISION], scratch_url)
            assert parent.returncode == 0, parent.stderr[-3000:]

            tenant_id = uuid.uuid4()
            server_id = uuid.uuid4()
            session_id = uuid.uuid4()
            tool_id = uuid.uuid4()
            engine = create_async_engine(scratch_url)
            try:
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO tenants "
                            "(id, name, slug, status, admin_contact_role, is_system_tenant, is_onboarded) "
                            "VALUES (:id, 'Mig Tenant', 'mig-tenant', 'active', 'tenant_admin', false, false)"
                        ),
                        {"id": tenant_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO mcp_servers "
                            "(id, tenant_id, name, slug, base_url, status) "
                            "VALUES (:id, :tid, 'Existing MCP', 'existing-mcp', 'https://mcp.test', 'active')"
                        ),
                        {"id": server_id, "tid": tenant_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO mcp_sessions "
                            "(id, server_id, name, auth_type, credential_requirement, "
                            "requires_reauth, is_active, is_default) "
                            "VALUES (:id, :sid, 'legacy', 'api_key', 'platform_held', false, true, true)"
                        ),
                        {"id": session_id, "sid": server_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO mcp_tools "
                            "(id, server_id, tenant_id, name, original_name, description, input_schema, is_active) "
                            "VALUES (:id, :sid, :tid, 'existing-mcp____ping', 'ping', 'legacy tool', '{}'::json, true)"
                        ),
                        {"id": tool_id, "sid": server_id, "tid": tenant_id},
                    )
            finally:
                await engine.dispose()

            upgrade = _alembic(["upgrade", "head"], scratch_url)
            assert upgrade.returncode == 0, upgrade.stderr[-3000:]

            engine = create_async_engine(scratch_url)
            try:
                async with engine.connect() as conn:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT kind, status, name, slug FROM mcp_servers WHERE id = :id"
                            ),
                            {"id": server_id},
                        )
                    ).fetchone()
                    assert row == ("mcp", "active", "Existing MCP", "existing-mcp")
                    tool_row = (
                        await conn.execute(
                            text(
                                "SELECT name, original_name, api_operation_id, is_active "
                                "FROM mcp_tools WHERE id = :id"
                            ),
                            {"id": tool_id},
                        )
                    ).fetchone()
                    assert tool_row == ("existing-mcp____ping", "ping", None, True)
                    session_name = (
                        await conn.execute(
                            text("SELECT name FROM mcp_sessions WHERE id = :id"),
                            {"id": session_id},
                        )
                    ).scalar_one()
                    assert session_name == "legacy"
                    assert (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM mcp_servers")
                        )
                    ).scalar_one() == 1
                    assert (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM api_integration_profiles")
                        )
                    ).scalar_one() == 0
            finally:
                await engine.dispose()

            # Downgrade one step then re-upgrade: existing MCP data survives.
            downgrade = _alembic(["downgrade", "-1"], scratch_url)
            assert downgrade.returncode == 0, downgrade.stderr[-3000:]
            engine = create_async_engine(scratch_url)
            try:
                async with engine.connect() as conn:
                    tables = (
                        await conn.execute(
                            text(
                                "SELECT COUNT(*) FROM information_schema.tables "
                                "WHERE table_schema='public' AND table_name IN "
                                "('api_integration_profiles','api_integration_versions','api_operations')"
                            )
                        )
                    ).scalar_one()
                    assert tables == 0
                    row = (
                        await conn.execute(
                            text(
                                "SELECT name, slug, status FROM mcp_servers WHERE id = :id"
                            ),
                            {"id": server_id},
                        )
                    ).fetchone()
                    assert row == ("Existing MCP", "existing-mcp", "active")
                    tool_count = (
                        await conn.execute(text("SELECT COUNT(*) FROM mcp_tools"))
                    ).scalar_one()
                    assert tool_count == 1
            finally:
                await engine.dispose()

            reupgrade = _alembic(["upgrade", "head"], scratch_url)
            assert reupgrade.returncode == 0, reupgrade.stderr[-3000:]
            engine = create_async_engine(scratch_url)
            try:
                async with engine.connect() as conn:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT kind, status FROM mcp_servers WHERE id = :id"
                            ),
                            {"id": server_id},
                        )
                    ).fetchone()
                    assert row == ("mcp", "active")
                    assert (
                        await conn.execute(text("SELECT COUNT(*) FROM mcp_tools"))
                    ).scalar_one() == 1
                    assert (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM mcp_sessions")
                        )
                    ).scalar_one() == 1
            finally:
                await engine.dispose()
        finally:
            async with admin.connect() as conn:
                await conn.execute(
                    text(f'DROP DATABASE IF EXISTS "{scratch_name}" WITH (FORCE)')
                )
            await admin.dispose()
