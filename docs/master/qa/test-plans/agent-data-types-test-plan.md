# Agent Data Types & Typed Outputs Test Plan

## Scope

Covers the Agent Data Type registry (CRUD), Agent Outputs query/admin page, typed output persistence and validation, schema validation service, the `query_result` system tool, and the frontend rendering pipeline for typed agent outputs. Also covers database migration verification and backward compatibility for existing untyped agent workflows.

---

## Coverage Areas

### 1. Agent Data Type Registry (CRUD)

**What is tested:**
- Create data type with name, description, and mixed field types (string, number, boolean, date, enum)
- Duplicate name rejection with clear error message
- Empty fields list rejection (must have at least one field)
- Invalid field type string rejection
- Duplicate field names within a single type
- Get by ID returns full schema with all fields
- Get non-existent ID returns 404
- Update name, description, and fields
- Paginated list with search filtering
- Usage counts via `?usage=true` parameter
- Slug auto-generation and uniqueness

**Acceptance criteria:**
- `POST /api/v1/data-types` returns 201; created type appears in list
- Duplicate name returns 422 with descriptive error
- Empty fields list returns 422 with `at_least_one_field` validation error
- After deletion, same name is reusable

**Test files:**
- [backend/tests/test_data_types_api.py](../../../../backend/tests/test_data_types_api.py) — Backend API tests: CRUD operations, validation, pagination, search, usage counts
- [frontend/src/__tests__/DataTypesPage.test.tsx](../../../../frontend/src/__tests__/DataTypesPage.test.tsx) — Frontend: data type list rendering, create/edit dialog, field editor, delete guard UI, pagination, error states

---

### 2. Schema Validation Service

**What is tested:**
- String field: valid string accepted, non-string rejected
- Number field: valid number accepted, non-numeric rejected
- Boolean field: `true`/`false` accepted, non-boolean rejected
- Date field: ISO 8601 date accepted, free text rejected
- Enum field: value in `enum_values` accepted, value outside rejected
- Required field: missing triggers field-level error
- Optional field: missing is allowed
- Default values: applied when field absent from payload
- Mixed fields: all validated simultaneously, multiple errors collected
- Empty payload: all required fields flagged
- Extra fields in payload: ignored
- Null values for non-nullable fields: rejected

**Acceptance criteria:**
- Valid payload returns `{valid: true, errors: []}`
- Invalid payload returns `{valid: false, errors: [field-level errors]}`
- All 5 field type validators produce correct results

**Test files:**
- [backend/tests/test_output_validation.py](../../../../backend/tests/test_output_validation.py) — Backend: schema validation for all 5 field types, required/optional, enum membership, edge cases

---

### 3. Typed Output Persistence (Agent Outputs)

**What is tested:**
- `POST /internal/validate-output`: valid payload returns valid=true
- `POST /internal/validate-output`: invalid payload returns field-level errors
- `POST /internal/validate-output`: unknown data_type_id returns 404
- Creating `AgentOutput` row with correct FK values (data_type_id, agent_type_id, agent_job_id)
- Validated output stored with `validation_status=valid`
- Failed validation still persisted with `validation_status=validation_error`, field_values=null, raw_output fallback
- `save_result` enhanced path: typed agent type calls validation + `OutputService.save_typed`
- `save_result` backward compat: untyped agent type uses existing `ResultRecord` path
- `AgentJob.output_id` correctly linked after typed save
- Public query endpoint with filtering by data type, date range, agent type
- CSV export with streaming response and correct column headers

**Acceptance criteria:**
- Agent execution with valid typed output persists correctly with validation_status=valid
- Agent execution with invalid typed output still completes; result persisted with validation_status=validation_error
- Existing untyped agent types continue to use legacy save_result path unchanged
- CSV export button triggers download with correct filename and headers

**Test files:**
- [backend/tests/test_agent_outputs_api.py](../../../../backend/tests/test_agent_outputs_api.py) — Backend: agent output query, export, persistence, FK constraints
- [backend/tests/test_output_validation.py](../../../../backend/tests/test_output_validation.py) — Backend: typed output schema validation, valid/invalid/optional-field scenarios
- [frontend/src/__tests__/AgentOutputsPage.test.tsx](../../../../frontend/src/__tests__/AgentOutputsPage.test.tsx) — Frontend: filter bar, dynamic table columns, row detail, CSV export trigger, loading/empty/error states

---

### 4. `query_result` System Tool

**What is tested:**
- Tool registered as system tool (`is_system_tool("query_result")` returns true)
- Tool schema registered in `SystemToolRegistry` with correct input params
- Communication Hub routes `system____query_result` to Control Center internal endpoint
- Resolves data_type_name by slug first, then by name
- Returns matching outputs for valid data_type_name
- Date range filters (`date_from`/`date_to`) applied correctly
- JSONB containment field_filters work correctly
- Unknown data_type_name returns descriptive error (not 500)
- No results found returns empty list (not error)
- Follows explicit-trigger pattern

**Acceptance criteria:**
- Agents can call `query_result` with data type name and optional filters
- Response includes matching `AgentOutputResponse` records with correct field values
- Unknown data type name returns descriptive error message

**Test files:**
- [backend/tests/test_query_result_tool.py](../../../../backend/tests/test_query_result_tool.py) — Backend: query_result tool, slug/name resolution, date range, field filters, error handling

---

### 5. Execution Log Typed Rendering (Frontend)

**What is tested:**
- `TypedOutputRenderer` renders all 5 field types correctly: string as text, number as formatted number, boolean as toggle/switch, date as locale-formatted date, enum as chip
- Field labels shown next to values
- Fields ordered according to schema field order
- Null/undefined values show placeholder
- `OutputTypeResultTab` detects typed output (data_type_id present), fetches schema, renders via `TypedOutputRenderer`
- Result tab badge shows data type name (e.g., "Result [IncidentReport]")
- Validation error state: error alert displayed prominently, raw output shown below as fallback
- Backward compat: untyped outputs render as before (JSON tree view)

**Acceptance criteria:**
- Typed output renders as structured field-by-field view with type-aware formatting
- Tab label includes data type name badge
- Validation error prominently displayed with raw output fallback

**Test files:**
- [frontend/src/__tests__/OutputTypeResultTab.test.tsx](../../../../frontend/src/__tests__/OutputTypeResultTab.test.tsx) — Frontend: typed output detection, schema fetch, rendering via TypedOutputRenderer, validation error state, data type badge
- [frontend/src/__tests__/TypedOutputRenderer.test.tsx](../../../../frontend/src/__tests__/TypedOutputRenderer.test.tsx) — Frontend: all 5 field type renderers, null handling, field ordering

---

### 6. Migration & Backward Compatibility

**What is tested:**
- All database migrations applied correctly (tables, columns, FKs, indexes, enum types)
- Existing untyped agent types continue to work with unmodified `save_result` path
- Conversational agent types do not show output data type field in form
- Conversational agent execution does NOT trigger schema validation
- Pre-existing untyped agent execution logs render as before (JSON tree view)
- All existing backend and frontend tests pass with zero regressions

**Acceptance criteria:**
- All 1260+ existing tests pass (baseline migration guardrail)
- Alembic `upgrade head` and `downgrade -1` work correctly

---

## E2E Test Coverage

| Test File | Coverage |
|-----------|----------|
| [e2e/tests/data-types-crud.spec.ts](../../../../e2e/tests/data-types-crud.spec.ts) | Full data type CRUD lifecycle: page renders, list with field counts/slugs, create dialog, delete guard, empty state (9 tests, mocked API) |
| [e2e/tests/agent-outputs-query.spec.ts](../../../../e2e/tests/agent-outputs-query.spec.ts) | Agent Outputs page: filter bar, data type/agent type display, validation status badges, CSV export button, empty state, row detail drawer (9 tests, mocked API) |
| [e2e/tests/typed-execution-flow.spec.ts](../../../../e2e/tests/typed-execution-flow.spec.ts) | End-to-end typed execution: agent management shows data type badge, detail dialog shows data type name, execution logs show typed sessions, agent outputs page shows typed output (5 tests, mocked API) |

---

## Critical Edge Cases & Risks

| Risk | Mitigation |
|------|------------|
| Delete guard: data type referenced by agent types | 409 with `referencing_agent_types` list; `ON DELETE SET NULL` FK ensures agent types survive without schema reference |
| Schema change race during execution | Schema resolved at validation time (read-committed); output stores `data_type_id` FK |
| Concurrent executions writing same agent type | Each execution has unique `execution_session_id`; `AgentOutput` rows are independent |
| Large payloads / many fields | JSONB storage (no per-field columns); frontend truncates long fields; CSV uses streaming |
| Data type name change after outputs exist | `query_result` resolves by slug (immutable), not name; outputs linked by `data_type_id` FK |
| Conversational agent types with output_data_type_id | Backend enforces: `input_type=conversation` and `output_data_type_id` non-null → reject with 422 |

---

## Unified Agent I/O Contract Update (unified-agent-io-contract, 2026-11)

The data type is now the **single input and output contract unit**: it owns a canonical definition with `fields` as a regenerated projection, supports one-level child references (single or list), exposes a schema source view, and every result is delivered inside one **Agent Result Envelope** whose declared result type drives content type and scriptability.

### Coverage Areas

**1. Canonical definition ↔ projection**
- Guided → canonical → guided round-trip is lossless (field order, enum allowed values, required flags, descriptions, list markers, child references).
- `fields` is regenerated from the definition on save; the definition is never regenerated from the projection.
- Drift detection reports field-level differences; repair regenerates the projection; pre-change rows without a definition are reported distinctly from drift.
- `schema_version` and guided-representability are set on save; a data type edited mid-run does not change an in-flight run (immutable snapshot).

**2. Child references (single and list)**
- A field may reference another data type as a single value or a list ("passengers: list of passenger"); the resolved schema expands one level of child properties with a list marker.
- Two fields may reference the same child; child references are keyed by id, so parent deletion removes only its own child-reference rows and renaming a child leaves parents resolving unchanged.
- One-level rule: a data type that already has children cannot become a child, and a child cannot gain children — save rejected naming the field and the reason, with no partial row written.
- Self-reference/cycles rejected with a specific message.
- Same-tenant rule: a cross-tenant child reference is rejected as a reference error naming the identifier and is not revealed in any list/preview (application-enforced; the DB projection does not enforce tenancy).
- Editing a child reports its dependent parents, warns before applying, and consumers see the new shape on next load.

**3. Delete protection and CRUD basics**
- Deleting a data type referenced as a child, an input contract, an output contract, or by a decision tool returns a structured conflict naming each dependent class (parent data type + field name, agent types split input/output, decision tools); the dialog lists them, delete is disabled and nothing is deleted.
- Unreferenced delete still succeeds and the name is reusable; duplicate names are rejected; at least one field is required; immediate refresh and pre-filled edit are unchanged.

**4. Guided ↔ source views**
- Both tabs edit one definition and share one save path; switching tabs never mutates the draft or stored definition.
- Pasted source is validated (field path + guided-representability verdict) and the validate-only path writes nothing.
- A definition outside the guided subset is either preserved with a visible "guided view cannot fully display this" notice and read-only guided state, or rejected on save pointing at the specific field — never silently truncated.

**5. List fields and typed controls**
- The list flag round-trips for primitives and children; enum editor, required flag and ordering behave identically on list fields.
- An enum field with no allowed values, a duplicate field name, or an empty field list is rejected identically from both views.

**6. Envelope, validation and consumers**
- A typed result is validated against the resolved definition; a validation failure still completes, records `validation_error` with field-level errors and the raw payload, and presents the raw fallback — never a valid record.
- Validation is reused for input (pre-dispatch) and output (post-run); list and child payloads validate correctly.
- The declared result type is first-class on the session read API; execution log, result repository, agent-outputs page, session result API and third-party poll report the same status/type/payload/validation status.
- Repository/outputs filters on result type and validation status work without payload parsing; CSV export carries both columns.
- Historical rows with null result type/validation status resolve through the legacy adapter on read, show the declared type, and are never revalidated.

**7. Migration verification (`has_db_changes: true`)**
- Revisions apply in order on pre-change head `7b1e4c2d9f03`: structure `fda207236c60` → backfill `049a7cbb10a8` → legacy input-schema conversion `a7c2e9b4d1f8`.
- `information_schema` asserts: `agent_data_types.schema`/`schema_version`/`is_guided_representable`, `agent_types.input_data_type_id`, `agent_jobs.result_type`/`result_validation_status`, `agent_outputs.result_type`, and the child-reference table (columns, FKs with child-restrict/parent-cascade, tenant-scoped unique `(parent, field_name)`, tenant indexes).
- New enum labels (`text`, `json` on top of `auto`/`markdown`/`typed`; validation status `not_applicable`/`valid`/`validation_error`) exist before any writer persists them; nothing is dropped or rewritten.
- Negative constraint tests (duplicate parent+field, deleting a referenced child, cross-tenant child at the service layer) and re-run/backfill idempotency, downgrade→upgrade round-trip, and preserved legacy columns/values.

**8. Tenant isolation and segregation**
- Foreign identifiers are reference errors, not lookup misses or silent nulls.
- Contract snapshots are built only from rows resolved in the calling tenant; internal snapshot/envelope endpoints fail closed (401) without the signed tenant headers.
- Agent Runtime and Communication Hub gain no database access; the contract module has no datastore dependency.

### Critical Scenarios
- **WHEN** a parent defines a list field referencing a registered child **THEN** save, reload, resolved schema and guided projection all express the list, without authoring raw JSON Schema.
- **WHEN** a data type that already has children is selected as a child **THEN** save is rejected naming the field, with no partial registry row.
- **WHEN** deletion is attempted for a referenced data type **THEN** the 409 names every dependent class and nothing is deleted.
- **WHEN** a pasted source exceeds the guided subset **THEN** it is preserved-with-notice or rejected with a field path — never truncated.
- **WHEN** the same typed result is read from all five consumer surfaces **THEN** status, type, payload and verdict are identical.
- **WHEN** the structure revision is applied but before readers prefer the canonical definition **THEN** existing list endpoints still respond successfully (inertness).

### Edge Cases & Risks
| Risk | Expected behaviour |
|---|---|
| Definition/projection drift | Definition wins; repair regenerates the projection |
| Data type edited mid-run | Immutable per-run snapshot; change applies to the next run |
| Unfaithful legacy free-text schema | Stays readable and non-enforcing, flagged legacy, operator note — never blocked |
| Concurrent child delete/create | Composite reference prevents orphans; losing write fails cleanly |
| Partial save | Definition, projection and child rows commit together or not at all |
| Empty payload / empty list / null field | Typed empty object validates; optional empty list valid; empty required list is a field error |
| Legacy `auto` with an attached data type | Reads `text`; data type is legacy, not enforced, never rewritten |
| Filters over mixed legacy/new rows | Legacy-resolved rows included; null stored values handled |

### Acceptance Criteria
- One registry entry serves as input contract, output contract, or both; no input contract preserves free-prompt behaviour.
- Child references are one level and same-tenant only, blocked on delete with named dependents, and survive parent deletion/rename.
- Two views over one definition never silently discard content; both enforce duplicate-name/required-field rules identically.
- Typed results validate; failure completes, is recorded, and shows the raw fallback.
- One result has one content type on every surface; historical results render unchanged and are not revalidated.
- Migration is additive, idempotent and reversible with zero row loss.

### Test Files (verified present)
- `backend/tests/db/test_unified_agent_io_contract_migration.py` — structure/backfill/legacy-conversion schema assertions, FK actions, uniqueness, enum labels, negative constraints, idempotency, downgrade/upgrade, legacy-input conversion provenance
- `backend/tests/test_data_types_canonical.py` — canonical round-trip, child rules, list fields, delete protection, drift repair
- `backend/tests/test_agent_io_contract.py` — contract resolution matrix, legacy adapter, invariants, scriptability, envelope models
- `backend/tests/test_contract_matrix_regression.py` — full resolution matrix and legacy states through the API
- `backend/tests/test_data_types_api.py` — canonical definition in list/detail, child create/update, one-level/self/cross-tenant rejection, delete protection with named dependents, validate-source writes nothing
- `backend/tests/test_output_validation.py` — validation reused for input and output, list/child payloads, status vocabulary
- `backend/tests/test_agent_outputs_api.py` — result-type/validation columns, filters, export, legacy rows
- `backend/tests/api/v1/internal/test_result_envelope_read_paths.py` — read paths and backward-compatible read adapter
- `backend/tests/api/v1/internal/test_agent_context_contract_snapshot.py` — resolved snapshot, deprecated aliases, no secrets
- `backend/tests/test_cross_surface_consistency.py` — one result shape across log/repository/outputs/session API/export
- `backend/tests/test_phase6_third_party_decision_parity.py` — input contract exposure, submit validation, envelope poll, decision-tool schema parity
- `backend/tests/test_service_segregation_structure.py` — structural segregation and the pure contract module
- `frontend/src/__tests__/DataTypeFormDialog.test.tsx` — guided/source tabs over one draft, list toggles, child picker exclusions, consumer warning, blocked delete
- `frontend/src/__tests__/DataTypesPage.test.tsx` — consumers (parent + field + list marker), input/output usage split, legacy marker
- `frontend/src/__tests__/useDataTypes.test.tsx` — query invalidation after save/delete
- `frontend/src/__tests__/StructuredInputForm.test.tsx` — structured launch derived from the input contract
- `frontend/src/__tests__/OutputTypeResultTab.test.tsx` — envelope-driven result rendering, badge, validation fallback
- `frontend/src/__tests__/TypedOutputRenderer.test.tsx` — list and one-level child rendering, empty/null/missing
- `frontend/src/__tests__/AgentOutputsPage.test.tsx` — result-type and validation columns, filters, export
- `frontend/src/__tests__/DecisionToolForm.test.tsx` — child/list schema display, read-only registry selection
- `e2e/tests/data-types-crud.spec.ts` — registry CRUD regression plus child/list/delete-guard coverage
- `e2e/tests/unified-io-contract.spec.ts` — canonical editor, source-tab validation, consumer warning, dependent-naming delete, envelope rendering
- `e2e/tests/unified-io-contract.real-backend.spec.ts` — unmocked canonical definition round-trip against PostgreSQL
- `e2e/tests/agent-outputs-query.spec.ts`, `e2e/tests/typed-execution-flow.spec.ts`, `e2e/tests/results.spec.ts` — consumer-surface regression

> Consolidated-suite note: canonicalizer, child-reference and contract-property coverage is implemented inside `test_data_types_canonical.py` and `test_agent_io_contract.py`; result-persistence and cross-surface coverage inside `test_cross_surface_consistency.py`, `test_session_envelope_persistence.py` and `test_result_envelope_read_paths.py`. The change plan's per-topic filenames (`test_schema_canonicalizer.py`, `test_child_references.py`, `test_io_contract.py`, `test_results_envelope_api.py`, `test_result_surface_consistency.py`) were not created as separate modules.

---

## decision-tool-contract Update (2026-12)

Decision tools are consumers of a data type through their **input** only; the historic output-data-type
reference is retired (kept for compatibility/audit, `ON DELETE SET NULL`) and no longer protects the data type
from deletion.

**Behaviour deltas:**
- Delete protection and the usage listing count a decision tool as a consumer of its **input** data type. The
  legacy output reference does not block deletion.
- Editing an input data type that a decision tool consumes makes that tool report input drift; it does not
  silently rewrite the tool's persisted contract.
- The data-type list's consumer view no longer marks an output-consumer relationship for decision tools.

**Test files (verified present):**
- `backend/tests/integration/test_decision_tool_data_types.py` — input-only consumption, delete protection and
  description derivation.
- `frontend/src/__tests__/DataTypesPage.test.tsx` — decision-tool dependents render in the consumer list and the
  blocked-delete dialog (surface shape unchanged by this change).
- `frontend/src/__tests__/DecisionToolForm.test.tsx` — input selection, no output selector, drift warning.
