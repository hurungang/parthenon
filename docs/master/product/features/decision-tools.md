# Decision Tools

## Overview
Decision Tools let users define their own fast, structured snap-judgment tools that behave exactly like built-in system tools. Instead of relying on text-generating language models for every operational decision, a decision tool evaluates a predefined set of atomic questions against a prepared context and returns structured typed answers — chosen options, scores, or yes/no values — each with a probability distribution and a confidence level. A decision tool consumes an existing [Agent Data Type](agent-data-types.md) as its **input**, and produces an explicit **answer contract** derived from its questions: one field per question, with the key, type, required flag, and options or rubric the answer is expressed in. That contract is saved with the tool, previewed live while editing, and is what agents are authored against — there is no separate output data type to configure. Decision tools are defined entirely by users (not platform code), are administered under the Agent module alongside agents and skills, and are consumed through the same channels as system tools: available in the tool registry when defining skills, grantable through roles, invocable by agents and SOPs, and exposed as MCP tools to external clients. Each decision tool explicitly selects an enabled model from the [Decision Model Providers](decision-model-providers.md) catalogue. Skills themselves are unchanged, giving the platform a second, faster decision-making pathway alongside LLM-based skills.

## Business Goals
- Reduce decision latency and cost for high-volume, structured judgments by routing them to a decision model instead of text generation.
- Increase automation coverage safely: every result carries confidence, enabling auto-acting on high-confidence answers and controlled escalation on low-confidence ones.
- Let business owners extend the platform themselves — capturing snap judgments without platform code changes.
- Make the shape a tool returns explicit and inspectable before an agent is wired to it, so authors can see what it produces without running it.
- Guarantee that a change to a decision tool never leaves a stale plan or compiled script silently in service for an agent that uses it.
- Keep one unified tooling model: skills, agents, SOPs, permissions, and MCP exposure all work with decision tools exactly as they do with system tools.

## Who Uses It
- **Decision Tool Authors / Power Users**: Define and manage decision tools within their tenant — questions, criteria, state mapping, input data type, and the answer contract those questions produce.
- **Agent Designers / Workflow Authors**: Bind decision tools into skills, roles and agent types, and need a change to a tool to make their authored plans visibly out of date rather than silently wrong.
- **Platform Administrators**: Manage the decision model providers, credentials, and enabled models the tools rely on.
- **Agent / SOP Operators**: Associate decision tools with agent roles, agent types, and SOPs; monitor execution results including confidence.
- **Enterprise Consumers / External MCP Clients**: Invoke decision tools and act on structured answers using confidence-based thresholds.
- **Compliance & Audit Stakeholders**: Need evidence of what a decision tool promised — its saved answer contract — at the time an agent was authored.

## What It Does
- Provides a dedicated Decision Tools administration area within the Agent module, where users manage agents and skills — not in system configuration.
- A decision tool bundles:
  - **Questions** — one or more atomic questions, each of type **Choice** (options list; returns chosen option, probabilities, confidence), **Score** (ordered rubric legend; returns score, legend, probabilities, confidence), or **Yes/No probability** (returns a probability value).
  - **Per-question instructions and criteria/options** appropriate to the question type, entered in a field that accepts multiple lines so long multi-sentence criteria stay readable.
  - **State preset** — a guided mapping of user input and/or agent data into the context evaluated by the model.
  - **Input data type** selected from the [Agent Data Type Registry](agent-data-types.md) — authors choose an existing data type rather than hand-writing a schema; the chosen type can be viewed read-only inside the definition dialog and inherits the registry's structure (one level of child data types, list fields, and field descriptions). Selection stays a read-only registry choice: no ad-hoc schema is authored in the tool.
- Every decision tool also has an **answer contract** — the shape it returns — with one field per question carrying the answer's key, type, required flag, and its options or rubric. The contract is derived from the tool's questions, saved with the tool on save, and never configured by hand.
- The editor previews the contract live from the questions currently on the form and shows whether that preview matches the saved contract, so the returned shape is visible before any agent depends on it.
- Definition follows a natural order: the tool's name and enabled state, its model, its purpose, the input data type, then the questions and the contract they produce; the generated description is available in a collapsed section and confidence thresholds sit last under collapsed advanced options.
- The editor warns about **input drift**: when the referenced input data type's fields have changed since the tool was last saved, it names what changed (fields added, removed, or whose type changed) and asks the author to review and save again. Saving re-captures the input shape and clears the warning. The author's questions are never rewritten automatically.
- Callability is one switch — **Enabled**. There is no separate lifecycle status: a tool is either callable or not.
- State mapping is guided: instruction text explains context injection, the system auto-detects context path placeholders used in question instructions, and selecting the input data type automatically populates the mapping property selectors.
- An AI generation button — the same mechanism used to draft agent skill instructions — produces a first draft of questions and state mapping from the tool description and chosen input data type, for the author to review and adjust.
- The tool description is auto-generated from the input data type and the contract's returned fields and is what skills, agents, and MCP clients see — no manual documentation. Editing a data type refreshes the generated descriptions of the decision tools that reference it.
- Definition requires a configured decision model: if no enabled model exists in the [Decision Model Providers](decision-model-providers.md) catalogue, the author is clearly informed and cannot proceed. A tool cannot be enabled without an input data type and a non-empty contract.
- Executing a decision tool sends the constructed context plus all predefined questions in a single evaluation and returns structured typed answers per question — values, probabilities, and confidence.
- Confidence supports threshold behaviour on every result: the outcome thresholds (by default act at 60% and confirm at 20%) divide confidence into act automatically, confirm with caution, and escalate to a human; the decision is gated by the **lowest-confidence** answer, and the consuming agent honours the outcome. Every advanced control explains itself in place.
- Creating, editing or deleting a decision tool expires the authored plans of every agent that reaches it — through a skill binding, a role grant, or a SOP step — and editing the input data type of a tool does the same through the tool. Plans are marked out of date and re-authored only on explicit request; a stale plan's optimized form and compiled scripts are not served.
- Executions are logged and auditable like other tool and skill executions.
- Complex judgments are decomposed by the author into multiple predefined questions; each question remains an atomic snap judgment and composition happens at the consumer level.

## Key Concepts
- **Decision Tool**: A user-defined snap-judgment tool bundling questions, criteria, a state preset, a typed input data type, and the answer contract those questions produce.
- **Question Type**: Choice, Score, or Yes/No probability — each an atomic judgment with its own result shape.
- **Answer Contract**: The persisted shape a decision tool returns — one field per question with its key, type, required flag, and options or rubric. It is derived from the questions, saved with the tool, and is what plans and consumers are authored against.
- **Input Drift**: A saved tool whose referenced input data type has since changed; the editor surfaces it and asks for a deliberate re-save rather than silently degrading the contract.
- **State Preset**: The mapping that assembles user input and agent data into the context the model evaluates.
- **Outcome Thresholds**: The act / confirm / escalate boundaries on confidence, gated by the lowest-confidence answer.
- **decision Name Prefix**: Decision tool names are distinguished from system tools in every listing, permission grant, and plan as `decision____<name>` (mirroring the "system" prefix), while management lists show the authored name exactly as the editor does. "decision" is reserved as an MCP slug namespace word so no other MCP server can conflict with it.
- **Tenant Containment**: Decision tool names are unique within a tenant, not globally — the same name can exist independently in every tenant, and all lookups, permissions, and invocations resolve within the caller's tenant.

## User Stories
- As a **decision tool author**, I want a guided form for defining questions with instructions and criteria, so that I can capture snap judgments without technical knowledge.
- As a **decision tool author**, I want to see the answer contract my questions produce while I edit, and to know whether it matches what was saved, so that I know exactly what the tool returns before an agent depends on it.
- As a **decision tool author**, I want the contract to be saved with the tool, so that what an agent was authored against can be inspected later.
- As a **decision tool author**, I want to be warned when the input data type changed since I last saved, so that I can re-confirm the contract deliberately instead of shipping a silent mismatch.
- As a **decision tool author**, I want to stop being asked for an output data type that changes nothing, so that I cannot misconfigure a tool by believing it matters.
- As a **decision tool author**, I want the question instruction field to accept multiple lines, so that long multi-sentence criteria stay readable.
- As a **decision tool author**, I want to pick an existing Agent Data Type as the input instead of hand-writing a schema, so that definition stays simple and reuses the platform's typed-schema catalogue.
- As a **decision tool author**, I want an AI generation button that drafts questions and state mapping from my description, so that I start from a good draft instead of a blank form.
- As a **decision tool author**, I want the tool description generated for me, so that skills and agents can select and use the tool correctly.
- As a **decision tool author**, I want tool names unique within my tenant only, so that my team can use natural names even when other tenants use the same ones.
- As an **agent operator**, I want saved decision tools to appear in the tool registry when defining skills, just like system tools, so that I can attach them without any extra step.
- As an **agent designer**, I want editing a decision tool's instruction, questions or contract to mark my agent's plan as out of date, so that I know to re-author it.
- As an **agent designer**, I want a removed or disabled decision tool to expire the plans of agents that used it, so that no agent is served a composition referencing a tool that no longer exists.
- As a **runtime operator**, I want a stale plan or script to stop being served automatically, so that production always takes the safe path.
- As an **agent operator**, I want decision tools grantable through roles and associable to agents and SOPs, so that I manage one permission and invocation model.
- As a **downstream consumer**, I want confidence on every decision, so that I can act automatically, confirm with caution, or escalate to a human.
- As an **external MCP client**, I want decision tools exposed as MCP tools, so that I can invoke them through the same channel as other tools.

## Acceptance Criteria
- Users can create, edit, and delete decision tools from the Decision Tools area within the Agent module; after each operation the tools list refreshes automatically without a manual page reload.
- Tool names are unique within the tenant; duplicate names are rejected with a clear message, and a name freed by deletion can be reused.
- When creating or editing a decision tool, the system verifies an enabled decision model exists in the Decision Model Providers catalogue; if none exists, the user is clearly informed and cannot proceed. The definition form reflects the configured model's interface requirements.
- The definition form offers an **input** data type selector and no output data type selector; the input data type, the questions, and the answer contract they produce are the only contract surfaces.
- On save, the tool persists an answer contract describing each returned field: key, type, required flag, and the options or rubric that constrain it.
- The contract is derived from the tool's questions; when no questions are authored and a legacy output data type is supplied, the contract is derived from that type's fields so the tool's behaviour is unchanged. A saved tool exposes its persisted contract on read, so an author can compare it with the live preview.
- The editor shows a live output preview computed from the questions currently on the form, and shows whether that preview matches the saved contract.
- A tool cannot be enabled without an input data type and a non-empty contract. Readiness is never presented as depending on an output data type.
- Entering an output data type is accepted only as a legacy seed for a tool created without questions; it is never described, stored, or displayed as the tool's returned shape.
- The question instruction field accepts multiple lines.
- Callability has exactly one switch — Enabled. No lifecycle status flag is presented, stored, or filtered on.
- Confidence thresholds are presented as a single outcome-threshold control with the three act / confirm / escalate bands, with defaults of act at 60% and confirm at 20%, explanatory copy that the decision is gated by the lowest-confidence answer, and inline help on every advanced control. They sit in advanced options, collapsed by default.
- When the referenced input data type's fields changed since the tool was last saved, the editor warns the author, names what changed (fields added, removed, or whose type changed), and asks for a re-save; saving clears the warning.
- Editing a data type refreshes the generated descriptions of the decision tools that reference it as input.
- Input data types are selected from existing Agent Data Types; chosen types can be viewed read-only inside the dialog without leaving the form, showing the same fields, allowed values, and child/list structure the registry defines.
- A data type consumed as a decision tool's input cannot be deleted while it is still referenced, and the deletion message names the decision tool as a dependent. A legacy output reference no longer blocks deletion.
- Question instructions support context path placeholders, which the form auto-detects; after selecting the input data type, its properties populate the mapping property selectors automatically.
- The AI generation button drafts questions and state mapping from the description and chosen data type; drafts are always shown for author review and adjustment before saving.
- Each question has a type (Choice, Score, or Yes/No probability) with instructions and criteria/options appropriate to the type; at least one question is required.
- The tool description is auto-generated from the input data type and the contract's returned fields and shown consistently in the tool registry, permission grants, management lists and MCP tool lists; management lists show the authored name rather than the `decision____` wire prefix.
- Decision tools are visually distinguishable from system tools in every listing, permission grant, and MCP tool list via the reserved "decision" naming prefix; no other MCP server slug can use the "decision" namespace word.
- Saved decision tools appear in the tool registry when defining skills, alongside system tools, and are selectable exactly like system tools.
- Decision tools are grantable through roles and invocable by agents and SOPs under the existing permission model — no separate permission system.
- Decision tools are exposed as MCP tools and invocable by external MCP clients under the same permission model.
- Executing a decision tool returns structured typed answers per question — values, probability distributions, and confidence — in a single evaluation of all predefined questions.
- Confidence is exposed on every result, enabling threshold behaviour: act automatically, confirm, or escalate to a human, gated by the lowest-confidence answer.
- Creating, editing or deleting a decision tool marks the authored plans of every agent that reaches it out of date — through a skill binding, a role grant, or a SOP step — and editing an input data type does the same through the tools that consume it. Plans are never regenerated automatically, and a stale plan's optimized plan and compiled scripts are not served or advertised.
- Decision tool executions are logged and auditable like existing tool and skill executions, identifying the provider and model used.
- Two tenants can each define a decision tool with the same name; each tenant's skills, roles, and agents resolve only their own tenant's tool.

## Out of Scope
- Validating provider answers against the contract at execution time — the contract is descriptive, matching today's behaviour.
- Re-writing an author's questions when the input data type changes; the author is warned, not overridden.
- Automatic plan regeneration.
- Changing the decision execution protocol, provider abstraction, or guardrails.
- Adding new decision vendor integrations (covered by [Decision Model Providers](decision-model-providers.md))
- Automatic decomposition of complex judgments into question sets — authors define questions manually
- Fallback to text-generation models when a decision model is unavailable
- Real-time editing of questions during execution — question sets are fixed at definition time
- Cost analytics or billing dashboards for decision model usage
- Any change to [Skill Management](skill-management.md) — skill types, authoring, and behavior remain unchanged

## Dependencies & Constraints
- Requires at least one enabled model in the [Decision Model Providers](decision-model-providers.md) catalogue; provider availability and pricing are external to Parthenon.
- The answer contract depends on the authored questions; every existing decision tool must keep returning the same answers, and an existing output data type is only a legacy seed for the contract.
- Plan expiry relies on the existing plan-staleness mechanism: marking a plan out of date never regenerates it (see [Agent Plan Mode](agent-plan-mode.md)).
- Must follow the platform's [Secret Protection](secret-protection.md) guarantee; decision model credentials are protected at rest and never reach agents or end users.
- Must integrate with the existing system tool / permission / SOP model — no parallel permission system and no new invocation pathway.
- Tenant containment aligns with the platform's [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md) model: one session equals one tenant, and permission grants apply only within the session's tenant.
