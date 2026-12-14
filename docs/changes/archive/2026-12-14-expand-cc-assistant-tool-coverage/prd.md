# PRD: Expand Control Center Assistant Coverage to Integrations, System and Tenant Admin

## Epic Overview

The Control Center Assistant does administrative work through conversation instead of the web UI. Today it manages ten families — skills, SOPs, agent types, roles, identities, model configurations, schedules, data types, MCP servers and decision tools — and declines everything else with "please do this in the UI". This epic extends that coverage to the tenant-scoped Integrations, System and Tenant Admin surfaces: notification channels and recipient groups, MCP sessions, agent clients, agent API keys, roles and permission policies, system configuration, decision model providers, and tenant settings, members and identity-provider configuration. Nothing else changes — no new privilege, no deletion, no new screen, no credential material in a conversation.

## Business Goals

- **Close the coverage gap** — zero assistant "not supported" outcomes for the in-scope surfaces in acceptance testing.
- **Cut administrative context-switching** — adding a notification channel, inviting a member or adjusting a permission policy completes in one conversation instead of a hunt through pages, tabs and dialogs.
- **Preserve governance exactly** — 100% of conversational writes previewed and approved, zero unapproved writes, zero deletion.
- **Eliminate credential exposure** — zero plaintext secret values in any assistant transcript.
- **Answer operational questions in place** — dashboard health, execution and session history and notification delivery outcomes are answerable in conversation at screen parity.

## Users & Personas

- **Tenant Administrator / Tenant Root** — members, tenant settings, identity-provider configuration, roles and permission policies.
- **Integration Owner / Platform Operator** — MCP sessions, agent clients, agent API keys, notification channels.
- **Agent / Workspace Builder** — decision model providers and workspace-wide model choices.
- **Security & Compliance Reviewer** — no privilege escalation, no destructive capability, no secret disclosure.
- **Permission-Restricted Staff** — told clearly when a request is outside their permission.

## User Stories

- As a tenant administrator, I want to manage notification channels and recipient groups conversationally, so that I can wire an alert path in one flow.
- As an integration owner, I want to create and adjust MCP sessions, including identity or role binding, through conversation, so that tool access changes don't require a detour into MCP Hub.
- As an integration owner, I want to create and adjust third-party agent clients — allowed origins, rate limits, active state — conversationally, so that onboarding an integrator is a single flow.
- As an integration owner, I want to see and revoke agent API keys conversationally, so that I know what exists, what it is bound to, and when it was last used.
- As a tenant administrator, I want to author and adjust roles and permission policies through conversation, so that access changes are quick and reviewable.
- As an agent builder, I want to register decision model providers and control model enablement conversationally, so that decision tooling can be stood up without the provider page.
- As a workspace owner, I want to change tenant-scoped system configuration — the assistant model, the workspace authoring model, the optimizer model, the confirmation window — through conversation, so that workspace behaviour can be tuned where I already am.
- As a tenant administrator, I want to invite members and change their role or status conversationally, so that onboarding and offboarding are fast and consistent.
- As a tenant administrator, I want to review and adjust my tenant's identity-provider configuration through conversation, so that sign-in policy changes don't require a separate admin session.
- As an operator, I want to ask about platform health, recent executions, sessions and notification deliveries, so that I get answers without opening monitoring screens.
- As a security reviewer, I want the assistant to refuse to print any secret and to say where a one-time credential is collected, so that no credential ever lands in a transcript.

## Acceptance Criteria

### Scope & Boundaries

- The assistant performs create, read and update for the surfaces listed here, and declines anything else with a clear explanation of what it can and cannot do.
- Read-only surfaces stay read-only: dashboard indicators, execution and session history and notification delivery logs are answerable but never altered.
- The platform console is out of reach: tenant registry and lifecycle, platform settings and licence tiers, and platform-wide audit are declined in plain language, even for a user holding platform permissions elsewhere.
- No request produces deletion or any other destructive outcome; where a surface supports deactivate or revoke, the assistant performs exactly that action and says so.
- Every action runs as the signed-in user inside that user's tenant; a missing permission yields a clear denial and no write.

### Coverage at Parity with the Web UI

- **Integrations:** notification channels and recipient groups; MCP sessions (identity/role binding, default-session designation, passthrough); agent clients (allowed origins, rate limits, active state); agent API keys (binding and expiry).
- **System:** roles and permission policies; tenant-scoped system configuration; decision model providers and their model enablement.
- **Tenant Admin:** tenant settings; inviting members and changing member role and status; the tenant's identity-provider configuration.
- Every field editable in the corresponding create or edit form can be set or changed conversationally; nothing is silently dropped, ignored or approximated.
- Reads return what the corresponding list and detail views show — including related counts, bindings and status indicators — and a reported success is immediately visible there.
- The assistant asks for clarification rather than guessing names, identifiers, bindings or field values, and when an operation cannot be completed as requested (a value fixed after creation, a resource referenced elsewhere) it says why instead of implying success.
- Invalid input returns a specific message naming the offending field and the expected input, so the next attempt succeeds without user diagnosis; duplicates are rejected clearly and nothing is written on a failed attempt.

### Credential & Secret Handling

- The assistant never prints, echoes or summarises a secret value — provider API keys, MCP session or OAuth client secrets, notification channel credentials, agent-client secrets or agent API keys.
- Creating a credential-minting resource (an agent API key, an agent client secret) is supported, but the one-time secret is delivered through the existing UI and the assistant says so before writing.
- Updating an existing credential never requires restating the current value; leaving it unspecified preserves the stored value.
- Every credential surface reports only whether a value is configured, and the assistant relays that state faithfully.

### Confirmation Before Any Write

- Every create or update presents the canonical preview — operation, resource, and a field-by-field table showing previous → new values for updates — and waits for approval.
- Nothing is written without approval; rejection or expiry leaves everything unchanged, and a pending approval remains actionable across a service restart or instance hand-off.
- A confirmed change is applied exactly once, even if the approval arrives more than once.
- An expired approval applies nothing and offers explicit next steps (cancel, or re-evaluate current state) rather than a silent no-op.

### Read-Only Operational Insight

- Dashboard health indicators, recent executions and sessions, and notification delivery outcomes are answered with the same values, facts and permission behaviour the corresponding screens show — status, timing, related entity, failure reason; a user without access is told plainly.
- Read-only answers change nothing and are presented as informational.

### Regression

- Existing coverage for the ten current families continues unchanged, and the confirmation experience, permission model and audit behaviour are unchanged from the user's perspective — only the set of families the assistant may act on grows.

## Out of Scope

- **Platform console** — tenant registry and lifecycle, platform settings and licence tiers, platform-wide audit. This epic covers tenant-scoped administration only.
- Deletion of any resource, and any destructive capability the UI does not otherwise expose.
- Any new database entity, admin screen, form or UI flow.
- Changes to the preview/approval interaction, the permission model or the audit mechanism.
- Accepting secret values in conversation, and rotating credentials by dictating new secret material in chat.
- Bulk import/export, mass updates and cross-tenant operations.
- Provisioning or re-provisioning the bundled identity provider.
- Executing agents, arbitrary control-plane commands, or operational actions beyond management and observation.

## Dependencies & Constraints

- **Permission model is authoritative.** The assistant acts only inside the resource types and actions the requesting user already holds, inside that user's tenant. Conversation adds no grant and cannot exceed what the same user could do in the UI.
- **Preview-and-approve is mandatory.** Every write uses the canonical preview and approval step; rejection or expiry writes nothing. Deletion is never exposed, regardless of permission.
- **Secrets stay unreadable at rest** and are never returned to any client — the assistant sees only configured indicators, which is why one-time material must be collected from the UI.
- **Tenant isolation is absolute.** Platform-module operations are unreachable from a tenant session.
- **Service segregation holds.** Agents run only in Agent Runtime, only Control Center touches the database, and no identity token or credential crosses a service boundary.
- **Assumption — "System settings" scope:** the tenant-scoped configuration the System Config surface exposes. Deployment-level switches owned by the platform (tenancy mode, tier defaults, super-admin lifecycle) are out of scope.
- **Assumption — identity provider:** the tenant's own provider configuration, including the default role applied to first-time sign-ins. Provisioning the bundled provider realm remains an operator activity.
- **Assumption — API keys and agent clients:** credential-minting surfaces — API keys are created, inspected and revoked; agent clients are created, adjusted (origins, rate limits) and activated or deactivated. The minted secret is never delivered by chat.
- **Parity baseline is the web UI at implementation time**; where the UI later changes, the parity guarantee follows the UI.
