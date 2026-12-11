"""Email verification workspace schema (real migrated PostgreSQL DB).

Verifies migration ``08cb23325fe1`` against ``information_schema`` /
``pg_constraint`` (never ORM metadata):

* ``email_verification_requests.tenant_id`` exists, is NULLABLE (existing rows
  stay valid) and is indexed;
* its foreign key targets ``tenants.id`` with ``ON DELETE SET NULL`` (the
  request survives its workspace — it is the security record);
* ``tenant_audit_event_type_enum`` carries ``workspace_sign_in`` so the
  sign-in/selection event is auditable through the existing table.
"""
from __future__ import annotations

import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")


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


class TestWorkspaceColumn:
    async def test_tenant_id_is_nullable_uuid(self, db):
        row = (
            await db.execute(
                text(
                    "SELECT data_type, is_nullable, udt_name "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "AND table_name = 'email_verification_requests' "
                    "AND column_name = 'tenant_id'"
                )
            )
        ).fetchone()
        assert row is not None, "email_verification_requests.tenant_id missing"
        _data_type, is_nullable, udt_name = row
        assert is_nullable == "YES", "tenant_id must stay nullable (legacy rows)"
        assert udt_name == "uuid"

    async def test_tenant_id_is_indexed(self, db):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM pg_indexes "
            "WHERE schemaname = 'public' "
            "AND tablename = 'email_verification_requests' "
            "AND indexdef LIKE '%tenant_id%'",
        )
        assert count >= 1, "email_verification_requests.tenant_id must be indexed"

    async def test_foreign_key_targets_tenants_on_delete_set_null(self, db):
        row = (
            await db.execute(
                text(
                    "SELECT c.confdeltype::text, "
                    "       (SELECT t.relname FROM pg_class t "
                    "        WHERE t.oid = c.confrelid) AS target "
                    "FROM pg_constraint c "
                    "JOIN pg_class src ON src.oid = c.conrelid "
                    "JOIN pg_namespace n ON n.oid = src.relnamespace "
                    "WHERE c.contype = 'f' "
                    "AND n.nspname = 'public' "
                    "AND src.relname = 'email_verification_requests' "
                    "AND c.conkey = ARRAY[("
                    "  SELECT a.attnum FROM pg_attribute a "
                    "  WHERE a.attrelid = src.oid AND a.attname = 'tenant_id'"
                    ")]::smallint[]"
                )
            )
        ).fetchone()
        assert row is not None, "tenant_id has no foreign key to tenants"
        confdeltype, target = row
        assert target == "tenants"
        # 'n' == ON DELETE SET NULL
        assert confdeltype == "n"


class TestAuditEventValue:
    async def test_workspace_sign_in_audit_value_exists(self, db):
        value = await _scalar(
            db,
            "SELECT COUNT(*) FROM pg_enum e "
            "JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname = 'tenant_audit_event_type_enum' "
            "AND e.enumlabel = 'workspace_sign_in'",
        )
        assert value == 1
