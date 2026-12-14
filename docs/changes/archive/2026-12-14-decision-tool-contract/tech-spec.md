# Tech Spec: Decision Tool Output Contract

## 1. Model

`DecisionTool` gains two JSON columns and retires one reference:

| Column | Type | Purpose |
|---|---|---|
| `contract` | `JSON NULL` | Persisted answer shape derived from questions at save time |
| `input_signature` | `JSON NULL` | Signature of the input data type captured at save time (drift detection) |
| `output_data_type_id` | unchanged column, **retired** | Legacy seed + audit only. Never read by readiness, execution, description or usage maps |

Contract shape:

```json
{
  "version": 1,
  "fields": [
    {"key": "best_flight_slot", "type": "choice", "required": true,
     "instructions": "...",
     "options": [{"key": "flight_1", "description": "..."}]},
    {"key": "confidence", "type": "score", "required": true,
     "rubric": ["1 - very poor", "2 - poor", "..."]},
    {"key": "approved", "type": "noul", "required": true}
  ]
}
```

`input_signature` shape:

```json
{"fields": [{"name": "flights", "type": "array", "is_list": true,
             "child_data_type_id": "..."}]}
```

## 2. Contract derivation (`app/services/system_one/decision_contract.py`)

- `build_contract_from_questions(questions) -> dict` — one field per question, ordered; `choice` → options from `criteria_options` dict, `score` → rubric from the list, `noul` → no criteria.
- `build_contract_from_fields(fields) -> dict` — legacy seeding from an `AgentDataType.fields` projection (enum → choice with options, number → score with the default rubric, boolean → noul, string/unknown → free-form choice). Mirrors `_derive_question_specs`.
- `questions_from_contract(contract) -> list[DecisionToolQuestion]` — transient (never persisted) question instances for execution and description.
- `contract_summary(contract) -> list[dict]` — UI/description projection.
- `input_signature(fields) -> dict` and `diff_input_signature(stored, current) -> dict | None` — `{added, removed, type_changed}` with human names; `None` when equal or when no signature was captured.

## 3. Service

`DecisionToolService.create/update`:

1. Resolve the input data type (output type still validated for compatibility but treated as legacy).
2. Resolve the question set: supplied `questions` **or** (legacy) `output_data_type_id` fields **or** unchanged stored questions.
3. `tool.contract = build_contract_from_questions(effective_questions)`; when no questions and a legacy output type is present, seed from it instead.
4. `tool.input_signature = input_signature(input_fields)`.
5. Readiness gate: `input_data_type_id` set **and** contract has fields. Legacy rows with a non-null `output_data_type_id` stay ready.
6. Description regenerated from purpose + input type + contract fields.

`DecisionToolService.update` also refreshes `description` for tools whose *referenced input data type* changed — the data-type write path calls `refresh_descriptions_for_data_type`.

`is_decision_tool_ready(tool)` becomes input + contract (legacy output reference accepted).

## 4. Execution

`DecisionExecutionEngine.execute`: effective questions are the manual ones; otherwise `questions_from_contract(tool.contract)`; otherwise legacy `derive_questions_from_output_type`. The engine still raises the existing "no questions and no contract" error.

Answer normalisation is unchanged (keyed by `question_key`).

## 5. API

`GET/PUT /decision-tools`:

- read gains `contract: dict | null` and `input_drift: {changed, added, removed, type_changed} | null`.
- `output_data_type_id` still accepted and echoed; documented as legacy.
- create/update regenerate contract, signature and description.
- update and delete push-stamp affected agents (see §6).

Management tool `create_decision_tool` / `update_decision_tool`: same service path; the typed field declaration marks `output_data_type_id` as legacy and documents the derived contract.

## 6. Plan expiry (`app/services/agents/config_change_service.py`)

New resolvers:

- `agent_ids_for_decision_tool(db, tool_id)` — skills whose `skill_tool_bindings.tool_id` equals `decision_tool_virtual_tool_id(tool_id)`, then agents bound to those skills directly, through a role grant, or through a SOP step (direct binding or role-bound SOP).
- `agent_ids_for_skill` is extended the same way for SOP steps (strictly additive; more agents stamped, never fewer).

`agent_ids_for_data_type` unions the agents of decision tools whose input (or legacy output) references the type or a parent whose child is the type.

Write paths that stamp:

| Path | Fan-out |
|---|---|
| `PUT /decision-tools/{id}` | `agent_ids_for_decision_tool` |
| `DELETE /decision-tools/{id}` | `agent_ids_for_decision_tool` (resolved before delete) |
| Management-tool create/update/delete of `decision_tool` | same |
| `PUT /data-types/{id}` | existing `mark_data_type_changed` (now reaches decision-tool consumers) + `refresh_descriptions_for_data_type` |
| Management-tool data-type update | same |

Stamping only flips `config_changed_at`; `plan_is_stale` then makes the implementation plan stale, `get_optimized_plan_for_serving` return `None`, and `list_invocable_scripts` return `[]`. Regeneration stays explicit.

## 7. Plan authoring context

`PlanGenerationService._resolve_graph` resolves each skill's non-`McpTool` bindings through `resolve_virtual_tool_id` (tenant-scoped) and adds `decision____<name>` with the generated description to `tool_data_list`, so the plan prompt, step-type hard rule and topology can reference decision tools.

## 8. Frontend

- `DecisionToolForm`: input type selector only; output selector removed; live **Output contract** preview table computed from `form.questions`; comparison against the saved contract; input-drift `Alert` from `input_drift`; readiness hint now input + at least one question.
- Core settings (kept out of the accordion): the **Enabled** switch (the single callability switch, with an inline help popup and an on/off explanation) and the decision **Model** selector. The former `status` (draft/active/disabled) label is removed everywhere — it never gated execution.
- Form order: slug → Enabled switch + Model selector → purpose → input type → questions → output contract → **Generated Description** accordion (collapsed) → **Advanced Options** accordion (collapsed, last).
- The **Generated Description** is a collapsed accordion with a help popup; the preview only renders expanded on demand.
- The decision-tool list shows the authored slug (`tool.name`), never the `decision____` wire prefix.
- `OutcomeThresholdSlider`: one `Slider` over 0–1 with two handles (`[confirm, act]`, clamped so confirm ≤ act), `track={false}`, the rail painted as a three-stop CSS gradient (escalate / confirm / act), per-thumb colours (`data-index`), `%` value labels, aria labels per handle, a `Confidence` axis caption and a three-row colour legend with the live ranges. Helper texts: "Outcome field value depends on confidence." and "You can instruct the consuming agent to act differently based on the outcome value from the tool response."
- Defaults: act `0.6`, confirm `0.2` (model server defaults, API schema defaults, editor empty form); existing rows keep authored values.
- `DecisionToolQuestionEditor`: `instructions` becomes `multiline minRows={3}`.
- `decisionToolsApi.ts`: `contract`, `input_drift` typed; `output_data_type_id` marked deprecated.
- i18n: new `decisionTools.contract*`, `decisionTools.inputDrift*`, `decisionTools.advancedOptions*`, `decisionTools.help.*` and status/enabled/threshold help keys.

## 9. Migration

`d0e1f2a3b4c5_add_decision_tool_contract`:

1. Add `contract` and `input_signature` JSON columns.
2. Backfill in Python through the Alembic bind: manual questions → contract; else legacy output type fields → contract; capture input signature from the input data type.
3. `ALTER` the `output_data_type_id` foreign key to `ON DELETE SET NULL` (the reference no longer blocks data-type deletion).
4. Downgrade drops both columns and restores `ON DELETE RESTRICT`.

## 10. Code Reference Map

| Area | File |
|---|---|
| Model | `backend/app/db/models/decision_tools.py` |
| Contract helpers | `backend/app/services/system_one/decision_contract.py` |
| Tool service | `backend/app/services/system_one/decision_tool_service.py` |
| Engine | `backend/app/services/system_one/decision_engine.py` |
| Schemas | `backend/app/schemas/decision_tools.py` |
| REST | `backend/app/api/v1/decision_tools.py` |
| Fan-out | `backend/app/services/agents/config_change_service.py` |
| Plan graph | `backend/app/services/agents/plan_generation_service.py` |
| Management tools | `backend/app/api/v1/internal/management_tools.py` |
| Tool schema text | `backend/app/services/agents/system_tool_registry.py` |
| Assistant prompts | `backend/app/services/agents/assistant_seeder.py`, `assistant_knowledge.py` |
| Editor | `frontend/src/components/decisionTools/DecisionToolForm.tsx`, `DecisionToolQuestionEditor.tsx` |
| API client | `frontend/src/api/decisionToolsApi.ts` |
