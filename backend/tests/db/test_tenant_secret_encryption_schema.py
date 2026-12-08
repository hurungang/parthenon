"""Real-database schema verification for ``encrypt-tenant-secrets`` (Phase 2.7).

Runs against the migration-applied PostgreSQL database and asserts the
schema invariants of migration ``ee6af96ab191`` via ``information_schema`` /
``pg_catalog`` (never ORM metadata):

* the two new tables exist (``tenant_data_keys``, ``key_rotation_runs``);
* both partial unique indexes exist (one active key per tenant scope and one
  for the platform scope) and the one-running-run-per-scope index exists;
* the tenant and rotation FKs are present;
* the two ``encrypted_oauth_client_secret`` columns exist and are nullable;
* exactly one ``active`` data key per scope is enforced at the DB level;
* representative rows insert (rotation run referencing an existing key).

Reversibility (downgrade → re-upgrade of ``ee6af96ab191``) was verified
manually against the development database::

    cd backend
    python -m alembic downgrade b3c4d5e6f7a8   # drops the two tables + columns
    python -m alembic upgrade head              # recreates them, head restored

``TestMigrationReversibility`` repeats that cycle in-test, gated behind
``PARTHENON_TEST_MIGRATION_CYCLE=1`` because it mutates the SHARED database
schema (same convention as ``tests/db/test_tenant_schema_migration.py``).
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


@pytest.fixture(scope="module")
def real_db_url():
    """The migration-applied development database."""
    url = os.environ.get("DATABASE_URL", "")
    if "parthenon_test" in url or not url:
        url = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"
    if "postgresql://" in url and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif "postgresql+psycopg2://" in url:
        url = url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    return url


@pytest_asyncio.fixture
async def db(real_db_url):
    """Per-test engine+session (asyncpg connections are loop-bound)."""
    engine = create_async_engine(real_db_url)
    SessionLocal = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


async def _scalar(db, query: str, params: dict | None = None):
    result = await db.execute(text(query), params or {})
    row = result.fetchone()
    return row[0] if row else None


# ── New tables / columns ─────────────────────────────────────────────────────


class TestSchemaObjects:
    async def test_tenant_data_keys_table_exists(self, db):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_name = 'tenant_data_keys' AND table_schema = 'public'",
        )
        assert count == 1

    async def test_key_rotation_runs_table_exists(self, db):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_name = 'key_rotation_runs' AND table_schema = 'public'",
        )
        assert count == 1

    @pytest.mark.parametrize(
        "table", ["mcp_servers", "mcp_sessions"]
    )
    async def test_encrypted_oauth_client_secret_column_exists_nullable(
        self, db, table
    ):
        nullable = await _scalar(
            db,
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = 'encrypted_oauth_client_secret' "
            "AND table_schema = 'public'",
            {"t": table},
        )
        assert nullable == "YES", (
            f"{table}.encrypted_oauth_client_secret must exist and be nullable"
        )


# ── Partial unique indexes ───────────────────────────────────────────────────


class TestPartialUniqueIndexes:
    async def test_one_active_key_per_index(self, db):
        defs = await db.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE tablename = 'tenant_data_keys' AND schemaname = 'public' "
                "AND indexname IN ('uq_tenant_data_keys_active_tenant', "
                "'uq_tenant_data_keys_active_platform')"
            )
        )
        rows = {row[0]: row[1] for row in defs.fetchall()}
        assert set(rows) == {
            "uq_tenant_data_keys_active_tenant",
            "uq_tenant_data_keys_active_platform",
        }
        assert "UNIQUE" in rows["uq_tenant_data_keys_active_tenant"].upper()
        assert "WHERE" in rows["uq_tenant_data_keys_active_tenant"].upper()
        assert "tenant_id IS NOT NULL" in rows["uq_tenant_data_keys_active_tenant"]
        assert "UNIQUE" in rows["uq_tenant_data_keys_active_platform"].upper()
        assert "WHERE" in rows["uq_tenant_data_keys_active_platform"].upper()
        assert "tenant_id IS NULL" in rows["uq_tenant_data_keys_active_platform"]

    async def test_one_running_rotation_per_scope_index(self, db):
        definition = await _scalar(
            db,
            "SELECT indexdef FROM pg_indexes "
            "WHERE tablename = 'key_rotation_runs' "
            "AND indexname = 'uq_key_rotation_runs_one_running_per_scope'",
        )
        assert definition is not None
        assert "UNIQUE" in definition.upper()
        assert "WHERE" in definition.upper()
        assert "running" in definition


# ── Foreign keys ─────────────────────────────────────────────────────────────


class TestForeignKeys:
    @pytest.mark.parametrize(
        "table,column,referenced_table",
        [
            ("tenant_data_keys", "tenant_id", "tenants"),
            ("key_rotation_runs", "tenant_id", "tenants"),
            ("key_rotation_runs", "data_key_id", "tenant_data_keys"),
        ],
    )
    async def test_foreign_key_exists(self, db, table, column, referenced_table):
        count = await _scalar(
            db,
            """
            SELECT COUNT(*)
            FROM pg_constraint c
            JOIN pg_class src ON src.oid = c.conrelid
            JOIN pg_class dst ON dst.oid = c.confrelid
            JOIN pg_attribute a ON a.attrelid = src.oid AND a.attnum = ANY(c.conkey)
            WHERE c.contype = 'f'
              AND src.relname = :table
              AND dst.relname = :ref
              AND a.attname = :column
            """,
            {"table": table, "ref": referenced_table, "column": column},
        )
        assert count == 1, f"{table}.{column} -> {referenced_table} FK missing"


# ── Behavioural constraints ──────────────────────────────────────────────────


def _tenant_id() -> uuid.UUID:
    return uuid.uuid4()


class TestConstraints:
    async def _create_tenant(self, db, tenant_id: uuid.UUID) -> None:
        await db.execute(
            text(
                "INSERT INTO tenants (id, name, slug, status, is_system_tenant, "
                "is_onboarded, admin_contact_role) VALUES "
                "(:id, :name, :slug, 'active', false, false, 'tenant_admin')"
            ),
            {
                "id": tenant_id,
                "name": f"Secret {tenant_id.hex[:6]}",
                "slug": f"secret-{tenant_id.hex[:8]}",
            },
        )

    async def _insert_key(
        self, db, *, tenant_id, scope: str, key_version: int, status: str
    ) -> None:
        await db.execute(
            text(
                "INSERT INTO tenant_data_keys "
                "(id, tenant_id, scope, key_version, external_key_generation, "
                "wrapped_key_material, status) VALUES "
                "(:id, :tenant_id, :scope, :kv, 'primary', :wrapped, :status)"
            ),
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "scope": scope,
                "kv": key_version,
                "wrapped": "phnwk1$primary$test-only",
                "status": status,
            },
        )

    async def test_one_active_key_per_tenant_scope(self, db):
        tenant_id = _tenant_id()
        try:
            await self._create_tenant(db, tenant_id)
            await self._insert_key(
                db, tenant_id=tenant_id, scope="tenant", key_version=1, status="active"
            )
            await db.commit()

            with pytest.raises(Exception):
                await self._insert_key(
                    db,
                    tenant_id=tenant_id,
                    scope="tenant",
                    key_version=2,
                    status="active",
                )
            await db.rollback()

            # A retired generation may coexist with the active one.
            await self._insert_key(
                db, tenant_id=tenant_id, scope="tenant", key_version=2, status="retired"
            )
            await db.commit()
        finally:
            await db.rollback()
            await db.execute(
                text("DELETE FROM tenant_data_keys WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
            await db.execute(
                text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id}
            )
            await db.commit()

    async def test_only_one_active_platform_key(self, db):
        existing = await _scalar(
            db,
            "SELECT COUNT(*) FROM tenant_data_keys "
            "WHERE status = 'active' AND tenant_id IS NULL",
        )
        if existing:
            pytest.skip("an active platform-scope key already exists")

        try:
            await self._insert_key(
                db, tenant_id=None, scope="platform", key_version=1, status="active"
            )
            await db.commit()
            with pytest.raises(Exception):
                await self._insert_key(
                    db, tenant_id=None, scope="platform", key_version=2, status="active"
                )
            await db.rollback()
        finally:
            await db.rollback()
            await db.execute(
                text(
                    "DELETE FROM tenant_data_keys "
                    "WHERE tenant_id IS NULL AND external_key_generation = 'primary' "
                    "AND wrapped_key_material = 'phnwk1$primary$test-only'"
                )
            )
            await db.commit()

    async def test_rotation_run_rejects_unknown_tenant(self, db):
        with pytest.raises(Exception):
            await db.execute(
                text(
                    "INSERT INTO key_rotation_runs "
                    "(id, tenant_id, scope, status) "
                    "VALUES (:id, :tenant_id, 'tenant_data_key', 'queued')"
                ),
                {"id": uuid.uuid4(), "tenant_id": uuid.uuid4()},
            )
        await db.rollback()

    async def test_representative_rows_insert(self, db):
        """A rotation run can reference an existing key and tenant, and the
        one-running-run-per-scope index rejects a second running run."""
        tenant_id = _tenant_id()
        key_id = uuid.uuid4()
        try:
            await self._create_tenant(db, tenant_id)
            await db.execute(
                text(
                    "INSERT INTO tenant_data_keys "
                    "(id, tenant_id, scope, key_version, external_key_generation, "
                    "wrapped_key_material, status) VALUES "
                    "(:id, :t, 'tenant', 1, 'primary', :wrapped, 'active')"
                ),
                {"id": key_id, "t": tenant_id, "wrapped": "phnwk1$primary$test-only"},
            )
            await db.execute(
                text(
                    "INSERT INTO key_rotation_runs "
                    "(id, tenant_id, data_key_id, scope, status) VALUES "
                    "(:id, :t, :key_id, 'tenant_data_key', 'running')"
                ),
                {"id": uuid.uuid4(), "t": tenant_id, "key_id": key_id},
            )
            await db.commit()

            with pytest.raises(Exception):
                await db.execute(
                    text(
                        "INSERT INTO key_rotation_runs "
                        "(id, tenant_id, data_key_id, scope, status) VALUES "
                        "(:id, :t, :key_id, 'tenant_data_key', 'running')"
                    ),
                    {"id": uuid.uuid4(), "t": tenant_id, "key_id": key_id},
                )
            await db.rollback()
        finally:
            await db.rollback()
            await db.execute(
                text("DELETE FROM key_rotation_runs WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
            await db.execute(
                text("DELETE FROM tenant_data_keys WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
            await db.execute(
                text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id}
            )
            await db.commit()


# ── Reversibility (gated: mutates the shared DB schema) ──────────────────────


@pytest.mark.skipif(
    os.environ.get("PARTHENON_TEST_MIGRATION_CYCLE") != "1",
    reason=(
        "Downgrade/re-upgrade mutates the SHARED development database schema; "
        "run explicitly with PARTHENON_TEST_MIGRATION_CYCLE=1 against a "
        "disposable database. The cycle was also verified manually for "
        "migration ee6af96ab191 (see module docstring)."
    ),
)
class TestMigrationReversibility:
    async def test_downgrade_removes_only_additions_then_upgrade_restores(
        self, real_db_url
    ):
        env = {**os.environ, "DATABASE_URL": real_db_url}

        def _alembic(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(
                [sys.executable, "-m", "alembic", *args],
                capture_output=True,
                text=True,
                cwd=str(_BACKEND_ROOT),
                env=env,
                check=False,
            )

        try:
            downgrade = _alembic("downgrade", "b3c4d5e6f7a8")
            assert downgrade.returncode == 0, downgrade.stderr[-2000:]

            engine = create_async_engine(real_db_url)
            try:
                async with engine.connect() as conn:
                    tables = await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_name IN ('tenant_data_keys', 'key_rotation_runs')"
                        )
                    )
                    assert tables.scalar() == 0
                    columns = await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.columns "
                            "WHERE column_name = 'encrypted_oauth_client_secret' "
                            "AND table_name IN ('mcp_servers', 'mcp_sessions')"
                        )
                    )
                    assert columns.scalar() == 0
            finally:
                await engine.dispose()
        finally:
            upgrade = _alembic("upgrade", "head")
            assert upgrade.returncode == 0, upgrade.stderr[-2000:]
