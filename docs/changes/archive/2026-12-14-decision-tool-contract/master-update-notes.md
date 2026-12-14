# Master Doc Update Notes: Decision Tool Output Contract

Apply when the change is accepted. Each item is a targeted edit, not a rewrite.

## `docs/master/product/features/decision-tools.md`

1. Replace the "input/output data types" framing with **input data type + answer contract**.
2. Document the contract as the returned shape: one field per question (key, type, required, options/rubric), persisted on save, previewed live in the editor.
3. Add the **input drift** warning: when the referenced input data type changes after the last save, the editor says so and asks for a re-save; the warning clears on save.
4. Remove the output data type from the authoring narrative. Note it is accepted only as a legacy seed for tools created without questions.
5. Add **plan expiry**: creating, editing or deleting a decision tool expires the plans of every agent that reaches it (skill binding, role grant, or SOP step); editing a data type that a decision tool consumes does the same through the tool.

## `docs/master/technology/modules/decision-tools/tech-spec.md`

1. Overview: replace "Selection of a data type is a read-only registry choice" with the contract model; state that decision tools consume a data type as **input only**.
2. Key components: `DecisionToolService` now materialises the contract and input signature on save; add `decision_contract` helpers to the Code Reference Map.
3. `DecisionTool` model row: add `contract`, `input_signature`; mark `output_data_type_id` retired (compatibility/audit only, FK `ON DELETE SET NULL`).
4. Readiness: `input_data_type_id` + non-empty contract (legacy output reference accepted).
5. Description generation: input type + contract fields; no output type line.
6. Execution: manual questions → contract questions → legacy derivation.
7. API: read gains `contract` and `input_drift`.
8. Add the fan-out section: `agent_ids_for_decision_tool`, extended `agent_ids_for_skill`, `mark_decision_tool_changed`, and the data-type path.
9. Migration note: `d0e1f2a3b4c5`.

## `docs/master/technology/modules/data-types/tech-spec.md`

1. Delete protection and usage listing: decision tools are consumers through their **input** only; the legacy output reference no longer blocks deletion.

## `docs/master/product/features/agent-types.md`

1. Add decision tools to the "an edit invalidates authored plans" list.
2. Add decision tools to the plan-context surface (they appear as `decision____<name>` in the plan and topology).

## `docs/master/technology/modules/agent-types/tech-spec.md` (or equivalent)

1. `_resolve_graph` resolves skill-bound decision tools through their virtual uuid5 id.
2. `config_changed_at` write-path table: add decision-tool create/update/delete.

## `docs/master/ux/prototype` (decision tool editor)

1. Remove the Output Data Type selector.
2. Add the Output Contract preview table and the unsaved-changes chip.
3. Add the input-drift banner.
4. Question instructions becomes a multi-line text area.
5. Remove the Status selector and the "Advanced" chip; the accordion is titled Advanced Options and contains thresholds + state preset.
6. Add the Enabled help popup and the **Outcome Thresholds** range selector (two handles on a 0–100% Confidence line, three coloured outcome bands, helper copy, gate = lowest confidence).
7. Note the new default thresholds: act 60%, confirm 20%.
8. Form order: Enabled + Model directly under the slug; Generated Description collapsed by default; Advanced Options last.
9. Decision-tool list shows the authored slug, not the `decision____` wire prefix.
