"""Schema & migration verification for builtin-agent-identities (Phase 1).

Asserts the additive schema took effect — not just behaviour:

- ``agent_identities.identity_kind`` is NOT NULL, server-defaults to
  ``provider_backed``, and every pre-existing row reads ``provider_backed``.
- ``mcp_sessions.credential_requirement`` is NOT NULL, server-defaults to
  ``platform_held``, and existing sessions were backfilled from ``auth_type``.
- ``mcp_tools.requires_per_identity_credentials`` is a nullable override.
- ``tenant_licenses.max_builtin_agent_identities`` is nullable with no default.
- ``quota_type_enum`` contains ``builtin_agent_identities``.
- The migration file exists and chains onto the prior head.

Structural assertions run against the declared ORM metadata (SQLite-safe, like
``test_token_health_schema.py``); the enum-type and default assertions that
need a real native enum are additionally guarded by Postgres availability.
"""
from __future__ import annotations

import glob
import os

import pytest

from app.db.models.agents import AgentIdentity, AgentIdentityKind
from app.db.models.mcp_hub import (
    CredentialRequirement,
    McpSession,
    McpTool,
)
from app.db.models.tenant_license import TenantLicense
from app.db.models.tenant_quota_usage import QuotaType

REVISION = "b3c4d5e6f7a8"


# ── Declarative metadata (schema shape) ──────────────────────────────────────


class TestDeclaredSchema:
    def test_identity_kind_column_not_null_with_default(self):
        col = AgentIdentity.__table__.columns["identity_kind"]
        assert col.nullable is False
        assert col.server_default is not None
        assert "provider_backed" in str(col.server_default.arg)
        assert col.default is not None
        assert col.default.arg in {
            AgentIdentityKind.provider_backed,
            AgentIdentityKind.provider_backed.value,
        }

    def test_identity_kind_enum_members(self):
        assert {k.value for k in AgentIdentityKind} == {"provider_backed", "built_in"}

    def test_credential_requirement_column_not_null_with_default(self):
        col = McpSession.__table__.columns["credential_requirement"]
        assert col.nullable is False
        assert col.server_default is not None
        assert "platform_held" in str(col.server_default.arg)
        assert col.default is not None
        assert col.default.arg in {
            CredentialRequirement.platform_held,
            CredentialRequirement.platform_held.value,
        }

    def test_credential_requirement_enum_members(self):
        assert {c.value for c in CredentialRequirement} == {
            "platform_held",
            "per_identity",
            "none",
        }

    def test_tool_override_nullable(self):
        col = McpTool.__table__.columns["requires_per_identity_credentials"]
        assert col.nullable is True
        assert col.default is None
        assert col.server_default is None

    def test_license_builtin_limit_nullable_no_default(self):
        col = TenantLicense.__table__.columns["max_builtin_agent_identities"]
        assert col.nullable is True
        assert col.default is None
        assert col.server_default is None

    def test_quota_type_has_builtin_agent_identities(self):
        assert "builtin_agent_identities" in {q.value for q in QuotaType}
        assert len(QuotaType) == 4


# ── Migration file ───────────────────────────────────────────────────────────


class TestMigrationFile:
    def test_builtin_identities_migration_exists_and_chains(self):
        versions = os.path.join(
            os.path.dirname(__file__), "..", "..", "alembic", "versions"
        )
        files = glob.glob(os.path.join(versions, f"{REVISION}_*.py"))
        assert files, f"migration {REVISION} missing"
        content = open(files[0]).read()
        assert f'revision: str = "{REVISION}"' in content
        assert 'down_revision: str | None = "f2a3b4c5d6e7"' in content
        # Additive enum value introduced in its own guarded statement.
        assert "ADD VALUE IF NOT EXISTS 'builtin_agent_identities'" in content
        # No parameterized DDL.
        assert "bindparams" not in content


# ── Live Postgres (native enum + real defaults/backfill) ─────────────────────

REQUIRES_POSTGRES = pytest.mark.skipif(
    not os.environ.get("PARTHENON_DATABASE_URL", "").startswith("postgresql"),
    reason="Requires a real Postgres database (PARTHENON_DATABASE_URL must be postgresql://...)",
)


def _run_sql(fetch: str, sql: str, **params):
    """Run one read-only query against the real DB via the asyncpg driver."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = os.environ["PARTHENON_DATABASE_URL"].replace(
        "postgresql://", "postgresql+asyncpg://"
    )

    async def _go():
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                result = await conn.execute(text(sql), params)
                if fetch == "one":
                    return result.fetchone()
                if fetch == "scalar":
                    return result.scalar_one()
                return result.fetchall()
        finally:
            await engine.dispose()

    return asyncio.run(_go())


@REQUIRES_POSTGRES
def test_quota_type_enum_contains_builtin_identities():
    rows = _run_sql(
        "all",
        "SELECT enumlabel FROM pg_enum e "
        "JOIN pg_type t ON t.oid = e.enumtypid "
        "WHERE t.typname = 'quota_type_enum'",
    )
    assert "builtin_agent_identities" in {r[0] for r in rows}


@REQUIRES_POSTGRES
def test_identity_kind_column_native_and_defaulted():
    row = _run_sql(
        "one",
        "SELECT is_nullable, column_default, udt_name "
        "FROM information_schema.columns "
        "WHERE table_name = 'agent_identities' "
        "AND column_name = 'identity_kind'",
    )
    assert row is not None, "agent_identities.identity_kind must exist"
    is_nullable, column_default, udt_name = row
    assert is_nullable == "NO"
    assert udt_name == "agent_identity_kind_enum"
    assert "provider_backed" in (column_default or "")


@REQUIRES_POSTGRES
def test_credential_requirement_column_native_and_defaulted():
    row = _run_sql(
        "one",
        "SELECT is_nullable, column_default, udt_name "
        "FROM information_schema.columns "
        "WHERE table_name = 'mcp_sessions' "
        "AND column_name = 'credential_requirement'",
    )
    assert row is not None, "mcp_sessions.credential_requirement must exist"
    is_nullable, column_default, udt_name = row
    assert is_nullable == "NO"
    assert udt_name == "credential_requirement_enum"
    assert "platform_held" in (column_default or "")


@REQUIRES_POSTGRES
def test_no_row_left_without_kind_or_requirement():
    orphan_kinds = _run_sql(
        "scalar",
        "SELECT count(*) FROM agent_identities WHERE identity_kind IS NULL",
    )
    orphan_reqs = _run_sql(
        "scalar",
        "SELECT count(*) FROM mcp_sessions WHERE credential_requirement IS NULL",
    )
    assert orphan_kinds == 0
    assert orphan_reqs == 0
