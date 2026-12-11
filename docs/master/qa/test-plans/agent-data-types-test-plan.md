# Agent Data Types & Typed Outputs Test Plan

## Scope

Covers the Agent Data Type registry (CRUD), Agent Outputs query/admin page, typed output persistence and validation, schema validation service, the `query_result` system tool, and the frontend rendering pipeline for typed agent outputs. Also covers database migration verification and backward compatibility for existing untyped agent workflows.

> Field-type catalogue, canonical schema shape, routes and status codes are defined in
> `docs/master/technology/modules/data-types/tech-spec.md`. This plan asserts observable outcomes and
> leaves the schema contract to that document.

---

## Coverage Areas

### 1. Agent Data Type Registry (CRUD)

**What is tested:**
- Full create/read/update/delete lifecycle for a data type defined through the guided field editor
- Duplicate names and duplicate field names are rejected with a field-level error naming the conflict
- A type with no fields and a field with an unsupported type are rejected
- Detail view returns the full definition; an unknown identifier is reported as not found
- Search, pagination, slug generation/uniqueness and usage counts behave as expected

**Acceptance criteria:**
- A created type is immediately browsable and selectable as an agent contract
- Invalid definitions are refused with actionable field errors, never partially saved
- After deletion the same name is reusable

**Test files:**
- [backend/tests/test_data_types_api.py](../../../../backend/tests/test_data_types_api.py) — Backend API tests: CRUD operations, validation, pagination, search, usage counts
- [frontend/src/__tests__/DataTypesPage.test.tsx](../../../../frontend/src/__tests__/DataTypesPage.test.tsx) — Frontend: data type list rendering, create/edit dialog, field editor, delete guard UI, pagination, error states

---

### 2. Schema Validation Service

**What is tested:**
- Every supported field type accepts its own valid shape and rejects a mismatched value with a field-level error
- Required, optional and defaulted fields behave as declared
- A payload with several problems reports all of them at once
- Extra fields are ignored; a null in a non-nullable field is rejected
- Dates and enums validate against their declared constraints

**Acceptance criteria:**
- A valid payload is reported valid with no errors
- An invalid payload is reported invalid with one error per offending field

**Test files:**
- [backend/tests/test_output_validation.py](../../../../backend/tests/test_output_validation.py) — Backend: schema validation across the supported field types, required/optional, enum membership, edge cases

---

### 3. Typed Output Persistence (Agent Outputs)

**What is tested:**
- A valid typed payload is persisted as an output linked to its data type, agent type and execution session
- A payload that fails validation still completes the run: the output is persisted with a validation-error verdict, the raw payload kept as fallback, and no field values presented as valid
- Persistence is driven by the completion envelope; the agent invokes no save tool (intermediate values go through `save_data`)
- Unknown data type on validation is reported as not found
- The output history is filterable by data type, agent type and date range and is exportable as CSV

**Acceptance criteria:**
- A run with a typed result produces exactly one output row with a matching verdict
- A run with an invalid typed result completes, is marked as invalid, and stays readable
- Untyped and historical results stay readable through the same surfaces without being rewritten
- CSV export produces a downloadable file with the expected columns

**Test files:**
- [backend/tests/test_agent_outputs_api.py](../../../../backend/tests/test_agent_outputs_api.py) — Backend: agent output query, export, persistence, FK constraints
- [backend/tests/test_output_validation.py](../../../../backend/tests/test_output_validation.py) — Backend: typed output schema validation, valid/invalid/optional-field scenarios
- [frontend/src/__tests__/AgentOutputsPage.test.tsx](../../../../frontend/src/__tests__/AgentOutputsPage.test.tsx) — Frontend: filter bar, dynamic table columns, row detail, CSV export trigger, loading/empty/error states

---

### 4. `query_result` System Tool

**What is tested:**
- The tool is exposed to agents as a system tool and routed through Communication Hub to Control Center
- A data type is resolved by slug first, then by name
- Date-range and field filters narrow the returned outputs
- An unknown data type name returns a descriptive error; no matches returns an empty list

**Acceptance criteria:**
- An agent can query past outputs by data type name with optional filters
- Returned records carry the correct field values
- An unknown data type produces an actionable message rather than a server error

**Test files:**
- [backend/tests/test_query_result_tool.py](../../../../backend/tests/test_query_result_tool.py) — Backend: query_result tool, slug/name resolution, date range, field filters, error handling

---

### 5. Execution Log Typed Rendering (Frontend)

**What is tested:**
- `TypedOutputRenderer` renders every supported field type with type-aware formatting (for example, booleans as a toggle and enums as a chip)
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
- [frontend/src/__tests__/TypedOutputRenderer.test.tsx](../../../../frontend/src/__tests__/TypedOutputRenderer.test.tsx) — Frontend: every field-type renderer, null handling, field ordering

---

### 6. Migration & Backward Compatibility

**What is tested:**
- All database migrations applied correctly (tables, columns, FKs, indexes, enum types)
- Existing untyped agent types continue to work unchanged: their result arrives through the text envelope and no `save_result` tool exists in the bound tool context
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
