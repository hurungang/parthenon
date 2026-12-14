# Spec Change: Expand Control Center Assistant Coverage to Integrations, System and Tenant Admin

## Affected Spec Areas

- [Control Center Assistant](../../master/product/features/control-center-assistant.md) — assistant management scope, credential-handling rules, read-only surfaces
- [Control Center](../../master/product/features/control-center.md) — tenant-scoped internal management operations surfaced to the assistant; system configuration settings
- [MCP Hub](../../master/product/features/mcp-hub.md) — conversational management of servers and MCP sessions (identity/role binding, default session, passthrough)
- [Third-Party Agent Integration](../../master/product/features/third-party-agent-integration.md) — conversational management of agent clients (origins, rate limits, active state)
- [API Key Management](../../master/product/features/api-key-management.md) — conversational management of agent API keys and the one-time secret delivery rule
- [Notification Integration](../../master/product/features/notification-integration.md) — conversational management of channels and recipient groups; read-only delivery logs
- [Foundation Platform](../../master/product/features/foundation-platform.md) — permission parity extended to the Integrations, System and Tenant Admin resource types; roles and permission policies managed conversationally
- [Decision Model Providers](../../master/product/features/decision-model-providers.md) — conversational provider registration and model enablement
- [Dashboard Metrics](../../master/product/features/dashboard-metrics.md) — conversational read-only access to dashboard indicators
- [Agent Session Logs](../../master/product/features/agent-session-logs.md) — read-only execution and session history answers
- [Multi-Tenancy](../../master/product/features/multi-tenancy.md) — tenant admin surfaces (tenant settings, members, identity-provider configuration) managed conversationally
- [Strict Tenant Isolation](../../master/product/features/strict-tenant-isolation.md) — containment guarantee extended to conversational administration of admin modules
- [Secret Protection](../../master/product/features/secret-protection.md) — no secret reaches an assistant prompt or transcript; one-time material delivered outside chat
- [Conversation Management](../../master/product/features/conversation-management.md) — transcript integrity rule for credential-minting operations
- [Product Index](../../master/product/README.md) — feature summaries for the expanded assistant scope

## New Capabilities

- **Integrations administration by conversation** — create, inspect and update notification channels, recipient groups, MCP sessions (identity/role binding, default session, passthrough), agent clients (allowed origins, rate limits, active state) and agent API keys (binding and expiry), at parity with the corresponding forms.
- **System administration by conversation** — author and adjust roles and permission policies, change tenant-scoped system configuration, and register or update decision model providers with their model enablement.
- **Tenant administration by conversation** — update tenant settings, invite members, change member role and status, and review or update the tenant's own identity-provider configuration.
- **Read-only operational answers** — report current dashboard indicators, recent execution and session history and notification delivery outcomes with the same facts and permission behaviour as the corresponding screens, and change nothing.
- **Honest credential boundary** — when a change mints a one-time secret (an agent API key or an agent client secret), the assistant states up front that the secret is delivered only through the existing secure UI surface, then performs the approved change without placing the value in the conversation.
- **Refusal clarity for out-of-reach surfaces** — decline platform-console and destructive requests with a plain-language explanation of what the assistant can do instead.

## Modified Capabilities

- **Assistant management scope (before → after)**
  - Before: scope is ten families (skills, SOPs, agent types, roles, identities, model configurations, schedules, data types, MCP servers, decision tools); Integrations, System and Tenant Admin requests are declined as out of scope.
  - After: scope additionally covers tenant-scoped Integrations, System and Tenant Admin administration under the same permission, preview-and-approve and no-deletion rules; only platform-console and destructive requests are declined.
- **Capability descriptions and input definitions (before → after)**
  - Before: capability definitions exist only for the current families, so the assistant has no vocabulary for the remaining surfaces and ends such tasks in the UI.
  - After: every newly covered surface has a precise, self-describing capability definition per resource family, so the assistant identifies the right operation, supplies the right fields and interprets validation feedback on retry.
- **Read-only operational insight (before → after)**
  - Before: health, execution, session and delivery questions can only be answered by opening the relevant screen.
  - After: the assistant answers them conversationally at the same fidelity, permission-aware, with no write path attached.
- **Credential-bearing resources (before → after)**
  - Before: credential-minting surfaces are outside the assistant's scope, so no transcript-exposure rule is needed.
  - After: these surfaces are manageable conversationally with an explicit guarantee — one-time secret material never enters the transcript and is collected from the UI; existing values are never restated and are preserved when omitted.
- **Permission parity statement (before → after)**
  - Before: conversational permission parity is documented for the current resource families only.
  - After: parity is stated for the Integrations, System and Tenant Admin resource types and actions as well, under the requesting user's identity, tenant-contained, with no additional grants required.
- **Assistant self-description of its boundaries (before → after)**
  - Before: the assistant describes itself as an agent-management assistant and refuses anything else.
  - After: the assistant describes its wider administrative remit and refuses only platform-console, cross-tenant and destructive requests.

## Removed Capabilities

- None. No assistant capability is withdrawn; deletion remains unavailable through the assistant; the preview/approval interaction, permission model and audit behaviour are unchanged.

## Spec Update Instructions

- **control-center-assistant.md**: rewrite Overview and Acceptance Criteria so scope covers the current families plus the Integrations, System and Tenant Admin surfaces; add acceptance criteria for the new families (create/read/update at form parity, immediate visibility after success, related counts, self-correctable validation, duplicate rejection); add a credential-handling section (never echo secrets, one-time material via UI, omission preserves the stored value); add a read-only observable-surfaces section; update Out of Scope to the platform console, deletion, bulk operations and credential dictation; carry over the PRD assumptions.
- **control-center.md**: extend the management-capability description to the new surface groups and note that tenant-scoped system configuration is editable conversationally with approval; keep the "no elevated privilege" statement intact.
- **mcp-hub.md**: state that server and session management — including session identity/role binding, default-session designation and passthrough — is available conversationally at module parity, with credentials never echoed.
- **third-party-agent-integration.md**: state that clients can be created, inspected, adjusted (origins, rate limits) and deactivated/reactivated conversationally; client secrets are never shown in conversation.
- **api-key-management.md**: state that keys can be created, listed and revoked conversationally; the clear-text key remains a one-time UI reveal and the assistant must say so before the change is approved.
- **notification-integration.md**: state that channels and recipient groups are manageable conversationally and that delivery logs are read-only; record that channel credentials follow the existing protected-secret indicators.
- **foundation-platform.md**: extend the "Conversational Management Permission Parity" section to the `integration::*`, `system::*` and `tenant::*` resource types plus the agent-client and `agent::api_keys` surfaces (the system-managed Control Center integration entity stays out of assistant scope); clarify that roles and permission policies may be authored conversationally by a user who already holds the permission, and that no conversational action bypasses manifest validation.
- **decision-model-providers.md**: add that provider registration, credential replacement (value never echoed) and per-model enablement are available conversationally with approval.
- **dashboard-metrics.md / agent-session-logs.md**: add a shared read-only statement — these surfaces are answerable conversationally with the same values and permission behaviour, and no conversational write path exists.
- **multi-tenancy.md**: extend the Tenant Admin Module section to state that tenant settings, member invitations and role/status changes, and the tenant's own identity-provider configuration are manageable conversationally by an authorized member; platform modules remain out of reach.
- **strict-tenant-isolation.md**: extend the containment guarantees to conversational administration of admin modules (resource resolution inside the session tenant; platform-module attempts refused for tenant sessions).
- **secret-protection.md**: add the transcript rule — no secret value ever reaches an assistant prompt or conversation transcript, and one-time secret material is delivered only through the existing secure UI surface.
- **conversation-management.md**: note that transcripts of credential-minting operations contain the operation, preview and outcome but never the minted value.
- **README.md (product index)**: update the Control Center Assistant summary line to list the expanded surface groups and the credential and read-only rules.
- **docs/master/qa/test-plans/control-center-assistant-test-plan.md and assistant-management-tools-test-plan.md**: add coverage per new family (create/read/update parity, post-success visibility, validation retry, duplicate rejection, permission denial), plus explicit scenarios for secret non-disclosure, one-time-material guidance, read-only refusal, platform-console refusal, and rejection/timeout leaving nothing written.
