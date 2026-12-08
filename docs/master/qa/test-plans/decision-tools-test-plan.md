# Decision Tools Test Plan

## system-one-decision-skills Update

Change `system-one-decision-skills` introduced decision tools (renamed from decision skills): TypeSafe provider config with encrypted keys, per-tenant decision tool CRUD with auto-generated descriptions, execution engine with confidence gating (act/confirm/escalate), MCP exposure with `decision:` prefix, and a skills revert (no decision skill type).

### Coverage Areas

- Provider config CRUD + encrypted key storage (ciphertext at rest, write-only key, `system::system_one` permission enforcement, preset non-editable base URL, test-connection endpoint with no key material in responses)
- Decision tool CRUD + per-tenant name uniqueness (same name in two tenants / duplicate within one tenant rejected)
- Auto-generated tool description (derived from AgentDataType definitions, regenerated on update)
- Per-type question authoring validation (Choice/Score/Noul), authoring gate (no enabled model → blocked)
- Execution engine keyed to tools: state preset, single dispatch, typed answers, persisted `DecisionExecutionResult`, tenant isolation of tools and results, confidence gate boundaries
- MCP bridge: `decision:`-prefixed tools in `tools/list` and `tools/call` routing; reserved slug "decision" rejected with 409
- AI generate endpoint + state placeholder auto-detection (backtick paths)
- Skills revert regression: no `skill_type` column, original editor/executor restored

### Test Files (verified present)

Backend (`backend/tests/`):

- `backend/tests/integration/test_system_one_decision_tools.py` — migration verification, provider encryption-at-rest, tool CRUD + tenant uniqueness, execution + result persistence, tenant isolation, permissions, MCP bridge
- `backend/tests/integration/test_system_one_provider_config.py` — provider config routes, status, test-connection, preset base URL
- `backend/tests/integration/test_skills_regression.py` — skills revert regression
- `backend/tests/integration/test_decision_tool_data_types.py` — AgentDataType references, deletion blocking, description derivation
- `backend/tests/integration/test_decision_tool_ai_generate.py` — AI generate endpoint + `extract_state_placeholders` units
- `backend/tests/integration/test_reserved_slugs.py` — reserved "decision"/"system" slugs, virtual decision server, `decision____<name>` MCP listing
- `backend/tests/unit/test_decision_engine.py` — confidence gate boundaries, state preset mapping, normalization, description generation

Frontend (`frontend/src/__tests__/`):

- `frontend/src/__tests__/SystemOneProviderConfigPage.test.tsx` — write-only key, read-only preset base URL, Test connection button
- `frontend/src/__tests__/DecisionToolsPage.test.tsx` — tool list, configured-model gate, CRUD flows
- `frontend/src/__tests__/DecisionToolForm.test.tsx` — per-type question builder, field order, View dialogs, mapping auto-populate, placeholder auto-detect, AI generate flow
- `frontend/src/__tests__/DecisionToolQuestionEditor.test.tsx` — per-type editing validation
- `frontend/src/__tests__/DecisionResultView.test.tsx` — answers/probabilities/confidence/gate rendering
- `frontend/src/__tests__/decisionStatePaths.test.ts` — placeholder detection + `decision____` naming
- `frontend/src/__tests__/SkillEditor.test.tsx` — regression: original editor restored; decision tools in skill-authoring tool registry

E2E (`e2e/tests/`):

- `e2e/tests/system-one-decision-tools.spec.ts` — mocked authoring/execution/provider journeys incl. round-2 form journey and Test connection
- `e2e/tests/system-one-real-backend.spec.ts` — real-backend: two tenants, identical tool names, real execution + DB persistence, tenant isolation, MCP listing, reserved slug 409, unauthenticated denial

Manual (per change test plan): live TypeSafe API round-trip, MCP `tools/list` per tenant, i18n coverage.

## unified-agent-io-contract Update (2026-11)

Decision tools consume data types as **read-only registry contracts**; the expanded definition model (canonical schema, one-level child references, list fields, source view) is inherited in the resolved tool schema.

- Field mappings and generated descriptions resolve list markers and one-level child expansion from the registry rather than a stored copy.
- Selection remains a read-only registry choice — no ad-hoc schema editing from the tool form; a cross-tenant data type is not offered.
- Data-type deletion protection names decision tools as a dependent class, blocking the delete with a structured conflict.
- A data-type edit is reflected in the decision-tool schema on next load. *(Superseded by `decision-tool-contract`: the tool now records an input signature and surfaces an input-drift warning that requires a re-save — see the next section. The consumed data type is input-only.)*

**Test files (verified present):**
- `backend/tests/integration/test_decision_tool_data_types.py` — AgentDataType references, deletion blocking, description derivation
- `backend/tests/test_phase6_third_party_decision_parity.py` — decision-tool schema parity against the registry contract
- `frontend/src/__tests__/DecisionToolForm.test.tsx` — child/list schema display, read-only registry selection, cross-tenant option absent
- `e2e/tests/system-one-decision-tools.spec.ts` — authoring journey regression

## strict-tenant-isolation Update (2026-10)

Decision-tool data types resolve by strict `(tenant, name)` matching — no `tenant_id IS NULL OR tenant_id = own` fallback remains; cross-tenant name collisions never route a decision-tool query to another tenant's data type; full journey: query through Communication Hub to Control Center with the bound tenant.

Change `strict-tenant-isolation` made decision-tool data-type resolution strict: legacy rows adopted into the root tenant (migration `b8c9d0e1f2a3`), `tenant_id` NOT NULL, and lookups match the exact session tenant only.

Test files added (verified present):

- `backend/tests/integration/test_decision_tool_full_journey.py` — end-to-end decision-tool journey with tenant-bound resolution through the full service chain
- `backend/tests/integration/test_system_tools_tenant_containment.py` — decision-tool strict `(tenant, name)` matching: data types with identical names in two tenants resolve within the calling tenant only; fail-closed scope miss

E2E: N/A — backend-only change, no UI changes.

## decision-tool-contract Update (2026-12)

Decision tools consume a data type as **input only** and declare an **answer contract** as their returned
shape. The former output-data-type selection is retired (accepted only as a legacy seed for tools authored
without questions).

**What to test:**
- **Contract authoring** — saving materialises one contract field per question (key, type, required,
  options/rubric) in the same order and keys; a tool authored only from a legacy output type derives its
  contract from that type's fields with keys equal to the field names. Reads echo the contract and still return
  the legacy reference; updates replace the contract atomically.
- **Readiness** — an enabled tool with no questions and no legacy output type is rejected; the same draft is
  allowed while disabled. Input type alone is insufficient.
- **Execution** — a questions-only tool answers with keys equal to the question keys; a contract-only tool
  synthesises questions from the contract, again keyed identically; no provider/engine change.
- **Description** — the generated description contains the input type and the contract fields and never an
  output-type line.
- **Input drift** — an edited input data type makes the tool report drift naming the added/removed/type-changed
  fields; re-saving recaptures the signature and clears it; a pre-migration row without a signature reports no
  drift.
- **Plan expiry fan-out** — creating, editing or deleting a decision tool stamps the plans of every agent that
  reaches it: direct skill binding, role grant, SOP step (direct and role-bound). Deleting the tool stamps
  before removal. Editing a data type a tool consumes stamps the consumers even though they do not reference the
  type directly, and leaves unrelated agents untouched. Stamping invalidates a ready optimized plan and its
  compiled scripts.
- **Plan authoring visibility** — a skill-bound decision tool appears in the resolved plan graph as
  `decision____<name>` with its generated description and as a topology node; a `tool_call` step naming a real
  decision tool survives authoring while a fabricated name degrades to a generic processing step.
- **Status removal** — no lifecycle status field remains in the editor, list or create/update payloads; the list
  "State" column derives from `ready`/`enabled`; the status column and enum are dropped by the migration; the
  list no longer accepts a status filter; the management tool schema has no status.
- **Editor surface** — live contract preview with per-key type/options, no output data type selector, an
  unsaved-contract-changes indicator, the input-drift alert, multi-line question instructions, a
  no-questions readiness hint, Advanced Options collapsed by default (confidence thresholds hidden until
  expanded), help popups for Enabled/Thresholds/State Preset/Model, a two-handle outcome slider with three
  labelled bands and non-crossing handles, defaults confirm 20% / act 60%, the fixed field order, and the list
  showing the authored slug without the `decision____` prefix.

**Critical scenarios:**
- **WHEN** a tool is created with manual questions **THEN** the persisted and returned contract has exactly one
  entry per question, in order, with matching keys and types.
- **WHEN** the input data type gains a field after the tool was saved **THEN** reading the tool reports drift
  naming that field, and re-saving clears it; **THEN** every agent reaching the tool has a stale plan and no
  servable optimized plan or compiled script remains.
- **WHEN** an agent's plan is regenerated **THEN** the decision tool appears in the plan and topology as
  `decision____<name>`.
- **WHEN** the tool is run **THEN** answer keys are unchanged from the pre-change behaviour for the same
  questions.

**Test files (verified present):**
- `backend/tests/unit/services/test_decision_contract.py` — contract derivation/materialisation, input signature
  and drift, description composition.
- `backend/tests/unit/services/test_config_change_service.py` — plan-expiry fan-out for skill/role/SOP reach and
  the data-type path.
- `backend/tests/unit/services/test_plan_generation_service.py` — decision-tool node/description in the resolved
  graph, step-type hard rule.
- `backend/tests/integration/test_decision_tool_full_journey.py` — authoring → contract → execution journey.
- `backend/tests/integration/test_decision_tool_data_types.py` — input-only consumption and description
  derivation.
- `backend/tests/integration/test_decision_tool_management_end_to_end.py` — management-path create/list/get/update
  journey with the statusless payload and unknown-model rejection.
- `backend/tests/integration/test_system_one_decision_tools.py`,
  `backend/tests/test_phase6_third_party_decision_parity.py` — CRUD, execution, MCP exposure and schema parity
  regression.
- `backend/tests/unit/test_decision_question_derivation.py`,
  `backend/tests/unit/test_decision_state_mapping.py` — question derivation and state mapping regression.
- `frontend/src/__tests__/DecisionToolForm.test.tsx` — no output selector, live contract preview, unsaved-contract
  chip, drift warning, collapsed Advanced Options, slider defaults/labels, fixed field order.
- `frontend/src/__tests__/DecisionToolQuestionEditor.test.tsx`,
  `frontend/src/__tests__/DecisionToolsPage.test.tsx` — question editing and list identifier/state derivation.
- `frontend/src/__tests__/OutcomeThresholdSlider.test.tsx` — two-handle slider, non-crossing handles, band ranges,
  accessible values, defaults.
- `frontend/src/__tests__/decisionContract.test.ts` — contract preview/drift helpers.
- `e2e/tests/system-one-decision-tools.spec.ts` — authoring and execution journeys (mocked regression).

**Manual verification:** airline `best-flight-strategy-picker` shows a single choice question and no output
selector; adding a field to `best-flight-decision-input` surfaces the drift warning, and saving clears it while
the booking agent's plan shows stale; regenerating the plan shows the decision tool in plan/topology; running the
agent yields unchanged answer keys.

**Coverage note:** the dropped `decision_tools.status` column / `decision_tool_status_enum` is a migration
invariant (migration `e1f2a3b4c5d6`) with no dedicated `backend/tests/db/` assertion yet; the observable contract
(no status field in editor, list payload, filter, or management schema) is covered by the frontend and
management-path suites above. Verify the column drop via `information_schema` in the migration review.

## Related

Provider/model management and decision-execution governance added by `decision-model-providers` are covered in `decision-model-providers-test-plan.md`.
