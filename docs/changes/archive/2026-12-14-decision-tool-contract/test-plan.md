# Test Plan: Decision Tool Output Contract

## Scope

Contract authoring and persistence, legacy compatibility, input drift, plan expiry fan-out, plan-authoring visibility, and the editor changes.

## Backend — contract

| # | Case | Expected |
|---|---|---|
| C1 | Create with manual questions | Response `contract.fields` has one entry per question, same order and keys, correct type/required/options/rubric |
| C2 | Create with only a legacy output type, no questions | Contract derived from the type's fields (enum → choice with options, number → score, boolean → noul, string → free-form choice); keys equal the type's field names |
| C3 | Read a tool | `contract` present; `output_data_type_id` still echoed |
| C4 | Update questions | Contract replaced atomically and persisted |
| C5 | Update that removes all questions and the legacy output type | Save rejected while enabled (readiness); allowed when disabled |
| C6 | Execution of a questions-only tool | Answer keys equal the question keys; no provider/engine change |
| C7 | Execution of a contract-only tool (no questions) | Questions synthesised from the contract; answer keys equal contract keys |
| C8 | Description | Contains the input type and the contract fields; never an output-type line |

## Backend — drift

| # | Case | Expected |
|---|---|---|
| D1 | Input type unchanged | `input_drift` null |
| D2 | Field added to the input type | `input_drift.changed = true`, `added` names the field |
| D3 | Field removed / type changed | `removed` / `type_changed` populated |
| D4 | Re-save after drift | Signature recaptured; `input_drift` null |
| D5 | No signature captured (pre-migration row) | No drift reported |

## Backend — plan expiry

| # | Case | Expected |
|---|---|---|
| P1 | Decision tool updated; agent bound to the skill directly | `config_changed_at` advances; `plan_is_stale` true |
| P2 | Same, via a role grant | Stamped |
| P3 | Same, via a SOP step (direct SOP binding and role-bound SOP) | Stamped |
| P4 | Decision tool deleted | Agents stamped before deletion; tool row gone |
| P5 | Input data type edited | Agents using the tool stamped even though they do not reference the type; other agents untouched |
| P6 | Legacy output type edited | Consumers found through the retired reference (audit) remain protected until removed |
| P7 | Unrelated agent | `config_changed_at` unchanged |
| P8 | Ready optimized plan + compiled scripts after stamping | `get_optimized_plan_for_serving` returns None; `list_invocable_scripts` returns [] |

## Backend — plan authoring

| # | Case | Expected |
|---|---|---|
| G1 | Graph resolution for an agent whose skill binds a decision tool | `decision____<name>` in `graph.tools` with the generated description |
| G2 | Step-type hard rule | A `tool_call` step naming `decision____<name>` is preserved; a made-up name becomes `processing` |
| G3 | Topology | Decision tool node present |

## Frontend

| # | Case | Expected |
|---|---|---|
| F1 | Form with manual questions | Live preview lists each key/type and options/rubric |
| F2 | Output data type selector | Not rendered |
| F3 | Saved contract differs from the live preview | "Unsaved contract changes" indicator |
| F4 | Tool with `input_drift.changed` | Warning alert names added/removed/type-changed fields |
| F5 | Question instructions | Rendered as a multi-line text area |
| F6 | No questions | Readiness hint requires at least one question (input type alone is insufficient) |
| F7 | Advanced options collapsed by default | Confidence thresholds are not visible until the accordion is expanded |
| F8 | Help popups | Enabled, Thresholds, State Preset and Model each expose an info-icon popup; the threshold copy explains the gate and the ladder |
| F9 | Outcome slider | Two handles on one Confidence line; three coloured bands (escalate/confirm/act) with live ranges; handles never cross; `%` aria values |
| F9a | Slider defaults | New tools start at confirm 20% / act 60%; API/model defaults match |
| F10 | Status removed | The editor, list page and create/update payloads contain no lifecycle status field; the list "State" column derives from `ready`/`enabled` |
| F11 | Backend status removal | `decision_tools.status` and `decision_tool_status_enum` are dropped; list no longer accepts a status filter; management tool schema has no status |
| F12 | Form order | slug → Enabled + Model → purpose → input type → questions → contract → Generated Description (collapsed) → Advanced Options (last) |
| F13 | List identifier | The list shows the authored slug, not the `decision____` prefix |

## Regression

- `tests/integration/test_decision_tool_full_journey.py`
- `tests/integration/test_decision_tool_data_types.py`
- `tests/integration/test_decision_tool_management_end_to_end.py`
- `tests/integration/test_management_tool_full_field_parity.py`
- `tests/integration/test_system_one_decision_tools.py`
- `tests/integration/test_phase6_third_party_decision_parity.py`
- `tests/unit/test_decision_question_derivation.py`, `test_decision_state_mapping.py`
- `tests/unit/services/test_config_change_service.py`, `test_plan_generation_service.py`
- Frontend `DecisionToolForm.test.tsx`, `DecisionToolsPage.test.tsx`, `DecisionToolQuestionEditor.test.tsx`

## Manual verification

1. Open the airline `best-flight-strategy-picker` tool: preview shows `best_flight_slot (choice)`; no output selector.
2. Edit the `best-flight-decision-input` data type (add a field) → reopen the tool → drift warning names the field; save clears it and the booking agent's plans show stale.
3. Regenerate the agent plan → decision tool appears in the plan/topology.
4. Run the booking agent → decision answer keys unchanged.
