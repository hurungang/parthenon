# Multi-Tenancy (SaaS)

## Epic Overview

Parthenon runs as a single-tenant platform by default: one deployment serves one organization. Multi-tenancy is an **opt-in, platform-level switch (disabled by default)** that turns the platform into a self-serve SaaS: a visitor signs up with a personal email and password, receives their own tenant workspace, and becomes its **tenant root user** — the permanent super-admin of that tenant. The workspace exists immediately, but becomes usable only once the owner confirms their email address; an unverified account cannot sign in. Growth is governed by license tiers (free / team / enterprise) with editable per-tier default limits and per-tenant overrides on users, agent types, monthly agent executions, and built-in agent identities; every new tenant is seeded from its tier's defaults, and a tenant without an assigned license resolves from the free tier.

The platform itself operates as the **root tenant** (workspace address `root`): platform staff are simply members of the root tenant holding platform roles. Every permission grant — including wildcards — stays strictly inside the session's tenant, and everyone signs in through one unified workspace-address flow. With the switch off, the deployment behaves exactly like the root tenant's workspace and all existing single-tenant behavior is preserved.

## Business Goals

- Enable a hosted offering: serve many customer organizations on one shared deployment with no new infrastructure per customer.
- Self-serve acquisition: signup to a verified, working tenant workspace in minutes, with zero platform-admin involvement and no dead end at a forgotten password.
- Isolation by design: no user, agent, or API key can read or write another tenant's data through any interface.
- Monetization-ready tiers: every quota-exceeded action is blocked with clear tier, limit, usage, and upgrade feedback.
- Commercial limits are data, not constants: each tier has one editable default set, every tenant an explicit editable override, and a tier-default change never silently rewrites an existing tenant's license.
- Zero regression: with multi-tenancy disabled, existing behavior and tests are unchanged.

## Users & Personas

- **Prospective Owner (Visitor)** — signs up with a personal email and password, confirms the address, and owns a tenant workspace.
- **Tenant Root User** — the person who registered the tenant; its permanent super-admin with ALL permissions inside the tenant. Root status cannot be changed, demoted, or removed by anyone. Limited to owning one tenant (the limit may be raised later).
- **Platform Admin** — a member of the root tenant holding a platform role. Creates, suspends, resumes, and deletes tenants; controls the tenancy switch; edits tier default limits, assigns licenses and adjusts individual tenant overrides, and monitors quota usage. Does not browse tenant business data and cannot alter a tenant root.
- **Support / Operations** — investigates a tenant hitting a limit and needs the effective limit, its source (tier default or tenant override), and current usage without guessing.
- **Tenant Admin (delegated)** — administrator appointed within a tenant; fully self-sufficient inside their tenant, except they can never modify or remove the tenant root.
- **Tenant User** — works only with their organization's data, using only tenant modules.
- **Tenant Agent** — AI agent principal executing strictly within one tenant's skills, tools, and permissions.

## Key Capabilities

### Tenancy Mode Switch (default off)
Multi-tenancy is enabled or disabled at platform level and is disabled by default. When disabled, everything defaults to the root tenant: the deployment behaves exactly like the root tenant's workspace — same unified sign-in, same tenant modules — with no visible tenant concept. Enabling multi-tenancy on an existing deployment adopts it as the root tenant with no manual reconfiguration; disabling returns to single-tenant behavior without data loss.

### Root Tenant Platform Model
The platform's own internal workspace is the root tenant (address `root`). Platform staff are simply root-tenant members holding platform roles. Root-tenant members use the same common modules as every tenant (permissions, identity-provider configuration, member management) plus the platform modules their platform role grants. The break-glass super-admin account remains available at the root workspace sign-in for first-run bootstrap and disaster recovery.

### Permission Containment
Every permission grant — including wildcard grants covering "all resources, all actions" — applies only within the session's tenant. No global or cross-tenant roles exist: a platform role unlocks platform modules and nothing in any customer tenant; a tenant admin role unlocks its own workspace and no platform modules. Isolation is enforced centrally on every read and write, regardless of which feature performs it.

### Unified Workspace-Address Sign-In
Everyone signs in the same way: enter a workspace address (e.g. `test-com` or `root`), then sign in via that tenant's OIDC provider or a platform-issued email + password. There is no separate platform login page. Signing into `root` with a platform role opens the platform console. One session is bound to exactly one tenant; switching tenants requires a fresh sign-in. Signing in to a tenant succeeds only with an active membership and role there; anyone else receives a clear "no access to this workspace" message — never a redirect loop.

Password sign-in may target **any active membership**, not only the workspace the account owns. Entering credentials with no workspace named is always possible: with one active membership the user enters it directly, with several the user chooses after authenticating, and with none the existing no-access outcome applies. Password sign-in is also gated on **address verification**: a platform-issued account is admitted only after its email is verified. Correct credentials on an unverified account are refused with a distinct, actionable "email not verified" refusal that explains what to do and offers a resend — never a generic failure and never any workspace access. Federated (identity-provider) sign-in is unaffected by this gate.

The sign-in page also carries a **forgot-password** entry point for platform-issued accounts. When reset mail cannot be sent, the page says so as a deployment-level fact to every visitor, identically, rather than per address. Federated users who reach a reset or change flow are told their credentials belong to their identity provider and are shown how to reach it.

### Workspace Sign-In Link, Chooser & Verification Context

- **Shareable workspace link.** `/<workspace>/login` is the shareable sign-in route: it renders the sign-in screen branded with that workspace's name (the display name, not only the address) and highlights a remembered workspace on the plain sign-in screen, much like a remembered account alias. An unknown or suspended workspace shows a clear "workspace not found" state with a way to sign in elsewhere. Signing in at a workspace-scoped address rejects a person who is not a member of that workspace.
- **Chooser for several memberships.** When an account has more than one active membership, the user chooses the workspace after their credentials are accepted; the chosen workspace is the one entered. The intermediate selection step is short-lived, single-purpose, and cannot be used to call product features; when it expires the user simply signs in again. No password is retained on the client, and selection never means re-sending credentials.
- **The workspace survives verification.** The verification message names the workspace and links to the verification page with that workspace's address; the landing page shows the workspace and its success action continues to that workspace's sign-in, already pointed at it. Verification still succeeds without the workspace parameter (older messages), in which case the workspace is derived from the account.
- **Sign-in without a workspace address.** A platform-issued user can always sign in with email and password without naming a workspace, and reaches the chooser if they belong to several. Existing `/login` links and bookmarks keep working; the workspace path is additive.

### Self-Serve Registration & Tenant Root
A visitor registers with a personal email + password; their tenant workspace and root membership are created immediately, but **no session is issued** and the account starts **unverified**. The visitor lands on a check-email screen: verification is what unlocks sign-in and the workspace, and the workspace is not usable until then. The verification message carries a single-use, time-limited link bound to the registered address, can be resent (throttled) from the check-email screen, and changes the account's status the moment it is opened.

**Registration is offered only when platform email is configured and enables verification mail.** When the platform email integration is not configured, is disabled, or is known to be failing, the registration form is unavailable with one honest message shown to every visitor, and no account, workspace or membership is written. The product never creates an account its owner has no path to activate. Accounts that already existed when verification shipped are grandfathered as verified, so nobody is retroactively locked out of an address supplied earlier.

A user who already owns a tenant is blocked from registering again with a clear "one tenant per user" message. Platform-admin tenant creation remains available as a secondary administrative path (the designated contact becomes that tenant's root). The root can edit the tenant's display alias; the unique tenant address stays fixed. Platform-issued credentials are recoverable by the account holder — self-service reset and a signed-in password change — which is what makes self-serve tenancy viable rather than a one-way door.

### Password Recovery for Platform-Issued Accounts
Platform-issued credentials are managed independently of any workspace and are recoverable without administrator involvement:

- **Self-service reset.** A user who has forgotten their password requests a reset from the sign-in page and receives a single-use, short-lived link by email, then sets a new password. The reset route is available before sign-in and needs no workspace context; account-lifecycle mail is carried by the platform email integration (see [Notification Integration](notification-integration.md)), never by a tenant channel. The confirmation shown after a request is identical whether or not the address matches an account; the one documented exception is a federated-only address, which is directed to its identity provider. Repeated requests are throttled with a "try again later" message, and an expired or already-used link is refused with a clear route to request a new one.
- **Signed-in change.** A signed-in user changes their password by supplying the current password and a new one, confirmed before submission; a wrong current password is refused. Existing password requirements apply unchanged at both reset and change.
- **Session invalidation and notice.** A successful reset signs out every session on the account, including the one that performed it, so the user signs in again with the new password. A signed-in change signs out the account's other sessions and keeps the acting session. In both cases the account's address receives a "your password changed" notice.
- **Account-wide, not workspace-wide.** An account is tenant-independent and may belong to several workspaces, so a credential change applies everywhere the account is used, and the product says so before the change is made.
- **Recovery never bypasses verification.** Completing a reset on an unverified account leaves sign-in blocked until the address is verified, and the reset completion surface says so plainly and offers a resend.
- **Federated users.** Anyone signing in through an external identity provider is told, on attempting either flow, that their credentials are managed by their provider, rather than being sent a link or shown a generic confirmation.

### Tenant Admin Module
Every tenant workspace includes a tenant admin module covering the tenant display name/alias, identity-provider configuration, and member management — alongside the standard workspace modules. Tenant users (including tenant root and admins) see only tenant modules; platform modules are visible only to root-tenant members with platform roles after signing into the root workspace.

An authorized member can also perform this tenant administration conversationally through the Control Center Assistant: changing tenant settings, inviting members, changing a member's role or status, and reviewing or updating the tenant's own identity-provider configuration — each change previewed and approved first, under the member's own permissions. Platform modules remain out of reach from any workspace session, conversationally or otherwise.

**Locked-out member fallback.** Tenant administrators are told what to do when a member of a platform-issued account is locked out and email delivery is unavailable: the account holder retries the reset once mail is restored, using the resend path that every email-dependent step offers. There is no administrator-driven password reset, and no administrator can see a member's password; the fallback is documented rather than improvised.

### Strict Per-Tenant Identity Providers & JIT Default Role
Each tenant uses **only its own identity provider** — there is no shared provider and no fallback chain. A sign-in to a workspace validates exclusively against that workspace's own configured provider. Each provider configuration carries an optional **default tenant role** (from the seeded presets: Tenant System Admin / Agent Manager / Agent Executor / Agent Viewer). A first-time OIDC sign-in to a tenant with a default role configured is automatically onboarded with that role; if unset, the tenant stays invitation-only. Existing memberships are never changed by sign-in.

### No Workspace Switching
One session is bound to exactly one tenant, and the root tenant is the default workspace. There is no in-session workspace switching: reaching another workspace always requires a fresh sign-in with an active membership there. With multi-tenancy disabled, only the root tenant's identity providers are used and sign-in to any non-root tenant workspace is rejected.

### License Tiers & Quotas
Each commercial tier — free / team / enterprise — carries four governable limits: maximum users, maximum agent types, monthly agent executions (counted per calendar month, reset monthly), and maximum built-in agent identities (see [Agent Identity](agent-identity.md)). Each tier also has one canonical, **editable default** for each limit; the built-in identity defaults are 5 on free, 25 on team and 100 on enterprise.

- Every new tenant receives an explicit, editable license seeded from its tier's defaults at creation, so a tenant never starts unlicensed or with an empty limit.
- A license that omits a limit resolves that limit from its tier's default; an explicit zero for built-in identities grants none, while the other limits must be at least one. A tenant with no license at all resolves entirely from the free-tier defaults.
- A per-tenant override always wins, and editing a tier default never rewrites an existing explicit tenant value: defaults apply to tenants created afterwards and to any limit a tenant does not override. Retroactively rewriting an existing license is never done.
- Platform admins edit all four limits on a tenant license and all four defaults per tier from the tenant console, which holds no hard-coded presets — so displayed and applied limits cannot drift.
- Support and operations can see a tenant's effective limit, its current usage, and whether the limit comes from the tier default or a tenant override.
- Reaching a quota blocks the corresponding action (inviting users, creating agent types, submitting executions, creating a built-in agent identity) with feedback naming the tier, limit, current usage, and upgrade path; one exhausted quota does not block unrelated actions. Removing a license returns the tenant to its tier's defaults rather than to nothing.

### Tenant Lifecycle
Tenants have a unique name and unique web address. Platform admins can create, edit, suspend (blocks sign-in and ends active sessions, no data loss), resume, and delete tenants (explicit confirmation; full data removal; the address becomes reusable). All lifecycle actions are auditable.

## Isolation Guarantees

Isolation is **strict**: every tenant is fully independent — no cross-tenant fallback, sharing, or visibility of business data, ever (see [Strict Tenant Isolation](strict-tenant-isolation.md)).

- **Everything is tenant-owned**: roles, agents, agent identities, MCP hubs and sessions, skills, SOPs, schedules, model configurations, conversations, execution logs, outputs, saved data, notifications, and API keys each belong to exactly one tenant and are filtered automatically in every list, search, and action. Lookups match the exact session tenant only — never shared or tenant-less rows.
- **Optimization belongs to the tenant**: optimization conversations, optimized plans, scripted artifacts, live-test approvals and their results, and the workspace's authoring/optimizer model choice are tenant-owned and tenant-scoped. A live test runs inside the session's tenant under the agent's identity; nothing crosses a workspace boundary.
- **Durable conversational work stays in-tenant**: the persisted activity state and the information kept to resume a paused turn contain status and coordination data only — never identity tokens, credentials, or other sensitive material — and a resumed turn stays inside its conversation's tenant and inside the existing service boundaries.
- **Strict permission containment**: any grant, including wildcards, applies only within the session's tenant — verified by automated containment tests.
- **Tenant-bound sessions**: a session created at one tenant's address is invalid everywhere outside that tenant.
- **Agent isolation**: agents execute only with their tenant's skills, tools, credentials, and identities; agent-to-agent messages cannot cross tenants.
- **API keys are tenant-bound**: a tenant's API key cannot access another tenant's resources.
- **Stored credentials are tenant-bound**: a protected tenant secret is readable only for the tenant and record that own it, so cross-tenant use is impossible by construction (see [Secret Protection](secret-protection.md)).
- **Operator limits**: platform admins manage tenant metadata and licenses but cannot browse tenant business data or alter a tenant root.
- **Auditable boundaries**: cross-tenant access attempts, root-protection violations, and quota events are recorded with tenant attribution and visible to the platform admin.
- **Fail-closed internal services**: internal endpoints between Control Center, Communication Hub, and Agent Runtime require a valid signed tenant context on every call; requests without one are rejected, never defaulted.
- **Per-tenant naming**: entity names and slugs — including MCP server slugs — are unique per tenant, not platform-wide.
- **No tenant-less data**: a one-time, idempotent migration adopted all legacy tenant-less (NULL-tenant) shared rows (data types, seeded skills, scheduled jobs, shared recipient groups) into the root tenant; re-running it makes no further changes, and the shared slot no longer exists as a concept.

## Acceptance Criteria

- With the switch off (default), all sign-in, UI, and feature behavior matches the single-tenant product exactly; all existing tests pass unchanged.
- With the switch on, an existing deployment is adopted as the root tenant with configuration and data intact and no identity-provider reconfiguration.
- A visitor can self-register, confirm their email address, and then reach a working tenant workspace as its root user, with no platform-admin action; duplicate registrations are blocked with a clear message.
- Self-serve registration creates the account, workspace and root membership but issues no session: the visitor is directed to check their email, and the account and workspace are unusable until the address is verified.
- An unverified account cannot sign in: submitting the correct password returns a distinct "email not verified" refusal that offers a resend, and grants no session and no workspace capability.
- The verification link is single-use, time-limited and bound to the registered address; successful verification enables sign-in immediately without a manual page reload, and a throttled resend is available from the check-email screen and from the sign-in refusal.
- When platform email is unavailable, registration is refused up front with one honest message for every visitor and nothing is written; no email-dependent step claims a message was sent or an address verified. Accounts that existed before verification shipped are treated as verified.
- A platform-issued user can recover a forgotten password from the sign-in page without administrator involvement; the confirmation is identical for a matching and a non-matching address (a federated-only address is directed to its identity provider), expired or already-used links are refused with a route to request a new one, and repeated requests are throttled.
- A completed reset signs out every session including the one it was performed in; a signed-in change signs out the account's other sessions and keeps the acting session; both send a password-changed notice, and a wrong current password is refused.
- A password change applies to the account everywhere it is used, across every workspace it belongs to, and the product says so before the change; completing a reset never bypasses verification.
- A workspace administrator can share a workspace-scoped sign-in link that shows the workspace name; an unknown or suspended workspace shows a clear "workspace not found" state with a way to sign in elsewhere, and a non-member is rejected.
- A user with one active membership enters it directly after signing in, a user with several chooses after entering credentials, and a user with none receives the no-access outcome; the intermediate selection step cannot be used to call product features and an expired one returns the user to sign-in.
- The verification message and landing page name the workspace and continue to that workspace's sign-in; verification still succeeds without the workspace parameter.
- Tenant settings, member invitations, member role and status changes, and the tenant's own identity-provider configuration can be managed conversationally by an authorized member, each change previewed and approved first; platform modules and platform settings are refused from a workspace session.
- Tenant root membership cannot be changed, demoted, or removed by anyone; attempts are rejected and audited.
- Inviting users, creating agent types, submitting executions, or creating a built-in agent identity beyond the tenant's tier quota is blocked with tier, limit, usage, and upgrade-path feedback; monthly executions reset at the start of each calendar month.
- Free, team and enterprise each resolve a default for users, agent types, monthly executions and built-in agent identities; the built-in identity defaults are 5, 25 and 100 respectively.
- A tenant created without a license receives an active license populated from its tier's defaults, editable from day one; a limit the license omits resolves from the tier default, an explicit zero for built-in identities grants none, and the other limits must be at least one.
- Editing a tier default applies to tenants created afterwards and to any limit a tenant does not override; existing explicit tenant values are never rewritten.
- The platform tenant console can edit all four limits on a tenant license and all four defaults per tier, and carries no hard-coded limit presets.
- Creating a built-in agent identity beyond the quota is blocked with tier, limit, usage and next-step feedback; deleting one releases its quota slot, and exhausting this quota blocks no unrelated action.
- No user, agent, or API key — through UI, API, agent execution, scheduling, notifications, or MCP tools — can read or write another tenant's data; attempts return "not found / permission denied" and are recorded as security-relevant audit events.
- Optimization artifacts (conversations, plans, live-test approvals and results, model choice) resolve only within their owning tenant, and a resumed conversational turn never crosses tenants.
- Everyone signs in via the unified workspace-address flow; non-members are rejected cleanly with "no access to this workspace".
- First OIDC sign-in with a default role configured auto-creates membership with that role; with no default role, first-time visitors are rejected without a membership being created.
- License changes take effect immediately; removing a license falls the tenant back to free-tier defaults.
- Suspended tenants are blocked at sign-in with active sessions ended; deletion removes all data and frees the address for reuse.

## Out of Scope

- Billing, payments, and self-service plan purchase (license assignment is manual; enforcement is in scope).
- Automatic tier upgrades based on usage, and retroactive rewriting of existing tenant licenses when a tier default changes.
- Per-tenant custom tiers beyond the three commercial tiers.
- Owning multiple tenants per user (limit fixed at one for now).
- Rate limiting beyond tier quotas; data residency customization; per-tenant dedicated infrastructure.
- Cross-tenant sharing, collaboration, or marketplaces; white-label branding beyond address and alias.
- Group-claim-to-role mapping, SCIM provisioning, and any separate platform login page or flow.
