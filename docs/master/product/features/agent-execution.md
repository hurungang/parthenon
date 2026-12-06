# Agent Execution Flow (Business Overview)

## Overview
Agent execution in Parthenon is governed by a secure, auditable, and policy-driven process with explicit service segregation. Agent Runtime is restricted to approved execution responsibilities, while sensitive identity handling and data-access governance remain centralized in the Control Center. Agents never receive or store identity tokens. Runtime access to internal business operations is controlled through a dedicated allowlist for runtime-essential paths, with deny-by-default behavior for all other internal control paths. This reduces privilege overlap and strengthens boundary assurance.

## Business Goals
- Provide a secure, auditable execution environment for AI agents in enterprise settings
- Enforce explicit service segregation between runtime execution and identity/credential management
- Prevent recursive or unbounded agent delegation through guardrail policies
- Give operators visibility into running agent activity and delegation on the Agent Runtime Monitor, and the ability to terminate execution trees
- Support human-in-the-loop intervention for decisions requiring operator judgment

## User Stories
- As a **platform operator**, I want to see all running agents and their delegation chains on the Agent Runtime Monitor map so that I can understand execution relationships at a glance.
- As a **security administrator**, I want agent identities and credentials to never be accessible to agent runtime code so that credential exposure risk is eliminated.
- As an **SOP author**, I want agents to be able to pause and request human input during execution so that critical decisions can be reviewed before proceeding.
- As an **operations lead**, I want to identify cycle, iteration, delegation, timeout, and token-policy outcomes quickly in session summaries so that I can triage incidents efficiently.
- As a **platform operator**, I want to see delegation status events (`delegating`, `waiting`, `delegation_resumed`) in the non-conversational agent execution log, so that I can follow the progress of automated workflows that involve agent-to-agent delegation in real time.
- As a **platform operator**, I want a paused execution log with an inline intervention popup when a delegated sub-agent requests human input, so that I can respond to approve, choose, or provide text without leaving the log view.
- As an **operator**, I want to terminate an entire execution tree (parent and all delegated children) from a single action so that I can stop problematic runs immediately.
- As a **platform administrator**, I want the Max Delegation Depth I configure to be the only depth limit that applies — for every agent type, with no hidden platform ceiling — so that delegation behaviour matches the policy I set.
- As an **SOP author**, I want delegated task agents to be able to hand work on when their configured limit allows it, so that multi-level automated workflows finish instead of stopping at an unexplained wall.

## Key Principles
- Agent runtime instances are authenticated using unique certificates
- Identity tokens are never distributed to agent runtimes
- All identity and authorization operations are managed centrally
- Runtime access is limited to caller-specific, business-essential internal control paths
- Non-allowlisted internal control paths are denied by default
- Every tool call is authorized before execution
- All actions are logged for compliance and audit

## Execution Guardrails and Cost Controls
- Each Agent Type follows a distinct guardrail policy profile for execution boundaries and cost controls
- Delegation chains are checked for direct and indirect recursion before and during execution
- Execution boundaries are enforced as one bounded policy that includes direct and delegated activity
- Delegation boundaries are enforced through per-Agent-Type depth and delegated-step limits
- The agent type's configured **Max Delegation Depth** is the sole delegation depth limit, for conversational and task agent types alike — the platform adds no hidden cap and never silently reduces a configured value
- Delegated task agents may delegate onward whenever their own configured limit allows, so multi-level automated workflows complete as designed; an attempt that would exceed the configured limit is blocked and recorded in the execution log, stating the limit that was reached
- Other delegation guardrails are unchanged and apply independently: cycle and dead-loop prevention, delegated-step budgets, iteration ceilings, timeouts, and token budgets
- Runtime boundaries are enforced through per-Agent-Type timeout policies
- Conversational sessions keep current-session token consumption continuously visible to users
- Conversational sessions are not hard-stopped solely by token-budget thresholds
- Non-conversational and automated runs keep token-budget enforcement where provider support exists
- When token-budget enforcement is unavailable, a defined fallback behavior is applied and surfaced to operators
- Guardrail outcomes are represented as policy-stop outcomes so operators can distinguish them from functional failures
- **Guardrail enforcement is applied consistently across direct and delegated execution paths** with no policy bypass between parent and child runs
- **The default enforcement mode for newly configured guardrails is `terminate`** unless an authorized operator explicitly selects a different posture
- **Observe-only guardrail limit events are surfaced as user-visible alerts** in frontend execution logs for the affected run
- **Agent execution is blocked when the requested model is disabled**, or when the model is under a disabled vendor, and the block is surfaced in execution logs with a clear operator-visible reason
- **Token pre-flight**: before any agent execution starts, all credentials the run will use — including those of associated subagents — are validated; expired credentials block the run with a clear message naming the identity/session to refresh, and the run proceeds only after refresh/re-auth (see [Token Expiry Alerting](token-expiry-alerting.md))

## Model-Usage Guardrails
- Model-usage guardrails are organised under a **vendor → model → guardrail hierarchy**: vendors group their models, and each model carries one to four guardrail records, one per period (hour, day, week, month)
- Operators configure only the periods they actually need — no forced four-period entry
- Each guardrail has its own enforcement posture (`terminate` or `observe-only`) and can be individually enabled, disabled, or removed
- An authorized operator can temporarily disable an individual model; while disabled, any agent execution that would use that model is blocked
- An authorized operator can temporarily disable an entire vendor; while disabled, every model under that vendor is treated as disabled
- When a vendor is disabled, the per-model disable affordances remain visible to show the cascade source
- Disabled-model and disabled-vendor block events appear in execution logs as user-visible operational signals distinct from standard execution failures
- A multi-vendor guardrail breach dominates other deny reasons in the execution log block reason

## Unified Tool Naming Convention

All tools available to agents — whether built-in platform tools or external MCP server tools — use a consistent naming scheme that separates the server namespace from the tool name. This convention ensures tool names are globally unique and routing is deterministic.

## Explicit Data Saving

The agent runtime captures one **final output** automatically when a session completes. For intermediate data that must be persisted before session end, the agent explicitly calls the `system____save_data` tool. Agents can call `save_data` zero or more times per session, while the final output is a single, session-completion artifact. If no `save_data` instruction is given, no intermediate data records are created. This design ensures that final outputs and intermediate saves are clearly distinguishable, and that every intermediate save is intentional and traceable to a specific SOP step.

## Universal Result Envelope

Every execution path returns one result shape — an **Agent Result Envelope** — carrying an execution status, a declared result type, a result payload, and contract metadata:

- The same envelope is produced by a model-driven (LLM) run, a fully-scripted run, a delegated step, a conversational turn, and a failed run. No result exists without a declared result type.
- Business fields appear only inside the payload; they never appear at the envelope's top level or mix with the platform's own runtime bookkeeping.
- A failed or terminated run returns the same shape with a failure status and a readable reason — no payload is invented, and no differently shaped error is produced.
- A failed conversational turn carries the envelope internally and in the logs only; the error surface the user sees in chat is unchanged.
- Typed results are validated against the agent type's output data type; text results are delivered as text (rendered as markdown where the surface renders markdown). One content type is used per result everywhere it appears — execution log, result repository, delegation hand-off, and third-party delivery.
- A delegated hand-off carries the delegated agent's declared result type, so the parent step (and optimization) can tell a parseable payload from free text.

## Input Contract Validation

When a non-conversational agent type has an assigned input data type, input is validated against it **before the run starts**:

- Invalid input is rejected with a message naming the offending field, and no execution is started.
- Agents with no input contract keep today's free-prompt input; an agent whose input is declared as free text requires that text and blocks an empty submission.
- The same input contract is applied to third-party submissions as to in-product launches.

## Typed Output Validation

When a non-conversational agent type declares a **typed** result type and is assigned an output data type from the [Agent Data Type Registry](./agent-data-types.md), the platform validates the agent's final output against that schema at execution completion:

- **Validation pass**: The typed result is saved to the result repository with a reference to the data type. The result is immediately queryable and rendered as a structured field-by-field view in the execution log.
- **Validation failure**: The execution still completes (it is not aborted), but a schema validation error is recorded. The raw, unvalidated output is saved alongside the error. The validation error is surfaced prominently in the execution log Result tab, and a fallback raw-output view is available.

Agents with a **text** result type — and conversational agents, which are always text — are not schema-validated; their results are delivered as text, as before.

The `save_data` tool (intermediate saves) is not subject to typed output validation — only the final session-completion output is validated against the data type schema.

## Execution Log Result Rendering

The execution log Result tab renders every result from its envelope and declared result type. For text results, where an agent may return content in any format:

- **HTML detection**: If the result content contains HTML tags, it renders directly as rich HTML — bypassing the markdown-to-HTML pipeline that previously corrupted pre-formatted HTML responses.
- **Markdown and plain-text fallback**: Content without HTML tags continues through the standard markdown rendering path unchanged.
- **Typed results unaffected**: Typed results follow the structured field-by-field layout derived from their data type and are not subject to HTML detection.
- **Maximize button**: Every rendered result area (for typed and text results alike) now includes a maximize button. Operators can expand any result into a full-content focus mode, showing only the rendered output at full viewport size — useful for reviewing large HTML reports, tables, or complex structured results. A close action restores the normal inline view.

## query_result System Tool

A new `system____query_result` tool enables agents to retrieve and reason across past typed agent outputs. This unlocks result-analysis workflows where an agent queries historical results, compares them, identifies trends, or generates summary reports — all within a single SOP.

- The tool accepts a **data type name** and optional filters (date range, specific field values).
- It returns a list of matching typed results conforming to the requested data type schema.
- If the data type name is invalid or does not exist, a descriptive error is returned to the agent.
- The tool follows the explicit-trigger pattern: it is available to all agents by default and must be referenced in SOP or agent instructions to be used.
- Access is scoped to results the agent is authorized to see, based on the agent's role and permissions.
- The tool is routed through the existing MCP tool flow and operates within the same service segregation boundaries.

## Human-in-the-Loop Intervention

Agents can pause execution and request human input during the observe-reason-act loop by calling the `system____human_intervene` tool. This supports three intervention types:

- **Approval**: Agent requests a yes/no decision. The tool returns `{"approved": true}` or `{"approved": false}` to the agent.
- **Choice**: Agent presents a list of selectable options. The tool returns the selected option string.
- **Text**: Agent prompts for free-form contextual input. The tool returns the operator's text.

When an agent calls `human_intervene`, the session transitions from `running` to `waiting_for_human` state. No further LLM or tool calls are made while waiting. An operator views and responds to the request through the Web UI, and the session automatically resumes with the response value injected as the tool's return value. If the session is terminated while waiting, all pending intervene requests are automatically cancelled.

### Durable Human-in-the-Loop Lifecycle

A pause for human input is durable, not tied to the server process that created it:

- An intervention awaiting human input survives a restart of any service in the path and can be answered later; answering it continues the work from the pause point rather than failing.
- A response can be delivered to a turn that was paused by a different instance, so scaling, failover, and routine deployment do not strand an operator's decision.
- A confirmed action is applied **exactly once**, even if the approval is delivered more than once (reconnect, repeated click, or an instance change mid-response); a denied or expired request applies nothing.
- What is shown as "waiting for your input" is always answerable. A turn that genuinely can no longer be resumed resolves to one clear, actionable terminal message (naming what happened and what to do next) instead of a misleading timeout, and its input is re-enabled.
- The visible vocabulary distinguishes **waiting for the user**, **resumed and continuing**, **resolved**, and **no longer resumable**, so an operator always knows whether their decision took effect.

### Confirm-Before-Write — Canonical Worked Example

The [MCP Demo App](mcp-demo-app.md) airline booking journey is the reference example of the confirm-before-write pattern in a real business flow: the agent presents a preview of the exact state-changing action (operation, subject, and a field-by-field table) and waits for approval before calling the tool. Rejecting the preview — or letting it expire — leaves the booking store untouched, which is verifiable by a follow-up read (the ticket simply does not exist). Approving performs the write once and the change is visible immediately. The same pattern governs the destructive cancel action, and the same preview-and-approve shape is used for every agent-driven management change.

### Approved Live Script Runs During Optimization

Optimization verifies scripts against recorded evidence by default. In the rare case where evidence cannot prove a script — or when the operator explicitly asks for a live check — a single approved live test may be run:

- The operator approves one end-to-end run of the specific script under test (approved by name and version, with an informational preview of the tool calls it will make); individual tool calls are not approved one at a time.
- The approved run executes as the agent's own operation, inside the agent's workspace, under the agent's identity and permissions — the same tenancy, permission, and safety rules that govern a normal run.
- Each run is attributed to the agent's identity together with the operator who approved it — never to a shared, privileged, or elevated identity.
- An approval is single-use: further live work needs a new request and a new approval, denial or expiry keeps the session replay-only, and a failed or refused run starts no further live work.
- Live script runs and their results are visible in the agent's history and clearly distinguishable from replay verification work.

### Intervention in Conversational Delegation

When a **delegated sub-agent** calls `human_intervene` during a conversational session, the intervention request is routed to the parent conversation's UI — not just to the operator dashboard. An intervention dialog (approval, choice, or text) appears inline in the chat at the point of delegation. The parent conversation pauses with a "Waiting for your input" indicator. The user responds in-place, and the response is injected into the sub-agent's execution. The conversation resumes automatically, and the response is recorded as a conversation turn. If multiple delegated sub-agents request intervention in parallel, requests are queued and presented sequentially — one intervention at a time — in the conversation UI.

### Intervention in Non-Conversational Delegation

When a **delegated sub-agent** calls `human_intervene` during a non-conversational (task) agent execution, the intervention request is surfaced as an inline popup in the parent agent's execution log view — not as a separate modal. The execution log pauses and displays the intervention type (approval, choice, or text) with context. The operator can respond directly from the log view. After responding, the log stream resumes automatically and the response is recorded as a timeline event. If the popup is dismissed or the operator navigates away, a persistent banner at the top of the execution log indicates the session is waiting for human input. On reconnect, pending interventions are re-surfaced automatically.

The Agent Runtime Monitor now surfaces intervention requests from both non-conversational standalone agents and delegated agents in conversational sessions, giving operators a single view of all pending human interventions regardless of execution context.

The `human_intervene` tool follows the same explicit-trigger pattern as `system____save_data` — it is available to all agents by default and must be referenced in SOP or agent instructions to be used.

## Runtime Control and Termination Governance
- The **Agent Runtime Monitor** surfaces all currently running agents, their delegation relationships, trigger sources, intervention state, and operator-controlled termination actions on a full-page interactive map
- The map arranges agents in a team-row layout whose columns represent delegation depth, showing a trigger-entity column (people and schedules with per-entity coloured lines), whole-chain focus on hover/click, and tool-call routes through the Communication Hub and its MCP servers, and keeps itself current through live server push updates (with automatic fallback to polling)
- **Any node awaiting human intervention is visible on the map by default and carries an alert icon**, regardless of its state; sleeping agents not awaiting intervention remain hidden by default
- Selecting an agent opens an inline detail bubble with a **terminate action**, guardrail usage against the agent's limits, a link to the execution log, and the agent's trigger source
- Authorized operators can **terminate any running or delegated node** from the map
- **Terminating a parent execution cascades** to all active delegated child executions it triggered
- Operator-initiated termination is recorded as a distinct `terminated` outcome in execution logs, distinct from `failed` (genuine agent or runtime error)
- Termination requests are routed from Control Center through the Communication Hub to Agent Runtime to preserve service segregation and certificate-based authentication boundaries
- If a user lacks required permission, termination controls are unavailable or rejected with a clear user-visible message

## Recursion and Dead-Loop Prevention
- Agent create, update, and run flows **validate recursive delegation risk** at entry points
- Recursion-prone agent delegation configurations are blocked before execution proceeds
- Dead-loop scenarios are prevented during run initiation when risk conditions are detected
- Recursion validation outcomes are reflected in execution logs
- Recursion and dead-loop prevention is **separate from delegation depth**: it governs the shape of the delegation graph, while depth is governed solely by each agent type's configured Max Delegation Depth

## Delegation Depth and Log Scoping

- Delegation depth is bounded solely by each agent type's configured Max Delegation Depth — the same rule for conversational and task agent types, and for agents at any level of a chain.
- An agent's execution log shows that agent's own execution plus the lifecycle events of its **direct** delegations only. Activity of its sub-agents' sub-agents is never folded into the parent log.
- Operators reach deeper activity by drilling into the delegated agent's own execution log, from which that agent's own sub-delegation events — the delegation it made, its progress, and its outcome — are visible. No new navigation model is introduced.
- The current and maximum depth shown in an execution log reflect the agent type's configured maximum, not a fixed platform value, so configuration and observed behaviour cannot disagree.
- A depth block is reported as policy enforcement against the configured limit, not as a functional failure.

## Optimized Plan Execution Preference & Fallback

When an agent type has a verified, up-to-date **optimized implementation plan** (model-authored workflow composition, see [Sandboxed Scripting & Model-Authored Composition](sandboxed-scripting.md)), execution prefers it:

- A **fully-scripted** composition completes with zero model calls.
- Otherwise, the composition's scripts are exposed to the model as invocable tools and the model orchestrates them.
- An absent, stale (e.g., base plan regenerated), retired, or failed optimized plan — or the failure of any script — falls back **unconditionally** to the base plan's model-driven path, with the reason recorded. A run never fails solely because a script or the optimized plan failed.
- When a fallback is attributable to the optimized plan itself (a later execution had to abandon it), the plan is marked **requires a fix** and feedback describing the failure is recorded automatically, so a known-bad plan is neither re-served silently nor lost. The operator is alerted the next time they open the agent and can re-optimize with the prior plan plus that feedback as context.
- This preference is fixed platform behaviour; no execution-mode configuration is required from users. Optimization is triggered separately (see [Sandboxed Scripting & Model-Authored Composition](sandboxed-scripting.md)); running an agent never performs optimization.

## User Impact
- Security administrators can verify and revoke agent instances
- Platform operators do not manage or distribute identity tokens
- Compliance officers can verify evidence of both permitted and blocked access outcomes
- SOP authors control when and what results are saved by including explicit save instructions, and can instruct agents to request human input using `human_intervene`
- Operators can review and respond to agent-initiated intervene requests (approval, choice, or text) from the Web UI
- Tool naming is predictable and consistent across all agent interactions
- Operations leads can identify cycle, iteration, delegation, timeout, and token-policy outcomes quickly in session summaries
- Operations leads can see live execution activity and delegation on the Agent Runtime Monitor and stop problematic execution trees quickly, including all active child delegations
- Administrators see the delegation limit they configured honoured exactly, and operators see that same limit reflected in execution logs
- Compliance owners can verify evidence of observe-only guardrail alerts and disabled-model / disabled-vendor block events

## Acceptance Criteria
- Delegation cycle checks prevent direct and indirect recursion and provide a clear stop reason
- Maximum iteration policy includes both direct and delegated activity in one bounded ceiling
- The agent type's configured delegation depth and delegated-step limits end sessions with clear guardrail outcomes when breached, and a depth block states the configured limit that was reached
- Timeout policy ends overrun sessions with clear status and reason
- Conversational session views continuously show current-session token usage
- Conversational sessions continue when only token budget thresholds are reached, while other guardrails remain active
- Non-conversational and automated runs enforce token budgets when supported
- Unsupported token-budget enforcement follows a transparent fallback while other guardrails stay active
- Session summaries and monitoring views clearly distinguish guardrail-policy stops from functional failures
- **Guardrail enforcement is applied consistently for agent execution and delegation paths, with no policy bypass between parent and child runs**
- **The default enforcement mode for newly configured guardrails is terminate unless an authorized operator explicitly selects a different posture**
- **When guardrail limits are reached in observe-only mode, a clear alert is visible in user-facing execution logs for the affected run**
- **Agent execution is blocked when the requested model is disabled or when the model is under a disabled vendor, and the block is surfaced in execution logs**
- **Agent execution is blocked before start when any required credential (including a subagent's) is expired, with a clear message identifying the affected identity/session; users never discover a credential failure for the first time at execution time**
- Delegated sub-agent intervention requests in conversational sessions are routed to the parent conversation and surfaced as inline intervention dialogs in the conversation UI
- Parallel intervention requests from multiple delegated sub-agents are queued and presented sequentially in the conversation — one at a time
- The Agent Runtime Monitor surfaces intervention requests from conversational delegated agents alongside those from standalone non-conversational agents, with any node awaiting human intervention visible on the map by default carrying an alert icon
- A pending intervention survives a restart of any service in the path and remains answerable; answering it continues the work from the pause point rather than reporting a timeout
- A confirmation answered on an instance other than the one that paused the turn is accepted there, and the operator still sees one coherent conversation
- A confirmed action is applied exactly once even when the approval is delivered more than once; a denied or expired confirmation applies nothing
- A turn that genuinely cannot be resumed ends with one clear, actionable message, input is re-enabled, and the outstanding confirmation is no longer offered as actionable
- The conversation distinguishes waiting for the user, resumed and continuing, resolved, and no longer resumable
- An operator-approved live optimization script run executes once as the agent's own operation and is attributed to the agent together with the approving operator
- A fallback attributable to the optimized plan marks the plan as requiring a fix and records feedback automatically, and execution continues on the model-driven path
- When a non-conversational agent initiates delegation, the execution log displays a `delegating to <agent_type>` event in real time
- While the non-conversational agent is waiting for a delegated sub-agent to complete, the execution log displays a `waiting` status with a visible indicator
- When the delegated sub-agent completes and the parent agent resumes, the execution log displays a `delegation_resumed` event
- All delegation status events appear in the execution log without requiring manual page refresh
- Sub-agent intervention requests in non-conversational execution surface as inline popups in the log view with full context
- Delegation depth is bounded solely by each agent type's configured Max Delegation Depth, for conversational and task agent types alike, with no platform-imposed cap; a delegated task agent may delegate onward while it remains within its configured limit
- Blocked delegation attempts at the configured depth limit produce clear outcome messages naming the configured limit, and are recorded as policy enforcement rather than functional failure
- Delegation exit conditions (success, timeout, failure, termination) appear as distinct statuses in execution logs
- An agent's execution log contains only that agent's own execution and the lifecycle events of its direct delegations; no sub-agent's sub-delegation activity is folded into a parent log, and drilling into a delegated agent's log reveals that agent's own sub-delegation events
- Opening a delegated agent's log leaves the parent log unchanged, and returning to the parent log shows it intact
- The maximum delegation depth displayed in an execution log matches the agent type's configured maximum, so two agent types configured with different maximums display different maximums
- Every execution path — model-driven, fully-scripted, delegated, conversational, and failed — returns the same result shape: an execution status, a declared result type, a payload, and contract metadata; a failed run returns that shape with a failure reason and no invented payload
- A result uses one content type everywhere it appears, and its declared result type is visible wherever the result is shown
- **When a non-conversational agent with a typed result type and an assigned output data type completes, its final output is validated against the data type schema**
- **Input to an agent with an input data type is validated before the run starts; invalid input names the offending field and no execution is started**
- **On validation success, the typed result is saved with its data type reference and is queryable**
- **On validation failure, the execution completes and the validation error is recorded; raw output is preserved as fallback**
- **The `query_result` tool is available to all agents by default and returns typed results filtered by data type name and optional criteria**
- **`query_result` returns a descriptive error when called with an invalid data type name**
- **`query_result` access is scoped to results the agent is authorized to retrieve based on its role and permissions**

## Out of Scope
- Technical implementation details, code, or architecture diagrams
- Legacy agent execution models without certificate-based security
- Recursive or chain-wide log aggregation — no nested/expandable multi-agent log, no merged log, no chain-wide search — and no new delegation-chain visualisation in the execution log (the existing delegation entry and drill-in are reused)
- Automatic or model-driven decisions about how deep an agent should delegate; depth remains an operator policy
- Retroactive changes to previously recorded executions or their logs

## Dependencies & Constraints
- Requires Control Center for certificate management and audit logging
- The per-Agent-Type Max Delegation Depth guardrail is the single source of truth for delegation depth; nothing else may impose a shallower limit, and agent types that never configured a depth keep their existing default
- Delegation depth is applied alongside the other execution guardrails and must never weaken them or blur the distinction between a policy stop and a failure
- An agent's execution history is reviewed one agent at a time by design; this single-level log scope is a product guarantee, not a limitation
- Relies on OIDC-compliant identity provider
- Requires approved service-boundary policies and runtime allowlist governance
- All changes must comply with Parthenon's security and audit conventions
- Must comply with service segregation rules: execution remains in Agent Runtime; governance and control remain in Control Center boundaries
- Must preserve secure handling of sensitive credentials and identity material; no expansion of agent access to sensitive data
- Depends on trustworthy model-usage measurement and period rollup data so hourly, daily, weekly, and monthly posture can be shown accurately
- Depends on a vendor and model catalogue that the new hierarchy can be built on top of, so that vendor enable/disable and model selection have a stable source of truth
- Depends on reliable runtime state and delegation relationship signals to render the Agent Runtime Monitor map accurately
- Depends on permission enforcement so only authorized users can configure guardrails, disable vendors or models, and terminate executions
- Constrained by enterprise auditability requirements: guardrail alerts, model-usage posture changes, vendor/model disable changes, and termination actions must be visible in operational logs

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), execution sessions and logs are tenant-owned, submission is gated by the tenant's monthly execution quota (per calendar month, reset monthly), and every execution is attributed to the tenant for quota counting. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
