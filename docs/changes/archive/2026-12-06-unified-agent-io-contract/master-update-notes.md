# Master-Doc Update Notes — `unified-agent-io-contract`

Hand-off notes for the master-update stage. Every master file named in this
change's `architecture.md`, `data-model.md`, and `spec-change.md` has one
entry with the specific change required. **`docs/master/**` was NOT edited in
this change.**

Sources of truth for the deltas: the change docs
(`tech-spec.md`, `architecture.md`, `data-model.md`, `spec-change.md`), the
migration revisions (`fda207236c60`, `049a7cbb10a8`), and
`backend/app/services/agents/io_contract.py` (the single contract module).

---

## `docs/master/architecture/system-overview.md`

- Add a section stating the universal **Agent Result Envelope** as a
  cross-cutting invariant on every execution path (LLM, fully-scripted,
  delegated, conversational, failed), the registry **data type** as the single
  input/output contract unit, and that **only Control Center resolves
  contracts** (the pure module `io_contract` is shared read-only with Agent
  Runtime; it holds no datastore access).
- Add a diagram (≤15 nodes) of the contract-resolve → execute → envelop →
  consume loop.
- Add "contract resolution + envelope production" to the Control Center and
  Agent Runtime key-responsibility bullets; note the Communication Hub remains
  transport-only and gains no data access.

## `docs/master/architecture/modules/agent-lifecycle.md`

- In phases 3–6, state that dispatch carries a **read-only contract snapshot**;
  that every completion (including failure) yields the envelope; and that the
  Result Persistence phase records status, declared result type, payload and
  contract metadata. Update the "Result Persistence and Completion" sequence
  to persist an envelope (declared result type + validation status alongside
  the payload).

## `docs/master/architecture/modules/execution-logs.md`

- Replace the assumption of per-surface result shapes with "renders from the
  envelope + declared result type" (execution log, result repository, exports
  and the UI all read the same envelope facts).
- Note the delegation status events carry the delegated **declared result
  type**.

## `docs/master/architecture/modules/communication.md` **and**
## `docs/master/architecture/modules/communication-hub/architecture.md`

- Document the delegation hand-off carrying the **envelope plus declared
  result type** (validated child input before dispatch; envelope relayed
  byte-identical).
- Keep the explicit statement that CH remains **forward-only**, gains no data
  access, and never inspects payload semantics (shape detection for
  byte-identical relay is the only envelope awareness, per task 3.7).

## `docs/master/architecture/modules/sandboxed-scripting.md`

- Add **step-level contracts** (`typed`/`json` boundaries are scriptable;
  `text`/`markdown` boundaries are semantic bridges), the **contract-mismatch
  fallback trigger** (routes to the LLM path — never a run failure), and that
  a `fully_scripted` claim requires every boundary to be typed or JSON (plan
  validation is the binding authority).
- Add the envelope to script outcome reporting.

## `docs/master/architecture/modules/control-center/optimization-and-plans.md`

- Document `get_execution_log` exposing the **reference result and contract**,
  and `generate_optimized_plan` validating step contracts, hand-offs and
  `fully_scripted` claims. Replay verification also checks the produced result
  against the declared output contract (replay-only, unchanged).

## `docs/master/architecture/modules/decision-tools/architecture.md`

- Note that selected data types carry **child references, list fields and the
  source view** in their resolved tool schemas, and that selection stays a
  **read-only registry choice** (no ad-hoc schemas; deletion protection names
  decision tools as dependents).

## `docs/master/architecture/modules/third-party-agent-integration/architecture.md`

- Note **input validation against the input data type before enqueue**
  (field-level rejection, no session row) and **envelope-shaped delivery**
  (status, declared result type, payload, validation status, error) on the
  poll surface — same normalisation as the in-product read path.

## `docs/master/architecture/modules/agent-management-panel.md` **and**
## `docs/master/architecture/modules/agent-types.md`

- Note the **in-dialog read-only schema preview**, the **input data type
  slot**, and result-type-labelled rendering.
- Keep the canonical topology-canvas wording: contract slots render input
  none/conversation and the declared result type for task agents;
  conversational output is fixed to markdown (no selector).

---

## `docs/master/data-model/modules/agents/entities.md`

- Rewrite the `AgentDataType` block: **canonical definition** (`schema`) +
  `schema_version` + `is_guided_representable`, `fields` as the guided
  **projection**, child reference (single and list) fields, and the
  one-level / same-tenant / deletion-protection rules (service-layer
  enforced, not composite-FK).
- Add the **`AgentDataTypeChildReference`** entity and its two edges (parent
  cascade / child restrict, unique `(parent_data_type_id, field_name)`,
  tenant-indexed).
- Update `AgentType`: `input_data_type_id` slot; explicit result-type
  vocabulary (`text`/`markdown`/`json`/`typed`) with legacy `auto` retained
  read-only; legacy free-text schemas marked read-only; invariants
  (typed ⇄ data type bidirectional, conversational carries neither, `auto`
  rejected on new/edited saves) enforced on save only.
- Update `AgentSession` (`agent_jobs`): `result_type` +
  `result_validation_status` columns (nullable; pre-change rows read through
  the legacy adapter), envelope payload in `output_data`.
- Update `AgentOutput`: `result_type` (backfilled to `typed`).
- Replace the business rule "when output type is typed the data type must be
  non-null" with the **bidirectional invariant**; add child-reference and
  envelope rules.
- Refresh the `**Sources**` line if the child-reference entity gets its own
  module file.

## `docs/master/data-model/overview.md`

- No new domain and no new cross-domain edge; check that the Agents row's
  scope text still reads correctly. Do not grow the hub diagram beyond its
  current budget.

## `docs/master/data-model/modules/operations/entities.md`

- Verify only: it references sessions as relationship context. Add a sentence
  stating results are read from the **session envelope** when they are not
  typed, if the module's result narrative would otherwise imply every result
  has an output record.

---

## `docs/master/product/features/agent-data-types.md`

- The data type is the **contract unit for input and output**; document
  one-level child references, list fields (primitives and children), the
  **schema source view** alongside the guided editor, validate-only source
  endpoint, and the expanded deletion/edit safeguards (dependents named:
  parent data types with field names, agent types split by input/output,
  decision tools).

## `docs/master/product/features/agent-outputs.md`

- Typed payload lives **inside the universal envelope**; one content type per
  result (`typed`/`json` → JSON, `markdown` → markdown, `text` → text) is
  consistent across execution log, repository and CSV export; validation
  verdicts are reported without payload parsing (filters on result type and
  validation status).

## `docs/master/product/features/agent-execution.md`

- **One result envelope on every execution path, including failure** (failed
  and terminated runs produce a failed envelope with error category — no
  synthesised payload) and conversational turns log internal-only envelopes.

## `docs/master/product/features/agent-types.md`

- **Explicit, enforced result type** (text/markdown/json/typed; `auto`
  retired for new and edited configurations); assignable **input data type**;
  conversational agents carry no contracts and are always markdown;
  invariants enforced on save with field-named rejections.

## `docs/master/product/features/agent-management.md`

- **In-dialog read-only schema preview** (one-level child expansion, list
  markers, updates on selection change); the input slot is a **data type**
  selection (replacing the free-text input schema); structured input entry at
  launch for agents with an input contract.

## `docs/master/product/features/agent-session-logs.md`

- The result tab **renders from the envelope** with a visible declared result
  type badge; typed payloads render structurally, JSON as JSON, markdown as
  markdown; validation-failure shows the recorded verdict with raw fallback;
  failure shows error with no payload; legacy results render with the type
  resolved by the backend.

## `docs/master/product/features/software-3-0-agent-framework.md`

- **Result-type-aware scriptability verdict** (typed/json scriptable;
  text/markdown require a model); the optimizer reads the **reference run's
  actual result and contract** from the execution log; step contracts are
  validated at plan generation; replay verification checks the produced
  result against the declared output contract.

## `docs/master/product/features/sandboxed-scripting.md`

- Script results and steps are **declared in the envelope**; a
  `fully_scripted` claim requires **typed or JSON boundaries only** (plan
  validation is the binding authority; a text/markdown boundary forces the
  LLM path via the contract-mismatch fallback).

## `docs/master/product/features/agent-plan-mode.md`

- Plan payloads record the **declared result type per step and per hand-off**;
  older plans without them still load and resolve at read time (no new entity
  or column).

## `docs/master/product/features/decision-tools.md`

- Inherits **child references, list fields and the source view** in resolved
  schemas; selection stays a **read-only registry choice**; deletion
  protection names decision tools as dependents.

## `docs/master/product/features/third-party-agent-integration.md`

- `/integrate/config` returns the **resolved input contract** (identity, slug,
  schema, structured-input-required); typed submissions are **validated
  against the input data type before enqueue** (field-level errors, no
  session row); `/integrate/session/{id}` returns the **envelope** (same
  shape/result type as the product shows). Credential classes, origin
  allowlist, rate limits and the non-conversational restriction unchanged.

## `docs/master/product/features/control-center-assistant.md`

- Conversational data-type management at **parity with the expanded
  definition model** (canonical definition, list flags, child references;
  correctable field-level validation errors); preview-and-approval and the
  no-deletion rule unchanged; agent-type tooling accepts the input data type
  and enforces the same invariants.

---

## `docs/master/ux/README.md`

- Data type editor gains **guided + source tabs** over one definition (tab
  switching never changes the definition); **in-dialog contract preview** in
  the agent type dialog; **structured input entry** at launch (repeatable
  rows for lists, nested groups for children); **result rendering from the
  envelope** with a visible result-type badge; consumer warnings and blocked
  deletion with named dependents.

## `docs/master/ux/agent-session-log-ui.md`

- Result rendering shows the **declared result type** and reads the payload
  from the **envelope**; result-type and validation-status columns/filters on
  the repository and outputs pages, carried into the detail drawer and CSV
  export; legacy agents/results presented in the new vocabulary with legacy
  notes.

---

### Checklist for the master-update stage

- [ ] Each file above updated with its bullet(s); no master file edited in
      this change remains untouched without an explicit "verify only" note.
- [ ] New enum/column names match the data-model module text
      (`schema`, `schema_version`, `is_guided_representable`,
      `input_data_type_id`, `result_type`, `result_validation_status`,
      `agent_data_type_child_references`).
- [ ] The vocabulary is consistent everywhere: "declared result type"
      (`text`/`markdown`/`json`/`typed`), legacy `auto` always described as a
      read-only normalised-at-read state, "Agent Result Envelope" for the
      result shape.
