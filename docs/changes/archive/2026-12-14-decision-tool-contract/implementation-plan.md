# Implementation Plan: Decision Tool Output Contract

## Phase 1 — Data model

1. Add `contract` and `input_signature` JSON columns to `DecisionTool`; document `output_data_type_id` as retired.
2. Alembic `d0e1f2a3b4c5`: add columns, backfill (questions → contract; legacy output type → contract; input signature), switch the output FK to `ON DELETE SET NULL`, reversible downgrade.
3. Apply with `python -m alembic upgrade head` before testing.

## Phase 2 — Contract core

4. `app/services/system_one/decision_contract.py`: `build_contract_from_questions`, `build_contract_from_fields`, `questions_from_contract`, `contract_fields`, `input_signature`, `diff_input_signature`.
5. `is_decision_tool_ready` / `_validate_readiness`: input + contract (legacy output accepted).
6. `generate_tool_description`: input type line + contract-returned fields; no output type line.
7. `DecisionExecutionEngine.execute`: manual questions → contract questions → legacy derivation.

## Phase 3 — Service + API

8. `DecisionToolService.create/update`: materialise contract + input signature; keep the legacy output type as a seed only; refresh description.
9. `DecisionToolService.refresh_descriptions_for_data_type` for data-type edits.
10. REST: contract + `input_drift` on read; stamp agents on update/delete.
11. Schemas: `contract`, `input_drift`; `output_data_type_id` marked deprecated.

## Phase 4 — Plan expiry

12. `AgentConfigChangeService.agent_ids_for_decision_tool` (skill direct/role/SOP-step paths).
13. Extend `agent_ids_for_skill` with SOP steps.
14. `agent_ids_for_data_type` unions decision-tool consumers.
15. Wire stamps: decision-tool REST update/delete, management-tool create/update/delete, data-type update + description refresh.

## Phase 5 — Plan authoring context

16. `PlanGenerationService._resolve_graph`: resolve decision-tool bindings to `decision____<name>` + description so plans and topology include them.

## Phase 6 — Authoring surfaces

17. Management-tool schema + prompt text: output type marked legacy; contract documented.
18. Assistant seeder/knowledge: stop requiring an output data type; describe the derived contract and drift warning.
19. Editor: remove the output selector, add the live contract preview + saved-contract comparison + drift banner.
20. Question instructions → multi-line text area.
21. i18n keys.

## Phase 7 — Verification

22. Backend unit: contract builders, readiness, drift diff, fan-out resolvers, plan graph inclusion.
23. Backend integration: contract persisted on create/update; legacy seeding preserves answer keys; execution uses the contract; input drift reported then cleared on re-save; update/delete stamps agents; data-type edit stamps agents through the tool and refreshes descriptions.
24. Frontend: editor preview, drift banner, absence of the output selector, multi-line instructions.
25. Regression: decision tool journey, management parity, third-party decision parity suites; frontend decision tool pages.

## Risks

- **Fan-out over-stamping**: including SOP-step skills stamps more agents than before. Accepted: staleness is advisory and never auto-regenerates.
- **Backfill fidelity**: contract must reproduce existing answer keys exactly; covered by a migration test asserting keys for a questions-tool and an output-type-only tool.
- **Legacy clients**: assistant management tools still accept `output_data_type_id`; no client is forced to change in the same release.

## Rollback

Downgrade drops both columns and restores the restrictive FK. Because `output_data_type_id` is retained and all prior behaviour can be reconstructed from questions, a downgrade loses only the drift warnings and the saved contract.
