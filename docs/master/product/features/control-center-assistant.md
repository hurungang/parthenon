# Control Center Assistant

## Overview

The Control Center Assistant is a built-in conversational assistant embedded in the Control Center that performs **administration of the signed-in user's own workspace** on that user's behalf. Its scope covers four surface groups:

- **Agents** — skills, SOPs, agent types, roles, identities, schedules, data types, decision tools.
- **Integrations** — MCP servers and their sessions, third-party agent clients, agent API keys, notification channels and recipient groups.
- **System** — roles and permission policies, workspace system configuration, model configurations, decision model providers and their model enablement.
- **Tenant administration** — the workspace's own settings, its members (invitations, role and status changes), and its own identity-provider configuration.

It also answers **read-only operational questions** about dashboard health, recent executions and sessions, and notification delivery outcomes, reporting the same facts the corresponding screens show while changing nothing.

The assistant removes the need to know which form, tab, or dialog a task lives in — operators describe the outcome in natural language and the assistant carries it out within that user's own permission scope, never beyond it. It is additive: every existing form and manual workflow is unchanged, and nothing is written without the user's explicit approval of a previewed change. It is provided by the platform (not created by users), protected from user editing or deletion, and bounded by design — it does not delete anything, never reaches the platform console, never operates across workspaces, and never places a credential value in a conversation.

## Business Goals

- Reduce the time and navigation required to complete routine agent-administration tasks by letting users state the intended outcome in natural language.
- Make conversation a complete alternative to the forms: every create, read, and update the web UI supports for these resource families is completable conversationally, so a task never dead-ends with "please finish this in the UI".
- Let the assistant correct itself: invalid input returns specific, actionable feedback so the assistant completes the change on retry without the user diagnosing errors.
- Broaden who can administer agents: users who know the result they need but not the exact UI workflow can act correctly without lowering the security bar.
- Guarantee zero privilege elevation — every action is performed as the signed-in user, attributed to that user, and refused when the user lacks the permission.
- Prevent costly misconfiguration by requiring an explicit, field-by-field preview and approval before any create or update.
- Collect administrative work in one place: adding a notification channel, adjusting a permission policy, registering a decision model provider or inviting a member completes in a single conversation instead of a hunt through pages, tabs and dialogs.
- Answer operational questions where the operator already is — platform health, recent executions and sessions, and notification delivery outcomes — without leaving the conversation for a monitoring screen.
- Eliminate credential exposure: no secret value ever appears in a conversation transcript, and one-time credentials are collected only from the secure UI surface.
- Keep every agent self-sufficient — each agent can inspect its own context and optimize its own recurring work without extra setup.

## Users & Personas

- **Platform Operator / Administrator** — completes routine administration tasks quickly and repeatably without hunting through menus.
- **Tenant Administrator / Tenant Root** — manages members, workspace settings, identity-provider configuration, roles and permission policies conversationally.
- **Integration Owner** — wires notification channels and recipient groups, MCP sessions, agent clients and API keys in one flow.
- **Agent Builder / Developer** — iterates on skills, SOPs, roles, and agent types across many small changes, and registers decision model providers.
- **Permission-Restricted User** — uses the assistant safely inside their own scope; it never acts beyond what they may do themselves.
- **Security / Compliance Reviewer** — needs assurance that the assistant is a delegated actor with no elevated access, no direct data access, no ability to destroy anything, and no channel through which a secret can be disclosed.

## User Stories

- As a platform operator, I want to ask the assistant to create a skill or add an SOP, so that I can define agent capability without locating and filling in the right form.
- As an agent builder, I want to ask the assistant to assemble a working agent type — model, identity or role, and skills — so that I end up with a functional agent rather than an empty shell.
- As an agent builder, I want to define agent contracts conversationally — assign an input data type, choose typed or text output, or describe a data type with list and child fields — so that I can model my real input and result structures without hand-writing schemas.
- As an operator, I want to ask the assistant to update a role, identity, model configuration, schedule, or MCP Hub connection, so that I can make changes without navigating the menus.
- As an integration owner, I want to create and adjust notification channels, recipient groups, MCP sessions, agent clients and agent API keys conversationally, so that onboarding an integrator or wiring an alert path is a single flow.
- As a tenant administrator, I want to author roles and permission policies, change workspace system configuration, and invite or adjust members conversationally, so that access and onboarding changes are quick and reviewable.
- As an agent builder, I want to register decision model providers and control model enablement conversationally, so that decision tooling can be stood up without the provider page.
- As an operator, I want to ask about workspace health, recent executions, sessions and notification deliveries, so that I get answers without opening monitoring screens.
- As a security reviewer, I want the assistant to refuse to print any secret and to say where a one-time credential is collected, so that no credential ever lands in a transcript.
- As an operator, I want to ask the assistant what my current configuration is, so that I can verify state conversationally and trust it matches the UI.
- As an operator, I want to see exactly what will change before anything is written, so that I can approve or reject with confidence.
- As a permission-restricted user, I want the assistant to decline what I am not allowed to do, so that my boundaries are never crossed on my behalf.
- As a security-conscious administrator, I want the assistant to refuse deletions, the platform console, and anything outside my workspace, so that destructive or out-of-reach actions are impossible.
- As a returning user, I want my conversation with the assistant to be remembered and resumable, so that I can pick up a multi-step task later.
- As an administrator, I want to choose which approved model powers the assistant for my workspace, so that its behaviour stays inside enterprise model policy.

## Acceptance Criteria

### Availability, Scope & Boundaries

- A conversational assistant is available to signed-in users from the Control Center, and is clearly presented as a system-provided capability that cannot be edited or removed by users.
- The assistant's management scope covers the workspace's Agents resources (skills, SOPs, agent types, roles, identities, schedules, data types, decision tools), its Integrations resources (MCP servers and sessions, agent clients, agent API keys, notification channels and recipient groups), its System resources (roles and permission policies, system configuration, model configurations, decision model providers), and its tenant administration resources (tenant settings, members, the tenant's own identity-provider configuration).
- The assistant performs create, read and update for these surfaces and declines anything else with a plain explanation of what it can and cannot do.
- Read-only surfaces stay read-only: dashboard indicators, execution and session history and notification delivery logs are answerable but never altered.
- The platform console is out of reach: tenant registry and lifecycle, platform settings, license tiers and platform-wide audit are declined in plain language, even for a user who holds platform permissions elsewhere.
- The assistant never deletes any resource. Deletion requests are declined with a clear "not supported" message and nothing is removed; where a surface offers deactivate or revoke, the assistant performs exactly that action and says so.
- The assistant acts as the signed-in user: actions are attributed to that user, and any action the user is not authorized to perform is declined with a clear permission message and no change.
- Every action runs inside the signed-in user's workspace: platform-module operations are unreachable from a workspace session.
- The assistant never reveals sensitive material the user is not entitled to see (identity tokens, database credentials, decrypted connection credentials).

### Create, Update & Read

- A user can ask the assistant to create any in-scope resource; the created resource appears in its list/table with all field values correct.
- **The assistant covers the full capability set of the web UI for every in-scope resource family.** Every field editable in the corresponding create or edit form can be set or changed conversationally — for example an agent type's role assignment, input contract, declared result type, output data type, system instruction, guardrails, and bindings; an agent identity's role assignments; an MCP session's identity or role binding, default-session designation and passthrough setting; a client's allowed origins, rate limits and active state; an API key's binding and expiry; a notification channel's configuration and recipient-group membership; a role's permission policies; a decision model provider's models; and a tenant member's role and status. Nothing is silently dropped, ignored or approximated.
- **Data type management runs at parity with the expanded definition model.** The assistant can create and update a data type's full definition — field types (including multi-line text), field names and descriptions, list flags on any field, one level of child data type reference, and the schema source view's content — and a data type's dependents (agent types as input or output, decision tools, parent data types) are respected when it changes or is deleted.
- **Agent-type tooling accepts the same contracts as the forms:** an input data type can be assigned, a declared result type of typed or text can be set, and the same invariants apply (typed requires a data type; a data type cannot be attached to text; conversational agent types carry no contract). A violation comes back as a specific, field-level message the assistant can correct on retry.
- **Reads match the corresponding list and detail views** — including related counts, bindings and status indicators — so the assistant can answer accurately about existing resources.
- A user can ask the assistant to update or reconfigure an existing in-scope resource; changes are saved and visible in the corresponding list/table without a manual page reload, and related counts update.
- A user can ask the assistant to list or describe current configuration; the answer carries the same information the corresponding list and detail views show.
- Missing or invalid required fields produce a specific, actionable message naming the offending field and the expected input, so the assistant can complete the operation correctly on its next attempt without user diagnosis; no resource is created on a failed attempt. Duplicate names/identifiers are rejected with a clear message in the conversation.
- The assistant asks for clarification rather than guessing names, identifiers, or field values.
- Where an operation cannot be completed as requested — a value fixed after creation, a resource still referenced elsewhere — the assistant says why instead of implying success.
- Adding bindings or grants is additive and never silently removes existing ones; where a field is intentionally immutable after creation (for example an identifier that cannot be renamed), the assistant says so instead of implying a change was made.
- Existing coverage for the original agent-management families continues unchanged: the confirmation experience, permission model and audit behaviour are unchanged from the user's perspective — only the set of surfaces the assistant may act on has grown.

### Credential & Secret Handling

- The assistant never prints, echoes, or summarises a secret value — provider API keys, MCP server, session or OAuth client secrets, notification channel credentials, agent-client secrets, identity-provider client secrets, or agent API keys.
- Creating a credential-minting resource (an agent API key or an agent client secret) is supported, but the assistant states before the change is approved that the one-time secret is delivered only through the existing secure UI surface, and the value never enters the conversation.
- Updating an existing credential never requires restating the current value; leaving it unspecified preserves the stored value.
- Every credential surface reports only whether a value is configured, and the assistant relays that state faithfully.

### Read-Only Operational Insight

- Dashboard health indicators, recent executions and sessions, and notification delivery outcomes are answered with the same values, facts and permission behaviour the corresponding screens show — status, timing, related entity, failure reason — and a user without access is told plainly.
- Read-only answers change nothing and are presented as informational.

### Permission Denial

- When the signed-in user lacks permission for a requested management action, the assistant receives a clear denial it can relay accurately, and nothing is changed.
- A denial is explained in plain language — what was refused and why — rather than surfacing a raw error, so the user knows whether to request access or stop.

### Confirmation Before Any Write

- Before any create or update, the assistant presents a preview of the exact change as a field-by-field table (for updates: previous value → new value) and waits for approval.
- No create or update is performed unless the user approves the preview; rejecting it leaves everything unchanged and the assistant offers to adjust.
- An approval or rejection remains effective across a service restart or a hand-off to another instance: a confirmation still pending is still presented and still actionable, and answering it continues the assistant's work from where it paused. Nothing is written until that approval.
- A pending confirmation stays answerable for the tenant's confirmation window (default 24 hours). Approving within the window resumes the paused turn directly — no new preview is required just because time passed.
- When the window elapses, the confirmation is marked **expired**: nothing from it is applied, its approve/deny controls and inputs are disabled, and the operator is offered two explicit next steps — cancel the work, or re-evaluate. Re-evaluating tells the assistant the old approval timed out and asks it to verify the current state before raising a fresh preview; it never blindly repeats the old request, because earlier confirmations in the same turn may already have been applied. The expiry is visible proactively (countdown + periodic re-check), not only after a click.
- A request that genuinely can no longer be resumed is explained with one clear message and a next step, rather than a timeout, and never silently retries or double-applies a change.
- For an agent type, the preview shows the model, identity or role, skills/SOPs, contracts (input and declared result type), and access grants, so the user can confirm the agent will be functional.
- The preview can be expanded to a larger view for reviewing wide tables.

### Completeness & Association Rules

- An agent type is only presented as complete when it has a working model and either an identity or a role plus its capability bindings; the assistant does not create non-functional agent types.
- A skill can only invoke the tools bound to it — there is no implicit tool access. The assistant discovers a server's available tools and binds the needed ones when creating a skill.
- A skill with no bound tools is visibly flagged as non-functional (in the conversation and in the Skills list) rather than presented as ready to use.
- Adding bindings or grants never silently removes existing ones; access is granted at the level the configuration consumes it — role grants for role-based agents, direct bindings for role-less ones.
- Identities are assigned to roles, and that chain is respected when the assistant grants access.

### Conversation Sessions

- The assistant keeps context across multiple turns, so follow-up references ("now change that one's schedule") resolve correctly.
- Closing the assistant only closes the view; the session stays active and the most recent active session resumes with full history on reopen.
- A session action bar offers: view all sessions, start a new session, end the current session, and exit.
- Viewing all sessions shows active and ended sessions, defaults to a recent time window, supports choosing a date range, and is paginated; active sessions can be resumed in place, ended sessions are clearly marked and cannot be resumed.
- Starting a new session leaves the previous session active; ending a session closes it and stops any work still in progress, and the next open starts fresh.
- Switching or ending a session is unavailable while the assistant is still working on a turn.
- Session history is user-scoped and retained for audit and replay.
- The assistant's current activity is always known and persisted (thinking, calling a tool, delegating, waiting for input, finished), and resuming a session restores the latest status — including re-surfacing a pending approval and its waiting state — with no blank gap around the confirmation prompt.
- A confirmed change is applied exactly once even if the approval is delivered more than once.

### Model Configuration

- The model that powers the assistant is selected per workspace from the approved model catalogue.
- If no model is selected, the assistant explains the situation and offers a direct path to configure one, and input is disabled — it never falls back silently to an unapproved model.
- The launch entry is model-aware: when the workspace has no assistant model configured, the launch control routes the user to System Config instead of opening the chat, and any conversation window already open is closed.
- The same guidance appears if the model becomes unavailable mid-session.

### Built-in Self-Context & Optimization

- Every agent — the assistant included — can inspect its own plan, generated scripts, and execution history, and can generate and verify optimized workflows for recurring work, with no configuration and no per-agent setup.
- These built-in capabilities are always available and never depend on user-created bindings, while still respecting the same guardrails and permissions as any other action.

### Operating Within Guardrails

- The assistant is given a step budget sized for multi-step management tasks; if a request needs more steps than allowed, the user sees a clear explanation with guidance to split the request or ask an administrator, instead of a silent stop.

### Control Center Integration Surface

- The assistant's management capability appears in MCP Hub as a protected, system-managed Control Center integration.
- That integration is visible and usable only to users holding the Control Center integration permission; others do not see it at all.
- Nobody can edit, delete, sync, or attach sessions to that integration; granting its tools to roles remains governed by permission.
- The same permission-scoped management capability is available to external agents that connect using a user's own credentials, with identical enforcement and attribution.

## Out of Scope

- Deletion of any resource (skills, SOPs, agent types, roles, identities, model configurations, schedules, MCP Hub connections and sessions, data types, data, outputs, scripts, agent clients, API keys, notification channels, decision model providers, tenant members).
- New web UI capabilities or form changes — the web UI is the parity baseline, not a target of change.
- The platform console: tenant registry and lifecycle, platform settings, license tiers and platform-wide audit. The assistant covers workspace administration only.
- Bulk or import operations, mass updates, and cross-workspace administration.
- Changes to the confirmation interaction itself (the preview format and the approval step stay as they are).
- Accepting secret values in conversation, and rotating credentials by dictating new secret material in chat.
- Provisioning or re-provisioning the bundled identity provider.
- Elevated or privileged operations the signed-in user is not authorized to perform.
- Changes to the existing forms, dialogs, and manual workflows — the assistant is additive.
- Running agents, arbitrary control-plane commands, or any execution behaviour beyond management actions and read-only observation.
- Model selection outside the approved model catalogue, and provider-specific tuning.

## Dependencies & Constraints

- Builds on the platform's existing conversational-agent experience (multi-turn context, thinking/working indicators, human-in-the-loop prompts, conversation persistence).
- Depends on the existing role- and permission-based authorization model; the assistant inherits the signed-in user's scope and is never a separate privileged identity.
- Depends on centrally managed model configurations and enabled-model policy; a workspace must select a model before the assistant can be used.
- Requires service segregation to hold: agents run only in the Agent Runtime, only the Control Center touches the database, and no sensitive material crosses service boundaries.
- Depends on the platform's system-managed integration convention for the Control Center entity, and on the Control Center integration permission being granted to the right roles.
- **The permission model is authoritative.** The assistant acts only inside the resource types and actions the requesting user already holds, inside that user's workspace; conversation adds no grant and cannot exceed what the same user could do in the form. Every conversational change passes the same manifest and validation checks as a UI change.
- **Preview-and-approve is mandatory.** Every write uses the canonical preview and approval step; rejection or expiry writes nothing. Deletion is never exposed, regardless of permission.
- **Secrets stay unreadable at rest** and are never returned to any client; the assistant therefore sees only configured indicators, which is why one-time material must be collected from the UI.
- **"System settings" scope** means the workspace-level configuration the System Config surface exposes. Deployment-level switches owned by the platform (tenancy mode, tier defaults, super-admin lifecycle) are out of reach.
- **Identity-provider scope** means the workspace's own provider configuration, including the default role applied to first-time sign-ins; provisioning the bundled provider's realm remains an operator activity.
- **Credential-minting surfaces** — API keys are created, inspected and revoked; agent clients are created, adjusted (origins, rate limits) and activated or deactivated. The minted secret is never delivered by chat.
- **Parity baseline is the web UI at implementation time**; where the UI later changes, the parity guarantee follows the UI.
- All assistant-facing text follows the product's localisation convention; error surfaces use the standard dialog/alert error presentation.

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), the assistant is provisioned per tenant and always acts inside the session's tenant: it can only see and change that tenant's resources, its sessions are tenant- and user-scoped, and the model selection is per workspace. With multi-tenancy disabled (the default), behaviour is unchanged — the deployment operates as the root tenant's workspace.
