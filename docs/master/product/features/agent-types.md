# Agent Types

## Overview
Agent Types define how organizations standardize agent behavior, governance, and accountability across different business use cases. Each Agent Type carries its own execution guardrail profile so teams can apply predictable limits, reduce runaway execution risk, and maintain cost-aware operations.

## Who Uses It
- Platform Administrators: Configure and govern Agent Type policies
- AI Operations Leads: Monitor policy outcomes and operational reliability
- Business Process Owners: Ensure automation behaves predictably for each use case

## What It Does
- Defines distinct execution policy boundaries per Agent Type
- Applies cycle prevention for delegated execution chains
- Applies bounded execution policy for iteration, delegation, and timeout controls
- Applies **Max Delegation Depth** as the sole delegation depth limit for every agent type — conversational and task alike — never silently reducing a configured value; any non-negative depth is accepted (no platform ceiling), while the setting's location and default are unchanged
- Supports token-budget policy behavior for supported non-conversational and automated runs
- Supports clear visibility of guardrail usage and policy outcomes in execution summaries
- Validates SOP/delegation configuration for **recursive delegation risk** at create and update entry points, blocking recursion-prone submissions
- Validates **recursion/dead-loop risk** at run initiation and prevents execution when risk conditions are detected
- The model picker in the Agent Type form is sourced from the centrally managed [Model Configurations](./model-configurations.md) catalogue and grows automatically as new providers and models are configured
- The agent type's **declared result type** is an explicit setting for non-conversational agent types — **typed** (validated against an assigned data type) or **text** — rather than something inferred from whichever setting happens to win. It is enforced at execution and shapes the guidance the agent receives; legacy `auto`, `markdown`, and `json` values remain readable and are presented as text (text results still render as markdown), while new and edited configurations choose an explicit value
- Conversational agent types expose no result-type or data-type selector: every conversational turn is declared text automatically (rendered as markdown), and a typed contract cannot be attached to a conversational agent
- Supports binding multiple SOPs and skills to an Agent Type as an ordered list of entries, where each entry references either an SOP or a skill; bindings define the curated capability set used for system instruction generation and Agent Plan Mode
- A [decision tool](decision-tools.md) reached through a skill, a role grant, or a SOP step appears in the authored plan and the topology as `decision____<name>` with its generated description, so the judgments an agent depends on are visible in its composition
- An edit to anything a plan was authored from — the agent type's own configuration, its role, its binding list, or a bound skill, SOP, data type, or decision tool — marks the authored plan out of date; plans are never regenerated automatically, and a stale plan's optimized form and compiled scripts are not served (see [Agent Plan Mode](agent-plan-mode.md) and [Decision Tools](decision-tools.md))
- A registered [data type](./agent-data-types.md) is the single contract unit for both input and output on non-conversational agent types: the same registry entry may be assigned as the **input contract**, the **output contract**, or both. "Typed" requires a data type and a data type may only be attached to a typed result; either state cannot be saved. Assigning an input data type makes structured input mandatory for that agent, and conversational agent types carry no contracts at all
- A non-conversational agent's input mode is explicit: **none** (the operator supplies the task as a prompt), **typed** (structured input described by an assigned data type), or **text** (free-form input described by a required input description that labels the launch form). Conversational agent types use the chat input instead
- The agent type details dialog preview shows the unified agent topology view — the same presentation used in the agent management panel — for ALL agent types (both typed and conversational). There is no separate or divergent preview topology diagram; users see one identical composition graph in both locations, including zoom in/out. Text size is capped, so zooming and fullscreen reveal more topology content rather than magnifying text, and contract slots display the same editor-dialog labels (input: none or conversation; output: the declared result type) instead of empty placeholders
- Agent types provided by the platform (such as the [Control Center Assistant](control-center-assistant.md)) are marked as system-provided and are protected from user editing and deletion, mirroring system-provided skills and roles
- An agent type is only considered complete and functional when it has a working model and either an identity or a role, in addition to its capability bindings; the Agent Types area and conversational creation both follow this expectation
- Every part of an agent type's configuration that the forms support — role assignment, identity, input contract, declared result type, output data type, system instruction, guardrails, and SOP/skill bindings — can also be created and updated through conversation with the [Control Center Assistant](control-center-assistant.md), at the same parity and under the same approval and permission rules
- The agent type's configured model is for **execution only**. Plan authoring and optimization are driven by the workspace's approved authoring (optimizer) model, so a small runtime model never limits plan quality (see [Agent Plan Mode](agent-plan-mode.md))
- Conversational agent types have no implementation-plan generation and no one-shot Optimize action; their only plan/optimization path is the interactive optimization conversation (see [Sandboxed Scripting & Model-Authored Composition](sandboxed-scripting.md))
- The optimization conversation is a distinct conversation channel on an existing agent type: it creates or alters no agent type, role, identity, or permission, and the agent's business behaviour outside it is unchanged

## Third-Party Exposure via Clients
- An agent type may be exposed to third parties through one or more [clients](third-party-agent-integration.md) (one-to-many); each client is bound to exactly one agent type
- The type's input/output shape selects the integration surface: conversational types power the embeddable white-label chat widget, typed types power the request/response flow
- Exposure changes nothing about the type's own identity, role, or execution behavior — the type always runs with its configured identity and role

## Completeness Expectations

- A saved agent type is expected to be **runnable**: a working model plus either an assigned identity or role, plus at least one bound SOP or skill
- When an agent type is created conversationally through the [Control Center Assistant](control-center-assistant.md), the preview must show model, identity or role, bound skills/SOPs, and access grants before anything is saved, so an incomplete "shell" is never created
- Access for a role-based agent type is granted at role level; a platform-provided agent type without a role (such as the assistant) relies on its direct capability bindings — access is always granted at the level the configuration consumes it
- Referenced items must exist first (skills before roles that grant them, roles before identities are assigned) — the ordering is derived from the dependencies, not a fixed script

## SOP & Skill Binding
- Agent Types store an ordered list of binding entries, each referencing either an SOP or a skill
- Bindings must reference SOPs and skills that are accessible through the agent's assigned role; invalid bindings are rejected with clear error messages
- The binding order is context for AI-generated system instructions and Agent Plan Mode — not an execution sequence
- The binding list replaces the legacy single-primary-SOP field; existing entries are migrated automatically
- System instruction generation and Agent Plan Mode use only the explicitly bound SOPs and skills; if no bindings are defined, they fall back to all role-assigned items (current behaviour)

### Binding Validation & Enforcement
- **Backend validation on every save**: Every agent type create or update calls `validate_bindings()` which checks each SOP and skill binding against the assigned role's granted permissions. Invalid references are rejected with per-entry error messages. Duplicate bindings are also rejected. Bindings cannot be set without an assigned role
- **At-least-one requirement**: Agent types must specify at least one SOP or Skill binding — save is blocked with a clear error when both lists are empty
- **Frontend orphan detection**: When the selected role changes and previously bound SOPs/skills are no longer accessible, the form displays a warning banner listing orphaned items with a "Remove All" button. Each orphaned row gets a warning border. This is advisory — the server enforces the check on save
- **Save button disabled**: The save button is disabled when no bindings exist, preventing submission of an invalid configuration
- **Role-scoped add dropdown**: The add-binding dropdown only shows SOPs/skills that are accessible through the currently selected role. Already-bound items are hidden from the picker. The add button is disabled when no role is selected
- **Empty state hint**: When no bindings are defined, italic hint text shows "At least one SOP or Skill binding is required"

## Recursion and Dead-Loop Prevention
- Agent Type create and update flows **validate recursive delegation risk** in SOP and delegation configuration
- Recursion-prone configurations are **blocked before submission** with a clear user-visible error
- Run initiation **validates recursion/dead-loop risk** and prevents execution when risk conditions are detected
- Validation outcomes are reflected in execution logs and configuration error messages

## Acceptance Criteria
- Each Agent Type has a distinct guardrail profile
- Delegation cycle prevention applies to direct and indirect recursion paths
- Iteration, delegation boundary, and timeout policies are enforced per Agent Type
- **Max Delegation Depth is the only delegation depth limit, applies to conversational and task agent types alike, is honoured exactly as configured, and accepts any non-negative value with no platform upper bound**
- Conversational runs keep current-session token usage visible
- Conversational runs are not hard-stopped solely by token budget thresholds
- Non-conversational and automated runs enforce token budgets when supported, with transparent fallback when unsupported
- **Recursive delegation risk is validated during agent create and update, and invalid submissions are blocked**
- **Recursion/dead-loop risk is validated during run initiation, and execution is prevented when risk conditions are detected**
- **Agent Types support binding multiple SOPs and skills in an ordered list**
- **Bound SOPs and skills must be accessible through the agent's assigned role; invalid bindings are rejected with 422 and per-entry error messages**
- **At-least-one binding is enforced — save blocked with 400 when both lists are empty**
- **Orphan detection warns when role swap leaves stale bindings; "Remove All" button clears them**
- **Add-binding picker is role-scoped — only shows role-accessible SOPs/skills**
- **Save button is disabled when no bindings are defined**
- **System instruction generator and Agent Plan Mode use only explicitly bound SOPs and skills**
- **Decision tools an agent reaches through a skill, a role grant, or a SOP step appear in its authored plan and topology as `decision____<name>` with their generated description**
- **A change to any input a plan was authored from — including a decision tool's creation, edit or deletion, or an edit to a data type a decision tool consumes — marks the plan out of date without regenerating it, and the stale plan's optimized plan and compiled scripts are not served**
- **Binding list is visible and editable in the Agent Type editor UI**
- **Non-conversational agent types can be assigned an input data type, an output data type, or both, chosen from the Agent Data Type Registry**
- **Conversational agent types show no result-type or data-type field and are always declared text**
- **A non-conversational agent type has an explicit declared result type of typed or text; typed cannot be saved without a data type, and a data type cannot be attached to a text result — the user is told which field must change**
- **When a typed result has a data type, the agent type's result badge in list views shows the data type name**
- **Assigning an input data type makes structured input mandatory for that agent; agents without one keep free-prompt input**
- **A task agent's input mode is explicit — none, typed, or text; choosing text requires an input description that labels the launch form, and an empty submission is blocked**
- **Improving a data type is reflected everywhere it is used — the agent type dialog, structured input entry, decision tools, and result rendering — without re-entering the definition**
- **Legacy `auto`, `markdown`, and `json` values remain readable and are presented as text; a legacy value is never reclassified as typed and nothing stored is rewritten**
- **The agent type details dialog preview displays the unified agent topology view, identical to the management panel topology, for all agent types (typed and conversational)**
- **Zoom in and out is available in the details dialog preview topology and behaves the same as in the management panel**
- **Contract slots in the topology show the editor-dialog labels (input none/conversation; output the declared result type) rather than empty placeholders**
- **No separate preview-specific topology diagram appears anywhere in the UI — the preview shows the unified view only**
- **System-provided agent types are visibly marked and their edit/delete controls are unavailable**
- **An agent type is only presented as complete when it has a working model and either an identity or a role plus its bindings; incomplete agent types are not created conversationally**
- **Conversational creation of an agent type shows model, identity or role, bindings, and grants in the confirmation preview before saving**
- **Role assignment, identity, input/output definitions, output data type, system instruction, guardrails, and bindings can each be changed through conversation at the same parity as the edit form, with the change applied only after approval**
- **The agent type's model governs execution only; plan authoring and optimization use the workspace authoring model**
- **Conversational agent types expose no plan generation and no one-shot Optimize action, only the optimization conversation**
- **Optimization mode on an agent type creates or alters no agent type, role, identity, or permission, and leaves business behaviour outside the conversation unchanged**
- **Capability grants are applied at the level the agent type consumes them: role grants for role-based agent types, direct bindings for platform-provided agent types without a role**

## Out of Scope
- Technical implementation design or service internals
- Provider-specific model optimization strategy
- Result types beyond the explicit text/typed choice, and any extra result-type vocabulary in selectors or badges
- Arbitrary or deeply nested contract structures beyond one child data type level

## Dependencies & Constraints
- Requires consistent policy governance in Control Center
- Depends on clear policy-outcome visibility in execution and monitoring views
- Must align with enterprise segregation and audit requirements
- Recursion validation depends on a stable SOP and delegation step graph; configuration changes that would create cycles must be rejected at create/update and again at run initiation
- SOP/skill binding validation depends on accurate role-permission resolution
- Binding UI must be keyboard-accessible and internationalised
- The output data type selector depends on the [Agent Data Type Registry](./agent-data-types.md); data types must exist before they can be assigned to agent types
- The input and output contracts share the registry's definition model, including one level of child data type references and list fields
- Only non-conversational agent types support input and output contracts; conversational types are excluded by design
- Legacy result-type values must remain readable, so history is never rewritten or retroactively revalidated

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), agent types and their guardrail profiles are tenant-owned, and creating agent types is gated by the tenant's tier quota (maximum agent types). With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
