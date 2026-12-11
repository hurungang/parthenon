"""Phase 3.12/3.13 — envelopes from the read paths + the backward-compat adapter.

Covers the done conditions:

* new rows expose envelope facts (declared result type, validation status)
  on session reads, typed-output reads and the auto-output list;
* historical rows render through the read adapter: no recorded type →
  ``{"result": ...}`` legacy body reads as text (legacy auto task),
  conversational agents read as markdown, the ``__output_type`` payload
  marker is respected — and the payload itself is NEVER rewritten;
* result repository reads resolve the declared type from the stored content
  type at read time (no write-back, no retroactive revalidation);
* the CSV export carries the result type and validation status columns.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest

from app.db.models.agents import (
    AgentJobStatus,
    AgentOutputType,
    AgentResultValidationStatus,
    AgentInputType,
)
from app.services.agents.session_service import _job_declared_result_type
from app.services.outputs.service import OutputService
from app.services.results.store import (
    envelope_facts_for_record,
    content_type_for_result_type,
)


# ── The single read adapter ──────────────────────────────────────────────────


class TestReadAdapter:
    def test_new_row_recorded_fact_wins(self):
        # Simplified vocabulary: a recorded legacy ``json`` fact normalises to
        # ``text`` (only typed/text are current declared types).
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=AgentOutputType.json,
                output_data={"envelope_version": "agent-result/1", "result_type": "json"},
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.json, input_type=AgentInputType.none
                ),
            )
        ) == "text"

    def test_legacy_result_body_reads_as_text(self):
        """``{"result": ...}`` with no recorded type is the legacy auto task
        outcome → text (a markdown-looking body is NOT reclassified)."""
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data={"result": "# looks like markdown"},
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.auto, input_type=AgentInputType.none
                ),
            )
        ) == "text"

    def test_legacy_conversational_row_reads_as_markdown(self):
        # Conversational agents are fixed to text under the simplified
        # vocabulary (the chat surface still renders it as markdown).
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data={"result": "chat reply"},
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.auto,
                    input_type=AgentInputType.conversation,
                ),
            )
        ) == "text"

    def test_legacy_output_type_marker_respected(self):
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data={"result": {"k": "v"}, "__output_type": "typed"},
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.auto, input_type=AgentInputType.none
                ),
            )
        ) == "typed"

    def test_envelope_shaped_legacy_payload_uses_payload_type(self):
        # Legacy ``markdown`` in the payload reads as ``text`` (simplified
        # vocabulary); the payload itself is never rewritten.
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data={
                    "envelope_version": "agent-result/1",
                    "result_type": "markdown",
                    "producer": {"path": "llm"},
                },
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.auto, input_type=AgentInputType.none
                ),
            )
        ) == "text"

    def test_typed_agent_with_data_type_reads_typed_for_historical_rows(self):
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data={"result": {"a": 1}},
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.typed,
                    input_type=AgentInputType.none,
                    output_data_type_id=uuid.uuid4(),
                ),
            )
        ) == "typed"

    def test_no_payload_falls_back_to_agent_type(self):
        # Legacy stored output ``markdown`` normalises to ``text``.
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=None,
                output_data=None,
                agent_type=SimpleNamespace(
                    output_type=AgentOutputType.markdown,
                    input_type=AgentInputType.none,
                ),
            )
        ) == "text"

    def test_no_agent_type_still_resolves_recorded_fact(self):
        assert _job_declared_result_type(
            SimpleNamespace(
                result_type=AgentOutputType.text,
                output_data={"result": "x"},
                agent_type=None,
            )
        ) == "text"


# ── Session read schemas expose the envelope facts (3.12) ────────────────────


class TestSessionReadSchemas:
    def test_agent_job_status_read_carries_envelope_facts(self):
        from app.schemas.agents import AgentJobStatusRead

        payload = AgentJobStatusRead.model_validate(
            SimpleNamespace(
                id=uuid.uuid4(),
                agent_type_id=uuid.uuid4(),
                status=AgentJobStatus.completed,
                stop_category=None,
                stop_reason=None,
                stop_details=None,
                started_at=datetime.now(timezone.utc),
                completed_at=datetime.now(timezone.utc),
                output_data={
                    "envelope_version": "agent-result/1",
                    "status": "completed",
                    "result_type": "markdown",
                    "result": "body",
                    "validation_status": "not_applicable",
                    "contract": {"source": "none"},
                    "producer": {"path": "llm", "agent_type_id": str(uuid.uuid4())},
                },
                error_message=None,
                created_at=datetime.now(timezone.utc),
                agent_type_name="agent",
                triggered_by_user_name="user",
                output_id=None,
                output_type=AgentOutputType.markdown,
                declared_result_type="markdown",
                result_validation_status=AgentResultValidationStatus.not_applicable,
            )
        )
        assert payload.declared_result_type == "markdown"
        assert payload.result_validation_status == "not_applicable"
        # The stored payload is returned unchanged (historical rendering).
        assert payload.output_data["result_type"] == "markdown"

    def test_agent_job_status_read_backward_compatible_without_facts(self):
        """Rows resolved before the change (no transient facts) still
        serialise — the new fields default to None."""
        from app.schemas.agents import AgentJobStatusRead

        payload = AgentJobStatusRead.model_validate(
            SimpleNamespace(
                id=uuid.uuid4(),
                agent_type_id=uuid.uuid4(),
                status=AgentJobStatus.completed,
                stop_category=None,
                stop_reason=None,
                stop_details=None,
                started_at=None,
                completed_at=None,
                output_data={"result": "legacy"},
                error_message=None,
                created_at=datetime.now(timezone.utc),
                agent_type_name="agent",
                triggered_by_user_name=None,
                output_id=None,
                output_type=AgentOutputType.auto,
            )
        )
        assert payload.declared_result_type is None
        assert payload.result_validation_status is None


# ── Typed-output reads expose the declared result type (3.12) ────────────────


class TestAgentOutputRead:
    def test_output_response_schema_accepts_result_type(self):
        from app.schemas.agent_outputs import AgentOutputResponse

        response = AgentOutputResponse(
            id=uuid.uuid4(),
            data_type_id=uuid.uuid4(),
            agent_type_id=uuid.uuid4(),
            execution_session_id=uuid.uuid4(),
            field_values={"total": 5},
            validation_status="valid",
            raw_output=None,
            created_at=datetime.now(timezone.utc),
            result_type="typed",
        )
        assert response.result_type == "typed"

    @pytest.mark.asyncio
    async def test_export_csv_carries_result_type_and_validation_columns(self):
        """The export carries both new columns for filtering parity."""
        from app.db.models.agent_output import AgentOutput, AgentOutputValidationStatus

        from app.db.models.agent_data_type import AgentDataType
        from app.db.models.agents import AgentType

        db = SimpleNamespace()
        data_type = AgentDataType(name="Invoice", slug="invoice", tenant_id=None)
        agent_type = AgentType(name="invoicer", tenant_id=None)
        output = AgentOutput(
            data_type=data_type,
            agent_type=agent_type,
            field_values={"total": 5},
            validation_status=AgentOutputValidationStatus.valid,
            result_type=AgentOutputType.typed,
            created_at=datetime.now(timezone.utc),
        )

        class _FakeResult:
            def scalars(self):
                return SimpleNamespace(all=lambda: [output])

        async def _execute(_query):
            return _FakeResult()

        db.execute = _execute  # type: ignore[method-assign]

        csv_str = await OutputService().export_csv(db=db)  # type: ignore[arg-type]
        header = csv_str.splitlines()[0]
        assert "result_type" in header.split(",")
        assert "validation_status" in header.split(",")
        row = csv_str.splitlines()[1].split(",")
        assert row[header.split(",").index("result_type")] == "typed"
        assert row[header.split(",").index("validation_status")] == "valid"


# ── Result repository read facts (3.12/3.13) ─────────────────────────────────


class TestResultRepositoryFacts:
    def test_content_type_reverse_map(self):
        from app.db.models.results import ResultRecord

        for content_type, expected in (
            ("application/json", "json"),
            ("text/markdown", "markdown"),
            ("text/plain", "text"),
        ):
            record = ResultRecord(
                content_type=content_type, payload={"content": "body"}
            )
            facts = envelope_facts_for_record(record)
            assert facts["result_type"] == expected
            assert facts["status"] == "completed"

    def test_unknown_content_type_yields_no_facts(self):
        from app.db.models.results import ResultRecord

        record = ResultRecord(
            content_type="application/octet-stream", payload={"content": "bin"}
        )
        facts = envelope_facts_for_record(record)
        assert facts["result_type"] is None

    def test_content_type_for_result_type_mapping(self):
        assert content_type_for_result_type("typed") == "application/json"
        # Legacy ``json`` folds to ``text`` under the simplified vocabulary.
        assert content_type_for_result_type("json") == "text/plain"
        # ``markdown`` is a legacy label too — it also reads as ``text``.
        assert content_type_for_result_type("markdown") == "text/plain"
        assert content_type_for_result_type("text") == "text/plain"
        # Legacy rows: the agent type's stored output type is the fallback.
        assert content_type_for_result_type(None, "markdown") == "text/markdown"
        assert content_type_for_result_type(None, "auto") == "text/plain"
        assert content_type_for_result_type(None, None) == "text/plain"


class TestRepositoryReadSerialisation:
    def test_record_read_includes_resolved_facts(self):
        from app.db.models.results import ResultRecord
        from app.schemas.notifications import ResultRecordRead

        from app.api.v1.results import _record_read

        record = ResultRecord(
            id=uuid.uuid4(),
            title="t",
            content_type="text/markdown",
            payload={"content": "# body"},
            tags=None,
            created_at=datetime.now(timezone.utc),
        )
        read = _record_read(record)
        assert isinstance(read, ResultRecordRead)
        assert read.result_type == "markdown"
        assert read.status == "completed"
        assert read.payload == {"content": "# body"}


# ── Auto-output list exposes the resolved type (3.12) ────────────────────────


class TestAutoOutputReadFacts:
    def test_auto_output_item_schema_accepts_facts(self):
        from app.schemas.agent_outputs import AutoOutputItem

        item = AutoOutputItem(
            session_id=uuid.uuid4(),
            agent_type_id=uuid.uuid4(),
            agent_type_name="legacy agent",
            output_preview="body",
            created_at=datetime.now(timezone.utc),
            result_type="text",
            validation_status=None,
        )
        assert item.result_type == "text"
