# Control Center

## Overview
Control Center is the governance center for policy-driven operation of Parthenon. It provides administrators with a consistent place to manage agent policy controls, including a **vendor → model → guardrail hierarchy** for model-usage guardrails, per-Agent-Type guardrail profiles that keep execution behavior predictable, auditable, and aligned with enterprise risk and cost expectations, and the **Agent Runtime Monitor** — a live, interactive map that surfaces execution state, delegation relationships, trigger sources, and operator-controlled termination and intervention actions.

## Who Uses It
- Platform Administrators: Define and maintain governance policies for agent execution behavior
- AI Operations Leads: Review policy outcomes, monitor live agent activity on the Agent Runtime Monitor, and tune limits for reliability and predictable operations
- Security and Compliance Owners: Verify that policy boundaries are enforced and auditable, and that high-risk recursion and uncontrolled delegation are prevented
- FinOps or Platform Governance Leads: Manage model consumption across vendors and disable expensive or risky models without touching others

## What It Does
- Presents a distinct guardrail profile for every Agent Type
- Allows authorized administrators to edit and save guardrail profiles by Agent Type
- Organises model-usage guardrails under a **vendor → model → guardrail hierarchy**, replacing the previous flat per-model configuration
- Allows per-vendor model selection: under a vendor, operators can see and select which of the vendor's models are allowed to be used
- Allows per-model temporary disable: while a model is disabled, any agent execution that would use that model is blocked, and the block is surfaced in execution logs
- Allows per-vendor temporary disable: while a vendor is disabled, every model under that vendor is treated as disabled; the per-model disable affordances remain visible to show the cascade source
- Allows per-guardrail enforcement posture (terminate or observe-only) and individual enable, disable, and remove controls on each guardrail
- Presents vendors as a list, each vendor expanding to its models, and each model expanding to its guardrails — a navigable three-level hierarchy
- Governs execution boundaries, including iteration ceilings, delegation boundaries, and timeout limits
- Governs token-budget policy behavior for supported non-conversational and automated runs
- Presents token-budget values in k-token units, with 1000k as the default presentation value
- Keeps the guardrail editor compact by default for efficient policy administration
- Reflects saved guardrail values in policy views used for governance and oversight
- Provides system-level configuration for the **Plan & Workflow Authoring Model** — one approved model per workspace used for AI-assisted Skill and SOP workflow drafting and preview, implementation-plan generation, and optimization-plan generation
- Uses centrally managed model options so authoring-model governance aligns with enterprise model policy, recommends a higher-end model (advisory, never blocking), states that the choice applies to the current workspace only, and shows a visible reminder while nothing is configured
- Provides a per-workspace **optimizer model** choice for optimization, which falls back to the workspace's plan-authoring model when unset and is never derived from an agent's runtime model
- Offers a **Manage model configurations** action in any System Config model section whose catalogue is empty, so an operator with no available model is taken to the workspace's model catalogue instead of a dead end
- Provides the **Agent Runtime Monitor** — a full-page interactive map of the running agent population showing all currently running agents and their delegated children, each with configured model-usage limits, current usage posture (within limit, approaching limit, breached), and execution guardrail status; the map auto-fits on load, arranges agents in a team-row layout by delegation depth, and stays current through live server push updates (with automatic fallback to polling)
- Provides **node-level termination** from the map for authorized users, with **cascade termination** of delegated children when a parent is terminated
- Provides **disabled-vendor** and **disabled-model** block surfaces in the operator UI, with the cascade source clearly visible
- Provides the embedded **[Control Center Assistant](control-center-assistant.md)** — a launcher in the Control Center shell opens a conversational assistant that performs workspace administration on the signed-in user's behalf, within that user's own permission scope, at full parity with the management forms (every create/read/update the forms support) across the Agents, Integrations, System and Tenant Admin surfaces, with a preview-and-approve step before any change, no deletion capability, no reach into the platform console, and no credential value ever placed in a conversation
- Answers read-only operational questions — workspace health indicators, recent executions and sessions, and notification delivery outcomes — with the same facts and permission behaviour as the corresponding screens, changing nothing
- Supervises each conversational turn as a durable unit of work: progress is tracked from a persisted authoritative activity state, the turn survives the serving process (so approvals and pending work continue after a restart or on another instance), and its protections — bounded per-call timeouts, a whole-turn watchdog, and the agent type's step budget — remain in force with clear terminal outcomes instead of an eternal spinner
- Exposes the assistant's management operations through internal Control Center operations that accept the **same field set as the corresponding UI forms** (create, read, and update), so an approved conversational change matches a UI-driven change exactly; identifiers that the UI fixes after creation stay fixed, credentials are never echoed, and deletion is not exposed
- Lets workspace-level system configuration — including the model choices that govern authoring, optimization and the assistant itself — be adjusted conversationally under the same preview-and-approve step, with no privilege beyond what the signed-in user holds
- Presents the assistant's management capability in MCP Hub as a protected, **system-managed** Control Center integration, visible and usable only by holders of the Control Center integration permission, and not editable, deletable, syncable, or session-bindable by anyone
- Allows per-workspace selection of the approved model that powers the assistant, with clear guidance (and disabled input) when no model is selected; the launch entry is model-aware, sending the user to System Config when no assistant model is configured instead of opening a chat

## Key Concepts
- **Per-Agent-Type Guardrail Profile**: A policy profile tied to one Agent Type for consistent execution governance
- **Vendor → Model → Guardrail Hierarchy**: A three-level model-usage governance structure where vendors group their models, and each model carries one to four guardrail records, one per period (hour, day, week, month)
- **Per-Period Guardrail**: A single guardrail scoped to one of the supported time periods (hour, day, week, or month). A model may have one to four such guardrails; operators configure only the periods they actually need
- **Enforcement Posture**: Each guardrail is either `terminate` (stops execution when the limit is breached) or `observe-only` (records the breach without stopping). New guardrails default to `terminate`
- **Per-Vendor Model Selection**: The set of a vendor's models that are allowed to be used by agents. Models not in the selection are treated as disabled
- **Per-Model Disable**: A temporary disable flag on a model that blocks any agent execution that would use that model
- **Per-Vendor Disable**: A temporary disable flag on a vendor that cascades to every model under it. The per-model disable affordances remain visible to show the cascade source
- **Usage Posture**: The current state of a model's usage against its configured guardrail limits — `within limit`, `approaching limit`, or `breached`
- **Agent Runtime Monitor**: A full-page, interactive, map-style canvas that auto-fits the running agent population and arranges agents in a team-row layout whose columns represent delegation depth. It is a read-only operator view of all currently running agents, their delegation relationships, and operator-controlled termination and intervention actions. It adds a trigger-entity column (people and schedules, connected by per-entity coloured lines), whole-chain focus on hover/click of any entity, dismissible detail bubbles for agents and trigger entities, intervention alerts on any awaiting node, the Communication Hub as a full-height fixture with tool-call routes through its MCP servers, live self-updating behaviour (server push channel with automatic fallback to polling), and a filter popover with a recent-completed window and legend recovery
- **Cascade Termination**: Terminating a parent execution that also stops all active delegated child executions it triggered
- **Execution Boundaries**: Policy limits that bound run behavior to approved operational ranges
- **Delegation Boundaries**: Policy limits that bound delegation depth and delegated-step volume
- **Conversational Policy Behavior**: Continuous token usage visibility while preserving conversation continuity unless other guardrails require a stop
- **Policy Outcome Transparency**: Clear representation of guardrail outcomes for triage and governance reporting
- **Workflow Generation Model Policy**: The workspace's single approved authoring model — chosen from the workspace's enabled model catalogue — used for AI-assisted Skill and SOP workflow drafting and preview, implementation-plan generation, and optimization-plan generation. Setting it governs all subsequent authoring in that workspace; a disabled or removed choice puts authoring and optimization into a not-configured state rather than substituting another model
- **Optimizer Model**: A per-workspace choice of which approved model powers optimization. When unset, optimization uses the workspace's plan-authoring model; it is never taken from an agent's runtime model unless explicitly chosen for optimization
- **Control Center Assistant**: A built-in, system-provided conversational assistant in the Control Center that performs workspace administration as the signed-in user — never above their permissions, never destructive, never outside the user's own workspace, and never disclosing a secret. It always shows a field-by-field preview and requires approval before writing
- **Control Center Integration Entity**: The assistant's management capability exposed as a protected, platform-provisioned integration in MCP Hub. Visibility is permission-gated; the entity itself is immutable and sessionless (access flows through role and skill grants)
- **Assistant Model Selection**: A per-workspace choice from the approved model catalogue determining which model powers the assistant

## Acceptance Criteria
- A distinct guardrail profile is visible for each Agent Type
- Authorized administrators can edit and save each Agent Type guardrail profile
- Saved guardrail values are reflected in subsequent policy views
- Token-budget values are displayed in k-token units with 1000k as the default presentation value
- Guardrail editing remains compact by default and supports efficient policy review across many Agent Types
- After closing create/edit/delete or guardrail dialogs, parent tables refresh automatically to show updated data without manual page reload
- Governance views clearly distinguish guardrail policy outcomes from functional execution failures
- Authorized administrators can select the plan & workflow authoring model from system configuration, and the choice is scoped to the current workspace
- The authoring model choice applies to Skill/SOP workflow drafting, implementation-plan generation, and optimization-plan generation — one setting, with no second setting to keep in sync
- The configuration surface explains what the authoring model is used for, recommends choosing a larger/higher-end model, and never blocks an administrator from choosing a smaller enabled model
- Workflow-generation model choices align with the centrally managed model configuration catalog, and only models enabled in the workspace can be chosen
- If no authoring model is configured, a visible reminder prompts configuration and AI-assisted generation and preview actions show a clear user-facing error instead of silently using a fallback; when the configured model is later disabled or removed, the same not-configured / re-select state applies
- An authorized administrator can choose a per-workspace optimizer model from the workspace's enabled catalogue; when unset, optimization uses the plan-authoring model, and the surface states this fallback
- When no usable optimizer model exists, optimization does not start, the reason is shown at the point of use, and the path to configure one is offered — no unapproved model is substituted
- Model-usage guardrails are managed under a vendor → model → guardrail hierarchy: vendors are listed, each vendor expands to show its models, and each model expands to show its guardrails
- For each vendor, operators can see and select which of that vendor's models are allowed to be used
- For each model, operators can configure between one and four guardrails, one per period (hour, day, week, month), and may save the model with only the periods they actually want — no forced four-period entry
- Each guardrail has its own enforcement posture (terminate or observe-only) and can be individually enabled, disabled, or removed by an authorized operator
- An authorized operator can temporarily disable an individual model; while disabled, any agent execution that would use that model is blocked and the block is visible in execution logs
- An authorized operator can temporarily disable an entire vendor; while disabled, every model under that vendor is treated as disabled and blocked from agent execution
- When a vendor is disabled, the per-model disable affordances remain visible so operators can see the cascade source, not a hidden state
- When a model is under a disabled vendor, attempts to use it surface a clear operator-visible reason that points to the disabled vendor as the root cause
- The runtime or dashboard experience shows the configured model-level usage limits together with current model usage posture in a way operators can interpret without leaving the monitoring workflow, including whether each period is within limit, approaching limit, or breached
- Operators can view a consolidated live map of all currently running agents and associated delegated agents
- The Agent Runtime Monitor displays all running agents and their delegation relationships on an interactive, auto-fitting map, arranged in a team-row layout by delegation depth, and keeps itself current through live server push updates (with automatic fallback to polling) — executions starting, changing state, or finishing appear within about a second or two
- The map supports zoom in/out, drag-to-pan, and fullscreen; the grid-dot background covers the entire visible canvas at all times, and the initial view on first load fits the entire running population even when it is large
- The Agent Runtime Monitor shows a trigger-entity column (every person and schedule that triggered executions, each connected by per-entity coloured lines), schedule-creator attribution (never the schedule name in place of a human), whole-chain focus on hover/click of any entity, dismissible detail bubbles for agents and trigger entities, intervention alerts on any node awaiting human intervention, tool-call routes through the Communication Hub and its MCP servers, and a filter popover with a recent-completed window whose controls remain usable even when the filter hides every entity
- The runtime or dashboard experience shows both execution guardrails and model-usage guardrails together so operators can assess runtime risk and consumption risk in one place
- Authorized users can select any running or delegated node on the Agent Runtime Monitor and request termination from the map
- Terminating a parent execution also terminates all active delegated child executions it triggered
- If a user lacks required permission, termination controls are unavailable or rejected with a clear user-visible message
- Guardrail, termination, and disable-state outcomes (including model-disabled and vendor-disabled blocks) are reflected in execution logs so operators can distinguish policy events from functional failures
- Disabled vendors and disabled models block agent execution before any LLM call, and the block is surfaced in execution logs with a clear operator-visible reason
- An assistant launcher is available in the Control Center to signed-in users and opens a conversational assistant that is clearly marked as system-provided
- The assistant performs create, update, and read actions across the Agents, Integrations, System and Tenant Admin surfaces of the user's own workspace, at full parity with the management forms for every resource family it manages; deletion, the platform console and cross-workspace requests are declined with clear messages
- Workspace-level system configuration can be changed conversationally only through the standard preview and approval step, and only by a user who already holds the permission to change it
- Operational questions about workspace health, executions, sessions and notification deliveries are answered with the same facts as the corresponding screens and change nothing
- No conversational request causes a secret value to appear in the conversation; credential-minting actions state that the one-time secret is collected from the secure UI
- Invalid or incomplete conversational input returns specific, actionable feedback that lets the assistant correct itself, and a user lacking permission receives a clear denial with nothing written
- Every create or update shows a field-by-field preview table and executes only after the user approves it; rejecting leaves everything unchanged
- The assistant acts with the signed-in user's permissions and attribution; actions the user is not authorized to perform are declined and no change occurs
- The assistant's session is resumable: closing it keeps the session, and reopening resumes the most recent active session with full history
- The Control Center integration appears in MCP Hub only for users holding the Control Center integration permission, is labelled as system-managed, and offers no edit, delete, sync, or session controls
- Attempts by anyone — including permissions administrators — to modify or delete the Control Center integration are refused; granting its tools to roles remains permission-governed
- The assistant model is selected per workspace from the approved catalogue; when none is selected the assistant explains why and offers a configuration path instead of falling back silently
- When no assistant model is configured for the workspace, the assistant launch entry routes to System Config rather than opening a chat, and any open conversation window is closed
- A System Config model section with no models available offers a "Manage model configurations" action that leads to the workspace's model catalogue

## Out of Scope
- Technical implementation details, architecture internals, or service-level configuration mechanics
- Provider-specific model tuning and optimization strategy
- Changes to non-governance UI areas unrelated to Control Center policy management

## Dependencies & Constraints
- Requires role-based authorization so only approved administrators can manage guardrail profiles
- Depends on policy outcome visibility from execution and session monitoring views
- Must preserve service-segregation expectations for execution responsibilities and governance responsibilities
- Must remain compatible with existing enterprise audit and compliance standards
- Requires trustworthy model-usage measurement and period rollup data so hourly, daily, weekly, and monthly posture can be shown accurately
- Requires a vendor and model catalogue that the new hierarchy can be built on top of, so that vendor enable/disable and model selection have a stable source of truth
- Requires reliable runtime state and delegation relationship signals to render an accurate running-agent map on the Agent Runtime Monitor
- Terminate operations must be routed through the Communication Hub to Agent Runtime to preserve service segregation and certificate-based authentication boundaries
- The embedded assistant depends on the platform's conversational-agent experience, on the workspace having an approved model selected, and on the Control Center integration permission being granted to the roles that should see it
- Conversational turn supervision depends on a persisted activity state readable across instances, and on durable resumption of the turn itself so that a pending approval stays answerable after a restart or an instance hand-off — without widening any service's data access
- Authoring and optimization depend on a usable model from the workspace's enabled catalogue; the missing-model state is surfaced, never worked around

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), Control Center is the single tenant-enforcement and quota-counting point; governance policies are tenant-owned and cross-tenant attempts and root-protection violations are audited here. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
