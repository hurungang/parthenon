# Module: results — Tech Spec

## Overview

The results module provides persistent storage and a read-only repository for structured agent outputs. The `ResultRecord` model and `ResultStore` service retain existing data and operator-facing query endpoints, but `save_result` has been **removed from the active agent tool path** — agents use `save_data` (intermediate named saves to `AgentData`) and the runtime completion flow persists the final Agent Result Envelope.

The repository is **envelope-backed**: each result read exposes `status`, declared result type and validation status resolved from the stored record at read time. One content type per result is derived from the declared type (`typed`/`json` → JSON, `text` → text/plain, rendered as markdown), and the same facts drive the execution log, repository, outputs pages and CSV export. Historical rows are normalised through the read adapter; nothing is rewritten or retroactively revalidated.

---

## Key Components

### Backend

| Component | Description |
|-----------|-------------|
| `ResultStore` | Service class that persists structured result records to the database; decoupled from the active agent tool path (`save_result` replaced by `save_data` for intermediate saves and the envelope completion flow for final output); derives one content type per result from the declared result type |
| `ResultRouter` | FastAPI router exposing filtered listing of result records and detailed retrieval of a single result by ID; responses carry envelope facts |
| `ResultRecord` | SQLAlchemy model for a structured agent or SOP output; stores the source agent instance, session handle, result payload, content type, schema identifier, and creation timestamp |
| `content_type_for_result_type` / `envelope_facts_for_record` | Functions implementing the one-content-type-per-result rule and read-time envelope facts |

### Frontend

| Component | Description |
|-----------|-------------|
| `ResultRepositoryPage` | Result record list with filter controls for agent type, date range, and schema; expands to a structured detail view for each record |

---

## API Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/results` | List result records (filterable by agent, session, date) |
| `GET` | `/api/v1/results/{result_id}` | Get full result record detail |

---

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `ResultStore` | class | Legacy service for `ResultRecord` persistence; decoupled from active agent tool path; writes one content type per result from the declared result type | `backend/app/services/results/store.py` |
| `content_type_for_result_type` / `envelope_facts_for_record` | functions | Content-type derivation and read-time status/declared-type/validation facts | `backend/app/services/results/store.py` |
| `ResultRouter` | router | Query endpoints for filtered result listing and detailed record retrieval; guarded by `require_permission(RT_AGENT_TRAILS, "read")` | `backend/app/api/v1/results.py` |
| `ResultRecordRead.status` / `.result_type` / `.validation_status` | fields | Repository read facts resolved from the record at read time; no schema change, no write-back | `backend/app/schemas/notifications.py` |
| `ResultRecord` | model | SQLAlchemy model for a structured agent/SOP output with payload, content type, schema, and source metadata | `backend/app/db/models/results.py` |
| `ResultRepositoryPage` | component | Result record list with result-type and validation filters and a structured detail view | `frontend/src/pages/results/ResultRepositoryPage.tsx` |
