# Legacy Free-Text Schema Migration Notes — `unified-agent-io-contract`

Operator-facing notes on every legacy state the change leaves in the
database, what it means, and what (if anything) to do about it.

**There is no review queue and no approval step.** Nothing in this change
requires an operator decision before the platform works; legacy rows stay
fully readable and functional until someone chooses to modernise them.

## The one rule behind everything below

The migration **never rewrites stored history**. Every legacy state resolves
through the read adapter (`normalize_legacy_contract` /
`normalize_declared_result_type` in `backend/app/services/agents/io_contract.py`)
at read time. A stored value is shown unchanged in API responses (e.g. the
`output_type` field still reads `auto`), while the *declared* result type is
reported alongside it in the new vocabulary.

## Legacy states and their operator action

### 1. Agent type with `output_type = 'auto'` (task agent)

- **Reads as:** `text` (declared result type), with the `legacy_auto` marker.
- **Why:** historical `auto` meant "model decides"; the contract model needs
  an explicit declaration. Existing results were predominantly text, and
  re-classifying from payload content would be unfaithful — a markdown-looking
  body is **not** reclassified as markdown.
- **Operator action:** **none needed.** The agent keeps running and its
  results keep rendering.
- **Optional modernisation:** open the agent type in the Agent Management
  dialog; the form opens with **text** pre-selected and a legacy note. Choose
  the explicit result type you want and save. An explicit save is also the
  only way an `auto` row can be updated at all (the API rejects keeping
  `auto` on an edited configuration with guidance naming `output_type`).

### 2. Agent type with `output_type = 'auto'` (conversational agent)

- **Reads as:** `markdown` (declared result type). `auto` is the *expected*
  stored value for pre-change conversational agents and is **not** flagged as
  a legacy defect (no `legacy_auto` marker).
- **Operator action:** **no action needed.** Conversational agents have no
  result-type setting at all in the new model; their effective result type is
  always markdown.

### 3. Agent type with `output_type = 'typed'` and **no** output data type

- **Reads as:** `text` (declared result type), with the
  `typed_without_data_type` marker and the `legacy_contract` flag.
- **Why:** "typed without a contract" is not a meaningful declaration under
  the new model; the historical runs produced free text, so they read as text.
- **Operator action:** **none needed.**
- **Optional modernisation:** assign an output data type (the agent becomes
  genuinely `typed`), or switch the result type to `text` explicitly.

### 4. Agent type carrying a legacy free-text `input_schema` / `output_schema`

- **Reads as:** the schema is surfaced **read-only** (the
  `legacy_input_schema` / `legacy_output_schema` markers, `legacy_contract`
  flag, `ContractSource.legacy_schema`). It is **never enforced** — no run is
  validated against it, and no run is rejected because of it.
- **What the read-only legacy marker means:** "this definition predates the
  data-type registry; it is displayed exactly as authored, it constrains
  nothing, and the platform will not modify or delete it." The agent remains
  fully editable; only the schema part has no editor.
- **Why no automatic conversion:** a free-text JSON Schema can express things
  the guided field model cannot (nested objects, `oneOf`, arbitrary
  formats, patterns). Converting such a schema into guided fields would be
  **unfaithful** — either fields would be silently dropped or the definition
  silently rewritten. The product's rule is: convert only when the conversion
  is faithful; otherwise surface the legacy definition as-is. The data-type
  source view accepts the full supported JSON-Schema subset, so nothing blocks
  a *manual* conversion.
- **Operator action:** **none needed** for continued operation.
- **Recommended manual path to convert a legacy definition into a data type:**
  1. Open the agent type dialog and copy the legacy schema from the read-only
     preview (or read `input_schema` / `output_schema` from the API).
  2. Decide which side it belongs on: request payloads → the agent's **input
     contract**; results → an **output data type**.
  3. Create a data type in **Data Types** using the **Schema source** tab and
     paste the definition. The validator reports field-specific problems for
     anything outside the supported subset (nested objects, unlisted formats)
     — trim those by hand; the guided editor then reports whether the saved
     definition is fully guided-representable.
  4. Assign the data type to the agent type (input contract slot and/or the
     `typed` result type).
  5. Optionally clear the legacy schema columns by saving the agent type once
     with the new contracts in place — after that the legacy markers
     disappear. (Clearing them is cosmetic; leaving them causes no harm.)

### 5. Pre-change typed **output records** (`agent_outputs` rows)

- **Reads as:** `typed`. The backfill set `result_type = 'typed'` on every
  row with an attached data type; payloads, validation verdicts and raw
  fallbacks are unchanged and **never revalidated**.
- **Operator action:** **no action needed.**

### 6. Historical **session results** (`agent_jobs` rows with NULL envelope facts)

- **Reads as:** whatever the legacy adapter resolves from the agent type
  (`auto` → text/markdown per §1–2, typed-without-data-type → text per §3).
  The recorded payload renders byte-identically to before; no retroactive
  validation runs.
- **Operator action:** **no action needed.**

### 7. Data type rows without a canonical definition (pre-backfill)

- **State:** resolved by the backfill revision `049a7cbb10a8` — every row now
  carries a derived canonical definition (field order, enum values, required
  flags and descriptions preserved) and `schema_version = 1`. Definitions that
  could not be derived faithfully are marked `is_guided_representable = false`
  and still display from their original field list.
- **Operator action:** **no action needed.** A `is_guided_representable`
  marker only means the *guided editor* cannot render every part of the
  definition; the **source view** can, and saving from either view keeps the
  definition intact.

## Summary table

| Legacy state | Reads as | Marker | Operator action |
|---|---|---|---|
| Task agent, `auto` | `text` | `legacy_auto` | None (optionally pick an explicit type when editing) |
| Conversational agent, `auto` | `markdown` | none (expected value) | None |
| Typed agent, no data type | `text` | `typed_without_data_type` | None (optionally assign a data type) |
| Free-text input/output schema | surfaced read-only, unenforced | `legacy_input_schema` / `legacy_output_schema` | None (manual conversion path in §4 if desired) |
| Pre-change typed output records | `typed` | — | None |
| Historical sessions (NULL envelope facts) | adapter-resolved at read | — | None |
| Data types without canonical definition | derived definition, version 1 | `is_guided_representable` where partial | None |

## Related documents

- Deployment and rollback: [migration-runbook.md](migration-runbook.md)
- Read-adapter behaviour (implementation):
  `backend/app/services/agents/io_contract.py` — `normalize_legacy_contract`
- Master-doc hand-off: [master-update-notes.md](master-update-notes.md)


## Revision 3 (`a7c2e9b4d1f8`) — typed input schemas are now converted automatically

The manual conversion path above is no longer needed for the most common case.
The migration creates one registry data type per typed agent that still carried
a legacy free-text input schema (`<agent name> Input`, slug `<agent name>-input`)
and assigns it as that agent's input contract. The original schema is stored
verbatim, so nothing is lost:

- **Flat schemas** (string / number / boolean / date / enum values / primitive
  lists) — fully guided-representable; the registry opens them in the guided
  editor and they behave exactly like hand-authored data types.
- **Schemas with extra validation keywords** (`pattern`, `minimum`, unknown
  formats) — stored verbatim and marked **source-only**
  (`is_guided_representable = false`). They keep their stricter validation; edit
  them in the Schema source tab.
- **Schemas outside the data-type model** (nested objects, one-of/any-of,
  non-string enum values, array-of-object) — **not converted**. The agent keeps
  its legacy schema (readable, unenforced) and the manual path in the previous
  section still applies.
- **Free-prompt agents** (`input_type='none'`) with vestigial schemas — no data
  type is created; nothing changes for them.

Rolling the revision back removes exactly the migrated data types (identified
by the migration provenance marker in their description) and restores the
agents' legacy state; definitions touched by an operator afterwards survive.
