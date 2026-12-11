"""Real-PostgreSQL schema and migration tests for platform email + verification.

Runs against the migration-applied ``parthenon_test`` database using
``information_schema`` / ``pg_catalog`` (never ORM metadata), so a mocked suite
cannot hide an unapplied migration.  Covers:

* the four new tables and the two account columns (nullability/defaults);
* the provider-family, consumer, delivery-status, verification-status/source
  and audit enum members;
* the singleton uniqueness, duplicate ``(integration, key)`` rejection, unique
  verification digest and ``ON DELETE`` semantics (properties cascade,
  delivery ``integration_id`` clears);
* the grandfathering backfill on a disposable scratch database;
* the absence of any body/subject/link/token/credential column and of a stored
  integration ``status`` (availability is derived).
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


def _db_url() -> str:
    return os.environ.get("PARTHENON_SCHEMA_TEST_DB_URL", TEST_DB_URL)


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
    engine = create_async_engine(_db_url())
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


async def _scalar(db, query: str, params: dict | None = None):
    result = await db.execute(text(query), params or {})
    row = result.fetchone()
    return row[0] if row else None


async def _column(db, table: str, column: str) -> dict | None:
    result = await db.execute(
        text(
            "SELECT data_type, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    )
    row = result.fetchone()
    return {"type": row[0], "nullable": row[1], "default": row[2]} if row else None


def _uid() -> uuid.UUID:
    return uuid.uuid4()


async def _insert_integration(db, *, singleton_key: str = "platform") -> uuid.UUID:
    integration_id = _uid()
    await db.execute(
        text(
            "INSERT INTO platform_email_integrations "
            "(id, singleton_key, provider_family, sender_address, sender_name, enabled) "
            "VALUES (:id, :key, 'smtp', 'platform@example.test', NULL, true)"
        ),
        {"id": integration_id, "key": singleton_key},
    )
    return integration_id


async def _cleanup_integration(db, integration_id: uuid.UUID) -> None:
    await db.rollback()
    await db.execute(
        text("DELETE FROM platform_email_deliveries WHERE integration_id = :i"),
        {"i": integration_id},
    )
    await db.execute(
        text("DELETE FROM platform_email_integration_properties WHERE integration_id = :i"),
        {"i": integration_id},
    )
    await db.execute(
        text("DELETE FROM platform_email_integrations WHERE id = :i"), {"i": integration_id}
    )
    await db.commit()


class TestSchemaObjects:
    @pytest.mark.parametrize(
        "table",
        [
            "platform_email_integrations",
            "platform_email_integration_properties",
            "platform_email_deliveries",
            "email_verification_requests",
        ],
    )
    async def test_table_exists(self, db, table):
        count = await _scalar(
            db,
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = :t",
            {"t": table},
        )
        assert count == 1

    async def test_account_gate_columns(self, db):
        status = await _column(db, "platform_users", "email_status")
        assert status is not None
        assert status["nullable"] == "NO"
        assert "unverified" in (status["default"] or "")
        verified_at = await _column(db, "platform_users", "email_verified_at")
        assert verified_at is not None
        assert verified_at["nullable"] == "YES"

    async def test_delivery_integration_reference_is_nullable(self, db):
        column = await _column(db, "platform_email_deliveries", "integration_id")
        assert column is not None
        assert column["nullable"] == "YES"

    async def test_property_unique_key_columns(self, db):
        for column in ("integration_id", "key", "encrypted_value", "is_secret"):
            info = await _column(db, "platform_email_integration_properties", column)
            assert info is not None, f"missing property column {column}"
        assert (
            await _column(
                db, "email_verification_requests", "token_digest"
            )
        )["nullable"] == "NO"

    async def test_no_stored_availability_status_column(self, db):
        assert await _column(db, "platform_email_integrations", "status") is None

    @pytest.mark.parametrize(
        ("table", "forbidden"),
        [
            (
                "platform_email_deliveries",
                {
                    "body",
                    "subject",
                    "link",
                    "token",
                    "token_digest",
                    "credential",
                    "encrypted_credential",
                },
            ),
            (
                "email_verification_requests",
                {"token", "raw_token", "body", "subject", "link", "credential"},
            ),
            (
                "platform_email_integration_properties",
                {"value", "plaintext", "credential"},
            ),
        ],
    )
    async def test_no_content_or_credential_columns(self, db, table, forbidden):
        result = await db.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t"
            ),
            {"t": table},
        )
        columns = {row[0] for row in result.fetchall()}
        assert forbidden.isdisjoint(columns), (table, forbidden & columns)


class TestEnums:
    @pytest.mark.parametrize(
        ("enum_name", "expected"),
        [
            ("platform_email_provider_family_enum", {"smtp", "sendgrid", "resend"}),
            (
                "platform_email_consumer_enum",
                {
                    "registration_verification",
                    "password_reset",
                    "password_changed",
                    "test_send",
                },
            ),
            ("platform_email_delivery_status_enum", {"pending", "delivered", "failed"}),
            (
                "email_verification_request_status_enum",
                {"pending", "used", "expired", "superseded", "revoked"},
            ),
            (
                "email_verification_request_source_enum",
                {"registration", "resend", "operator_assisted"},
            ),
            ("email_status_enum", {"unverified", "verified"}),
        ],
    )
    async def test_enum_values(self, db, enum_name, expected):
        result = await db.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e "
                "JOIN pg_type t ON t.oid = e.enumtypid WHERE t.typname = :n"
            ),
            {"n": enum_name},
        )
        assert {row[0] for row in result.fetchall()} == expected

    async def test_audit_enum_gained_the_seven_members(self, db):
        result = await db.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e "
                "JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'tenant_audit_event_type_enum'"
            )
        )
        values = {row[0] for row in result.fetchall()}
        expected = {
            "platform_email_integration_created",
            "platform_email_integration_updated",
            "platform_email_integration_tested",
            "platform_email_integration_disabled",
            "platform_email_integration_removed",
            "platform_email_verification_requested",
            "platform_email_verification_completed",
        }
        assert expected <= values


class TestConstraints:
    async def test_singleton_constraint_rejects_a_second_integration(self, db):
        first = await _insert_integration(db)
        await db.commit()
        try:
            with pytest.raises(Exception):
                await _insert_integration(db)
            await db.rollback()
        finally:
            await _cleanup_integration(db, first)

    async def test_duplicate_property_key_rejected(self, db):
        integration_id = await _insert_integration(db)
        await db.execute(
            text(
                "INSERT INTO platform_email_integration_properties "
                "(id, integration_id, key, encrypted_value, is_secret) "
                "VALUES (:id, :i, 'smtp_host', 'phnv1$p$x', false)"
            ),
            {"id": _uid(), "i": integration_id},
        )
        await db.commit()
        try:
            with pytest.raises(Exception):
                await db.execute(
                    text(
                        "INSERT INTO platform_email_integration_properties "
                        "(id, integration_id, key, encrypted_value, is_secret) "
                        "VALUES (:id, :i, 'smtp_host', 'phnv1$p$y', false)"
                    ),
                    {"id": _uid(), "i": integration_id},
                )
            await db.rollback()
        finally:
            await _cleanup_integration(db, integration_id)

    async def test_duplicate_verification_digest_rejected(self, db):
        user_id = _uid()
        digest = f"digest-{_uid().hex}"
        await db.execute(
            text(
                "INSERT INTO platform_users "
                "(id, sub, email, display_name, first_seen_at, last_seen_at, email_status) "
                "VALUES (:id, :sub, :email, 'User', now(), now(), 'unverified')"
            ),
            {"id": user_id, "sub": f"platform_account:{_uid()}", "email": f"{_uid()}@example.test"},
        )
        insert = text(
            "INSERT INTO email_verification_requests "
            "(id, platform_user_id, email, token_digest, status, request_source, expires_at) "
            "VALUES (:id, :u, :email, :digest, 'pending', 'registration', now() + interval '24 hours')"
        )
        try:
            await db.execute(insert, {"id": _uid(), "u": user_id, "email": "u@example.test", "digest": digest})
            await db.commit()
            with pytest.raises(Exception):
                await db.execute(insert, {"id": _uid(), "u": user_id, "email": "u@example.test", "digest": digest})
            await db.rollback()
        finally:
            await db.rollback()
            await db.execute(
                text("DELETE FROM email_verification_requests WHERE platform_user_id = :u"),
                {"u": user_id},
            )
            await db.execute(
                text("DELETE FROM platform_users WHERE id = :u"), {"u": user_id}
            )
            await db.commit()

    async def test_removing_integration_cascades_properties_and_nulls_delivery(
        self, db
    ):
        integration_id = await _insert_integration(db)
        await db.execute(
            text(
                "INSERT INTO platform_email_integration_properties "
                "(id, integration_id, key, encrypted_value, is_secret) "
                "VALUES (:id, :i, 'smtp_host', 'phnv1$p$x', false)"
            ),
            {"id": _uid(), "i": integration_id},
        )
        delivery_id = _uid()
        await db.execute(
            text(
                "INSERT INTO platform_email_deliveries "
                "(id, integration_id, consumer, recipient_address, sender_address, status) "
                "VALUES (:id, :i, 'test_send', 'ops@example.test', 'platform@example.test', 'delivered')"
            ),
            {"id": delivery_id, "i": integration_id},
        )
        await db.commit()

        try:
            await db.execute(
                text("DELETE FROM platform_email_integrations WHERE id = :i"),
                {"i": integration_id},
            )
            await db.commit()

            assert (
                await _scalar(
                    db,
                    "SELECT COUNT(*) FROM platform_email_integration_properties "
                    "WHERE integration_id = :i",
                    {"i": integration_id},
                )
                == 0
            )
            row = (
                await db.execute(
                    text(
                        "SELECT integration_id, recipient_address "
                        "FROM platform_email_deliveries WHERE id = :d"
                    ),
                    {"d": delivery_id},
                )
            ).fetchone()
            assert row is not None
            assert row[0] is None  # historical evidence survives, reference nulled
            assert row[1] == "ops@example.test"
        finally:
            await db.rollback()
            await db.execute(
                text("DELETE FROM platform_email_deliveries WHERE id = :d"),
                {"d": delivery_id},
            )
            await db.execute(
                text("DELETE FROM platform_email_integrations WHERE id = :i"),
                {"i": integration_id},
            )
            await db.commit()

    async def test_email_status_defaults_to_unverified_for_new_rows(self, db):
        user_id = _uid()
        try:
            await db.execute(
                text(
                    "INSERT INTO platform_users "
                    "(id, sub, email, display_name, first_seen_at, last_seen_at) "
                    "VALUES (:id, :sub, :email, 'Default User', now(), now())"
                ),
                {
                    "id": user_id,
                    "sub": f"platform_account:{_uid()}",
                    "email": f"{_uid()}@example.test",
                },
            )
            row = (
                await db.execute(
                    text(
                        "SELECT email_status, email_verified_at "
                        "FROM platform_users WHERE id = :id"
                    ),
                    {"id": user_id},
                )
            ).fetchone()
            assert row[0] == "unverified"
            assert row[1] is None
            await db.commit()
        finally:
            await db.rollback()
            await db.execute(
                text("DELETE FROM platform_users WHERE id = :id"), {"id": user_id}
            )
            await db.commit()


class TestGrandfatheringBackfill:
    async def test_pre_existing_accounts_become_verified_on_upgrade(self):
        """A scratch database: migrate to the gate's parent revision, insert a
        pre-existing account, upgrade head, and read it back ``verified``."""
        admin_url = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/postgres"
        scratch_name = f"parthenon_email_mig_{uuid.uuid4().hex[:8]}"
        scratch_url = (
            "postgresql+asyncpg://parthenon:parthenon@localhost:5432/" + scratch_name
        )

        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                await conn.execute(text(f'CREATE DATABASE "{scratch_name}"'))
        except Exception as exc:  # noqa: BLE001 — no PG → cannot prove here
            await admin.dispose()
            pytest.skip(f"cannot create a scratch database: {exc}")

        try:
            parent = _alembic(["upgrade", "d1e2f3a4b5c6"], scratch_url)
            assert parent.returncode == 0, parent.stderr[-3000:]

            engine = create_async_engine(scratch_url)
            user_id = _uid()
            try:
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO platform_users "
                            "(id, sub, email, display_name, first_seen_at, last_seen_at) "
                            "VALUES (:id, :sub, :email, 'Legacy User', now(), now())"
                        ),
                        {
                            "id": user_id,
                            "sub": f"legacy:{user_id}",
                            "email": f"legacy-{user_id.hex[:8]}@example.test",
                        },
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
                                "SELECT email_status, email_verified_at "
                                "FROM platform_users WHERE id = :id"
                            ),
                            {"id": user_id},
                        )
                    ).fetchone()
                    assert row[0] == "verified"
                    assert row[1] is not None
            finally:
                await engine.dispose()
        finally:
            async with admin.connect() as conn:
                await conn.execute(
                    text(f'DROP DATABASE IF EXISTS "{scratch_name}" WITH (FORCE)')
                )
            await admin.dispose()


@pytest.mark.skipif(
    os.environ.get("PARTHENON_TEST_MIGRATION_CYCLE") != "1",
    reason=(
        "Downgrade/re-upgrade mutates the shared schema; run explicitly with "
        "PARTHENON_TEST_MIGRATION_CYCLE=1 against a disposable database."
    ),
)
class TestMigrationReversibility:
    async def test_downgrade_and_upgrade_round_trip(self):
        database_url = _db_url()
        downgrade = _alembic(["downgrade", "d1e2f3a4b5c6"], database_url)
        assert downgrade.returncode == 0, downgrade.stderr[-3000:]
        engine = create_async_engine(database_url)
        try:
            async with engine.connect() as conn:
                count = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_name IN "
                            "('platform_email_integrations', "
                            "'platform_email_integration_properties', "
                            "'platform_email_deliveries', "
                            "'email_verification_requests')"
                        )
                    )
                ).scalar()
                assert count == 0
        finally:
            await engine.dispose()
            upgrade = _alembic(["upgrade", "head"], database_url)
            assert upgrade.returncode == 0, upgrade.stderr[-3000:]
