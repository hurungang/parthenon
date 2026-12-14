# Data Model: Decision Tool Output Contract

## Changes to `decision_tools`

| Column | Change | Notes |
|---|---|---|
| `contract` | **add** `JSON NULL` | Persisted answer shape derived from questions. `NULL` only for rows that predate the migration and could not be derived |
| `input_signature` | **add** `JSON NULL` | Input data type signature captured at save time; drives the drift warning |
| `output_data_type_id` | **retire** (column kept) | Still accepted/echoed for compatibility and audit. No longer read by readiness, execution, description, usage maps or plan fan-out. FK becomes `ON DELETE SET NULL` |
| `status` | **drop** | `decision_tool_status_enum` removed too. It was only read as a list filter and never gated execution; `enabled` is the single callability switch |
| `act_threshold` | default change | Column/API default `0.6` (was `0.9`); existing rows keep their authored values |
| `confirm_threshold` | default change | Column/API default `0.2` (was `0.7`); existing rows keep their authored values |
| `description` | semantics change | Generated from purpose + input type + contract fields (no output type line) |

No new tables. No change to `decision_tool_questions`, `decision_execution_results`, or their indexes.

## Contract document

```json
{
  "version": 1,
  "fields": [
    {
      "key": "best_flight_slot",
      "type": "choice",
      "required": true,
      "instructions": "…",
      "options": [{"key": "flight_1", "description": "…"}]
    },
    {
      "key": "confidence",
      "type": "score",
      "required": true,
      "rubric": ["1 - very poor", "2 - poor", "…"]
    },
    {"key": "approved", "type": "noul", "required": true}
  ]
}
```

Ordering follows question ordering. `key` is unique per contract (enforced by the question set's existing uniqueness rule).

## Input signature document

```json
{"fields": [{"name": "flights", "type": "array", "is_list": true,
             "child_data_type_id": "e25f…"}]}
```

`type` falls back to `"string"` when a legacy field projection omits it. `child_data_type_id` is included so a re-pointed child reference counts as drift.

## Backfill

Per row, in order:

1. If the tool has questions → contract from questions.
2. Else if `output_data_type_id` is set → contract from that type's `fields` projection.
3. Else → contract stays `NULL` (row is not ready; it was not ready before either).

`input_signature` is captured from the input data type's fields when one is set.

Idempotent: rows that already have a contract are skipped.

## Invariants

- A tool is ready only with `input_data_type_id` **and** a non-empty contract (legacy non-null output reference also accepted for pre-migration rows).
- `contract.fields[*].key` equals `decision_tool_questions.question_key` for manually authored questions; when questions are absent, the contract is the only definition of the answer keys.
- `input_signature` is a snapshot, never a live join; drift is reported, never applied automatically.
