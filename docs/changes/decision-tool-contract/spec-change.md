# Spec Change: Decision Tool Output Contract

## Summary

Decision tools stop declaring an inert **output data type** and start persisting an explicit **contract** derived from their questions. Dependent agent plans are expired on any change to the tool, its contract, or the data it depends on.

## Behavioural Delta

| Area | Before | After |
|---|---|---|
| Authoring | Input **and** output data type required to enable; output type generates questions only when none were authored | Input data type required; **contract** (derived from questions) required. No output type selector |
| Authoring layout | Confidence thresholds mixed into the main form beside the model selector; description always expanded | Top of form: slug → **Enabled + Model** → purpose → input type → questions → contract. Then a **collapsed Generated Description** accordion, and **Advanced Options** (outcome thresholds + state preset) **last** |
| Lifecycle status | `status` (draft/active/disabled) shown next to Enabled | Removed from model, API, management tool and UI — it only filtered lists and never gated execution |
| Tool list identifier | Rendered as `decision____<name>` | Shows the authored slug (`<name>`) exactly as the editor does; the wire prefix is an internal detail |
| Confidence thresholds | Two unexplained numbers; defaults act 0.9 / confirm 0.7 | A single 0–100% **Outcome Thresholds** range selector (two draggable handles on a Confidence line) paints the three outcome bands; helper copy explains the gate (lowest-confidence answer) and that the consuming agent honours the outcome. Defaults are now act 0.6 / confirm 0.2 |
| Returned shape | Implicit — implicitly the question keys | Explicit — persisted contract listing key/type/required/options |
| Output data type | Advertised as the result contract, validated nothing | Retired as a configuration surface; still accepted as a legacy seed for the contract |
| Readiness | `input_data_type_id` **and** `output_data_type_id` set | `input_data_type_id` set **and** contract non-empty (legacy rows: non-null legacy output reference also counts) |
| Execution | Manual questions, else derive from output type | Manual questions, else derive from persisted contract |
| Description | Mentions the referenced input **and output** data types | Mentions the input data type and the contract's returned fields |
| Input type edits | Tool description stayed stale; no warning | Dependent tool descriptions regenerated; editor warns about input drift and asks for a re-save |
| Agent plan expiry | Decision tool edits stamped nothing; data-type edits could not reach agents through a decision tool | Decision tool create/update/delete stamps every agent that reaches it (skill, role grant, SOP step); data-type edits fan out through decision tools |
| Plan authoring context | Decision tools invisible to the plan graph and topology | Decision tools appear in the plan graph/topology as `decision____<name>` with their generated description |
| Question instruction field | Single-line text | Multi-line text area |

## Unchanged

- Answer keying (`question_key`), question types (`choice` / `score` / `noul`), criteria validation rules.
- `decision____<name>` wire format, MCP routing, tenant containment, readiness in-band error text for unready tools.
- Decision model provider selection, guardrails, metering, execution-result persistence.
- Plan staleness semantics: stamping only marks plans stale; regeneration stays explicit.

## Compatibility Notes

- `output_data_type_id` remains accepted on create/update and is still returned on read (legacy). It no longer drives readiness, execution, or the description.
- Existing rows are migrated: a contract is materialised from the manual questions, or from the output data type when no questions exist, so answer keys do not change.
- The management-tool schema for `decision_tool` keeps the field for compatibility but documents it as legacy.

## Master Docs To Update

- `docs/master/product/features/decision-tools.md` — output contract replaces the output data type; drift warning; plan expiry.
- `docs/master/technology/modules/decision-tools/tech-spec.md` — contract column, readiness, description, fan-out, execution.
- `docs/master/technology/modules/data-types/tech-spec.md` — decision tools consume input types only; delete protection narrowed.
- `docs/master/product/features/agent-types.md` — decision-tool edits expire plans.
- `docs/master/ux/` decision tool editor prototype — no output type selector; contract preview + drift banner.
