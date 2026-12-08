# Epic PRD: Decision Tool Output Contract

## Epic Overview

A decision tool asks a fixed set of typed questions and returns one typed answer per question. Today the editor also asks the author to bind an **Output Data Type**, which reads like the tool's result contract but is not one: the answers are keyed by the questions, never validated against that data type, and the only thing the binding actually does is generate the questions *when the author wrote none* and add a line to the tool description. Because it looks authoritative but is inert, authors change it and reasonably expect the tool, and every agent using the tool, to change with it. Nothing does. The result is a silent divergence: the tool keeps asking the old questions, agents keep serving plans built against the old shape, and the only way the mistake surfaces is a failed run.

This epic replaces that binding with an explicit, persisted **decision contract**: the answer shape the tool actually produces, derived from its questions and saved with the tool. The author sees a live output preview while editing, sees the saved contract beside it, and is warned when the input data type has drifted since the contract was saved. Any change to a decision tool that a downstream agent depends on — instruction, questions, contract, thresholds, tool lifecycle — now expires that agent's authored plans, exactly as changes to skills, SOPs and data types already do.

## Business Goals

- Make the decision tool's returned shape explicit and inspectable before an agent is wired to it, so authors can see what the tool returns without running it.
- Remove a misleading configuration surface: no author should be able to "change the output type" and see no effect anywhere.
- Guarantee that a change to a decision tool never leaves a stale plan or compiled script silently in service for an agent that uses it.
- Warn an author, at edit time, when the input data type a tool depends on has changed since the contract was saved, so the contract is deliberately re-confirmed rather than silently degraded.
- Preserve every existing decision tool's behaviour across the change: tools that relied on the output data type to generate their questions keep asking exactly the same questions.

## Users & Personas

- **Tenant Administrators / Decision Tool Authors** — Define the judgments agents make. They need the tool's answer shape to be visible and stable, and to be told when their tool no longer matches its inputs.
- **Agent Designers / Workflow Authors** — Bind decision tools into skills and agent types. They need a change to a tool to make their plans visibly out of date instead of silently wrong.
- **Runtime Operators** — Run agents in production. They need a stale composition to fall back to the model-driven path rather than execute a contract that no longer matches.
- **Compliance & Audit Stakeholders** — Need evidence of what a decision tool promised at the time an agent was authored.

## User Stories

- As a decision tool author, I want to see the output contract derived from my questions while I edit, so that I know exactly what the tool returns before an agent depends on it.
- As a decision tool author, I want the contract saved with the tool, so that what an agent was authored against can be inspected later.
- As a decision tool author, I want to be warned when the input data type changed since I last saved, so that I can re-confirm the contract deliberately.
- As a decision tool author, I want to stop being asked for an "output data type" that changes nothing, so that I cannot misconfigure a tool by believing it matters.
- As a decision tool author, I want the question instruction editor to be a proper multi-line field, so that long multi-sentence criteria stay readable.
- As an agent designer, I want editing a decision tool's instruction, questions or contract to mark my agent's plan as out of date, so that I know to re-author it.
- As an agent designer, I want a removed or disabled decision tool to expire the plans of agents that used it, so that no agent is served a composition referencing a tool that no longer exists.
- As a runtime operator, I want a stale plan or script to stop being served automatically, so that production always takes the safe path.
- As a compliance stakeholder, I want to see which agents a decision tool change affected, so that I can prove the propagation happened.

## Acceptance Criteria

**The contract is explicit and persisted**
- On save, a decision tool persists a contract describing each returned field: key, type, required flag, and the options or rubric that constrain it.
- The contract is derived from the tool's questions; when no questions are authored and a legacy output data type is supplied, the contract is derived from that type's fields so the tool's behaviour is unchanged.
- A tool cannot be enabled without an input data type and a non-empty contract.
- A saved tool exposes its persisted contract on read, so an author can compare it with the live preview.

**The author sees what will be returned**
- The editor shows a live output preview computed from the questions currently on the form.
- The editor shows whether the live preview matches the saved contract.
- The editor no longer offers an output data type selector; the input data type selector remains.
- The question instruction field accepts multiple lines.
- Confidence thresholds are hidden under an "Advanced Options" section that is collapsed by default.
- Callability has exactly one switch: Enabled. No lifecycle status flag is presented, stored or filtered on.
- Every advanced control offers an inline help popup, and the confidence thresholds explain the act / confirm / escalate ladder (the gate is the lowest-confidence answer) with a worked example.

**Input drift is surfaced**
- When the referenced input data type's fields changed since the tool was last saved, the editor shows a warning asking the author to review and save again.
- The warning names what changed (fields added, removed, or whose type changed).
- Saving re-captures the input signature, clearing the warning.

**Agent plans expire on dependent change**
- Creating, updating or deleting a decision tool expires the plans of every agent that uses it, whether directly through a skill, through a role grant, or through a SOP step.
- Editing the input data type of a decision tool expires the plans of agents that use that tool, even though those agents do not reference the data type directly.
- Editing a data type refreshes the generated descriptions of decision tools that reference it.
- Expiry uses the existing plan-staleness mechanism; plans are never auto-regenerated.
- A stale plan's optimized plan and compiled scripts are not served or advertised.

**Compatibility**
- Every existing decision tool keeps returning the same answers after the change.
- Existing API clients that still send an output data type continue to work; the value seeds the contract when no questions are supplied.
- Stored descriptions, prompts and management-tool schemas stop presenting the output data type as the returned shape.

## Out of Scope

- Validating provider answers against the contract at execution time (the contract is descriptive, matching today's behaviour).
- Re-writing an author's manual questions when the input data type changes; the author is warned, not overridden.
- Automatic plan regeneration.
- Changing the decision execution protocol, provider abstraction or guardrails.
