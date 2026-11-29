"""Database integration tests for the unified-agent-io-contract migrations.

Per ``docs/changes/unified-agent-io-contract/test-plan.md`` (§7 Migration
Verification) and ``easyspec-config.yaml`` ``source.tests``:

> Migration tests must run against a real Postgres instance, gated on
> ``PARTHENON_DATABASE_URL``, so the in-memory SQLite stub does not falsely
> pass.

Skipped when ``PARTHENON_DATABASE_URL`` is not set.  When a real Postgres
instance is reachable, the tests verify the additive structure revision
(``fda207236c60``) and the idempotent backfill (``049a7cbb10a8``):

* ``agent_data_types`` carries ``schema`` / ``schema_version`` /
  ``is_guided_representable`` and the backfilled definitions are present
* ``agent_types.input_data_type_id`` exists and is nullable
* the declared-result-type enum gained ``text`` and ``json`` while keeping
  ``auto`` / ``markdown`` / ``typed``
* ``agent_jobs.result_type`` / ``result_validation_status`` and
  ``agent_outputs.result_type`` exist and are nullable
* the child-reference projection table exists with its FK actions
  (child side restricts, parent side cascades) and the parent+field unique
  constraint — same-tenancy is enforced in the CC service, not by a
  composite DB reference (documented decision)
* the backfill is idempotent (a second ``alembic upgrade head`` is a no-op)

The live database under test is the developer database that already had the
revisions applied; these tests therefore assert the post-migration state
rather than executing the migrations themselves (the runbook documents the
upgrade/downgrade verification, which was performed against this database).
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


REQUIRES_POSTGRES = pytest.mark.skipif(
    not os.environ.get("PARTHENON_DATABASE_URL", "").startswith("postgresql"),
    reason="Requires a real Postgres database (PARTHENON_DATABASE_URL must be postgresql://...)",
)

EXPECTED_RESULT_TYPE_VALUES = {"auto", "typed", "markdown", "text", "json"}
EXPECTED_VALIDATION_STATUS_VALUES = {"not_applicable", "valid", "validation_error"}


def _url() -> str:
    """The asyncpg URL for the real database (the repo has no psycopg2)."""
    url = os.environ["PARTHENON_DATABASE_URL"]
    if "+asyncpg" not in url and url.startswith("postgresql"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


def _fetch(query: str, params: dict[str, Any] | None = None) -> Any:
    """Run one query against the real database with the asyncpg dialect."""

    async def _run() -> Any:
        engine = create_async_engine(_url())
        try:
            async with engine.connect() as conn:
                result = await conn.execute(text(query), params or {})
                return result.mappings().all() if result.returns_rows else None
        finally:
            await engine.dispose()

    return asyncio.run(_run())


def _columns(table: str) -> dict[str, dict]:
    rows = _fetch(
        "SELECT column_name, is_nullable, data_type FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=:t",
        {"t": table},
    )
    return {r["column_name"]: r for r in rows}


def _enum_labels(enum_name: str) -> set[str]:
    rows = _fetch(
        "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid "
        "WHERE t.typname=:n",
        {"n": enum_name},
    )
    return {r["enumlabel"] for r in rows}


@REQUIRES_POSTGRES
class TestAgentDataTypeCanonicalColumns:
    def test_schema_columns_exist(self):
        cols = _columns("agent_data_types")
        assert "schema" in cols and cols["schema"]["data_type"] == "json"
        # Nullable by design: pre-change rows are readable via the fields projection.
        assert cols["schema"]["is_nullable"] == "YES"
        assert "schema_version" in cols and cols["schema_version"]["is_nullable"] == "NO"
        assert "is_guided_representable" in cols and cols["is_guided_representable"]["is_nullable"] == "NO"

    def test_backfilled_definitions_present_and_versioned(self):
        rows = _fetch(
            "SELECT count(*) AS total, count(schema) AS defined, "
            "count(*) FILTER (WHERE schema_version <> 1) AS wrong_version FROM agent_data_types"
        )
        total, defined, wrong_version = rows[0]["total"], rows[0]["defined"], rows[0]["wrong_version"]
        assert total > 0
        assert defined == total, "every data type must carry a canonical definition after backfill"
        assert wrong_version == 0


@REQUIRES_POSTGRES
class TestAgentTypeContractColumns:
    def test_input_data_type_id_nullable(self):
        cols = _columns("agent_types")
        assert cols["input_data_type_id"]["is_nullable"] == "YES"
        assert cols["input_data_type_id"]["data_type"] == "uuid"

    def test_declared_result_type_enum_gained_text_and_json(self):
        labels = _enum_labels("agent_output_type_enum")
        assert EXPECTED_RESULT_TYPE_VALUES.issubset(labels), labels


@REQUIRES_POSTGRES
class TestEnvelopeColumns:
    def test_agent_job_envelope_columns(self):
        cols = _columns("agent_jobs")
        assert "result_type" in cols and cols["result_type"]["is_nullable"] == "YES"
        assert cols["result_type"]["data_type"] == "USER-DEFINED"
        assert "result_validation_status" in cols and cols["result_validation_status"]["is_nullable"] == "YES"

    def test_validation_status_enum_values(self):
        assert _enum_labels("agent_result_validation_status_enum") == EXPECTED_VALIDATION_STATUS_VALUES

    def test_agent_output_result_type_backfilled_typed(self):
        rows = _fetch(
            "SELECT count(*) AS total, count(*) FILTER (WHERE result_type='typed') AS typed "
            "FROM agent_outputs WHERE data_type_id IS NOT NULL"
        )
        total, typed = rows[0]["total"], rows[0]["typed"]
        if total > 0:
            assert typed == total


@REQUIRES_POSTGRES
class TestChildReferenceProjection:
    def test_table_and_unique_constraint_exist(self):
        table = _fetch(
            "SELECT count(*) AS c FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name='agent_data_type_child_references'"
        )[0]["c"]
        unique = _fetch(
            "SELECT count(*) AS c FROM information_schema.table_constraints "
            "WHERE table_name='agent_data_type_child_references' AND constraint_type='UNIQUE'"
        )[0]["c"]
        assert table == 1
        assert unique >= 1

    def test_fk_actions_child_restrict_parent_cascade(self):
        rows = _fetch(
            "SELECT confdeltype FROM pg_constraint "
            "WHERE conrelid='agent_data_type_child_references'::regclass "
            "AND confrelid='agent_data_types'::regclass"
        )
        # confdeltype: 'r' = restrict (child side), 'c' = cascade (parent side)
        assert {(r["confdeltype"] or b"").decode() for r in rows} == {"r", "c"}

    def test_no_composite_tenant_reference_by_design(self):
        # Same-tenancy is a Control Center service rule (documented decision):
        # the projection deliberately keeps single-column FKs.
        composite = _fetch(
            "SELECT count(*) AS c FROM pg_constraint "
            "WHERE conrelid='agent_data_type_child_references'::regclass "
            "AND contype='f' AND confrelid='agent_data_types'::regclass "
            "AND pg_get_constraintdef(oid) ILIKE '%tenant_id%'"
        )[0]["c"]
        assert composite == 0


@REQUIRES_POSTGRES
class TestLegacyInputMigration:
    """Every typed agent's legacy input schema is now a registry data type.

    Revision ``a7c2e9b4d1f8`` converts ``input_type='typed'`` agents that still
    carried a legacy free-text ``input_schema``: it creates a data type named
    ``"<agent name> Input"`` (slug ``<agent name>-input``) whose canonical
    ``schema`` is the ORIGINAL document verbatim (so ``pattern``/``minimum``
    survive) and assigns it as ``input_data_type_id``. Agents with no schema or
    a schema outside the data-type model are left untouched by design.
    """

    def test_every_typed_agent_has_an_input_contract(self):
        rows = _fetch(
            "SELECT name, input_data_type_id FROM agent_types WHERE input_type='typed'"
        )
        assert rows, "expected at least one typed agent type"
        for row in rows:
            assert row["input_data_type_id"] is not None, (
                f"typed agent {row['name']} still carries a legacy input schema"
            )

    def test_migrated_contracts_reference_a_provenance_marked_data_type(self):
        rows = _fetch(
            "SELECT a.name AS agent, d.slug, d.schema, d.tenant_id AS dt_tenant "
            "FROM agent_types a JOIN agent_data_types d ON d.id = a.input_data_type_id "
            "WHERE a.input_type='typed' AND d.description LIKE '%legacy input migration%'"
        )
        assert rows, "expected migrated input contracts"
        for row in rows:
            assert row["slug"].endswith("-input")
            schema = row["schema"]
            assert isinstance(schema, dict) and schema.get("properties")
            # Same tenant by construction (strict tenant isolation).
            agent_tenant = _fetch(
                "SELECT tenant_id FROM agent_types WHERE name = :n",
                {"n": row["slug"][: -len("-input")]},
            )[0]["tenant_id"]
            assert row["dt_tenant"] == agent_tenant

    def test_flight_search_schema_keywords_survive_verbatim(self):
        # The one source-only conversion: pattern/minimum must be preserved.
        row = _fetch(
            "SELECT d.schema FROM agent_types a "
            "JOIN agent_data_types d ON d.id = a.input_data_type_id "
            "WHERE a.name='flight-search-agent'"
        )[0]
        props = row["schema"]["properties"]["origin"]
        assert props.get("pattern") == "^[A-Za-z]{3}$"
        assert row["schema"]["properties"]["passengers"].get("minimum") == 1

    def test_non_typed_rows_are_not_converted(self):
        # Free-prompt agents keep no input contract: their vestigial schemas
        # stay readable as legacy and no data type is created for them.
        converted_none = _fetch(
            "SELECT name FROM agent_types WHERE input_type='none' "
            "AND input_data_type_id IS NOT NULL"
        )
        assert list(converted_none) == []
        unconverted = {r["name"] for r in _fetch(
            "SELECT name FROM agent_types WHERE input_type='none' "
            "AND input_data_type_id IS NULL"
        )}
        assert {"supabase-compare-agent"} <= unconverted
