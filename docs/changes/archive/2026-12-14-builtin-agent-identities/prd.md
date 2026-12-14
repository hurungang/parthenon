# Epic PRD: Built-in Agent Identities

## Epic Overview

Parthenon's product direction is **bring your own identity provider (BYO-IdP)**: enterprise tenants connect their own OIDC provider, because an agent identity must be able to authenticate through to the tenant's own MCP servers and third-party APIs, and no enterprise will delegate that trust to a vendor-hosted identity provider. That direction is unchanged. Not every tenant has a provider available from day one, though: today every agent identity is an OIDC principal holding access and refresh tokens, so with no provider configured a tenant cannot create any agent identity at all — which breaks the core journey of *create an agent type → assign an identity → run an agent*. This epic introduces **built-in agent identities**: identities created and managed entirely inside Parthenon, holding no tokens and never expiring, with full parity in the permission model but no external authentication. The product states the capability difference factually and on demand, and leaves the choice of which identity kind to use to the tenant.

## Business Goals

- **Remove the setup blocker**: a tenant with no identity provider configured can complete the full create-agent-type → assign-identity → run-agent journey unassisted, with zero external setup.
- **Shorten time-to-first-value**: a new prospect reaches a first successful agent run within the first session, rather than waiting on an identity provider integration.
- **Make the difference clear without prescribing**: the capability difference between identity kinds is available where identities are created, but the product does not label either kind as evaluation-only or production — the tenant decides.
- **Keep governance consistent**: 100% of permission, assignment, logging and audit behaviour is shared with OIDC identities — no separate or weaker permission path is introduced.
- **Keep usage bounded and upgrade-driven**: a per-tenant quota (for example, 5 built-in identities on the free tier) caps usage, and every refusal of a further creation offers a clear upgrade or connect-your-provider next step.

## Users & Personas

- **Prospective Evaluator** — a trial user or tenant admin with no identity provider configured. Needs to see the product work end to end today, without a project or IT ticket.
- **Tenant Admin** — administers identities, roles and identity provider configuration inside one workspace. Needs built-in identities to be distinguishable at a glance and easy to retire once a provider is connected.
- **Agent Manager** — builds agent types and assigns identities. Needs an identity available immediately so an agent type can be completed and run.
- **Enterprise Security Architect / IT Owner** — decides whether the product may be trusted with production identity. Needs assurance that built-in identities cannot be used where real credentials or pass-through authentication are required, and that the platform will not quietly become their identity provider.
- **Platform Admin / Seller** — runs the commercial relationship. Needs a self-serve trial path and a clear, low-friction upgrade conversation.

## User Stories

- As a **prospective evaluator with no identity provider**, I want to create a working agent identity without leaving the product, so that I can evaluate a complete agent run on my first day.
- As a **tenant admin**, I want to see the limitation of a built-in identity when I ask for it, so that I can make an informed choice without being pushed toward a decision.
- As an **agent manager**, I want to assign a role to a built-in identity exactly as I would to any other identity, so that I do not have to learn a second permission model.
- As a **tenant admin**, I want built-in identities to show up in execution logs and audit history like any other identity, so that I can still trace who did what.
- As a **tenant admin**, I want to be stopped from creating more built-in identities than my tier allows, with a message that tells me my tier, my limit, my usage and how to proceed, so that I am never left guessing.
- As a **prospective evaluator running an agent**, I want to be told before a run starts that a tool needs my own identity credentials, rather than watching a run fail partway through, so that I understand exactly when connecting my provider becomes necessary.
- As a **tenant admin**, I want a route to connect my own identity provider from the same area, so that I can move to one whenever it suits me.
- As an **enterprise security owner**, I want certainty that built-in identities cannot be used for pass-through authentication to my MCP servers or third-party APIs, so that I can approve an evaluation without weakening my security posture.
- As a **tenant admin**, I want built-in identities to be free of token expiry, refresh and re-authentication duties, so that a trial is never interrupted by credential housekeeping.
- As an **existing customer using my own provider**, I want nothing about my identities or their token behaviour to change, so that this epic is invisible to me.

## Acceptance Criteria

**Provider-free creation**

- A tenant admin with no identity provider configured can create a built-in agent identity, assign it an agent role, bind it to an agent type, and run that agent successfully against a tool that uses platform-held credentials.
- The creation screen shows a single, unobtrusive information bar titled "Limitations of built-in agent identity". The detail is available on demand: a help affordance opens one dialog stating that the identity holds no credentials and cannot authenticate to MCP servers or third-party APIs that require per-identity credentials, contrasted factually with an identity provider identity.
- The product does not label built-in identities as evaluation-only or identity-provider identities as production or recommended; the choice is left to the tenant. A route to identity-provider configuration is available but is not presented as a directive.
- The identity list distinguishes built-in identities from provider-backed identities at a glance.

**Capability parity**

- A built-in identity can be assigned agent roles and bound to agent types exactly as a provider-backed identity can, with no separate flow and no reduced capability.
- Permission resolution for a built-in identity follows the same identity → role → permission chain as any other identity.
- A built-in identity appears in execution logs and audit history with the same detail as a provider-backed identity.
- An attempt to use a role binding or agent type that a built-in identity is not entitled to is refused with the same message a provider-backed identity would receive.

**Deliberate limitations**

- A built-in identity holds no tokens and never expires; no token refresh, re-authentication or token-health warning is shown for it anywhere in the product.
- Tools that rely on platform-held credentials (server API keys or static session credentials) run normally under a built-in identity.
- Where a tool or connection requires per-identity credentials, the attempt is refused **up front with an explanation** — before the run starts — rather than failing partway through, and the explanation names the requirement and points to connecting the tenant's own provider.

**Quota and error handling**

- Creating built-in identities beyond the tenant's tier limit is refused, and the refusal states the tier, the limit, current usage and the next step (upgrade or connect your own provider).
- The quota message is actionable rather than generic: a user reading it knows exactly which action will unblock them.
- Exhausting the built-in identity quota does not block any unrelated action in the workspace.
- Invalid input (for example, a name that already exists or a required field left empty) is rejected with a clear, specific message.

**Identity management lifecycle**

- A created identity appears in the identity list immediately with all entered details shown correctly.
- The identity counts and summaries shown alongside the list reflect the new identity without a page reload.
- Editing a built-in identity (for example, its role assignments) opens pre-filled with current values, saves successfully, and the identity list reflects the change without a manual page reload.
- Both retiring and deleting a built-in identity require a confirmation step, but they differ in outcome: **deleting** removes the identity from the list, frees its quota slot and makes the name available again, and is refused while an agent type still references it; **retiring** keeps the identity in the list as Deprovisioned, retains its execution and audit history, and prevents it from being newly bound to an agent type.
- After deleting a built-in identity, a new one can be created with the same name — confirming the deletion was real rather than a hidden record — and the quota in use is released.
- While any agent type still uses a built-in identity, deleting it is refused with a clear explanation naming what must be re-pointed first; retiring (deprovisioning) it is always available and preserves its history in execution and audit records, whereas a successful deletion frees its quota slot and makes its name available again.
- Deleting or retiring a built-in identity does not disturb any provider-backed identity.

**No regression**

- Existing provider-backed agent identities keep their current behaviour in full: token refresh, token-health states, token-expiry warnings and re-authentication are unchanged.
- Human (platform-issued) user identities are unaffected by this epic.
- Built-in identities remain strictly contained within their owning tenant; no identity, role or log entry is visible to another tenant.

## Out of Scope

- Hosting, operating or provisioning an identity provider for tenants, including any Keycloak administration integration.
- Per-tenant identity provider realms.
- Issuing tokens, credentials or OAuth clients for built-in identities.
- Automated migration of built-in identities into a tenant's identity provider.
- Password reset for human identities (separate change).
- Multi-factor authentication.
- Using built-in identities for pass-through authentication to MCP servers or third-party APIs (explicitly not a goal).
- Backup or disaster-recovery guarantees for built-in identities as production principals.

## Dependencies & Constraints

- **Product direction is unchanged**: BYO-IdP remains the supported path for external authentication. Built-in identities are not presented as evaluation-only or production; the product states the capability difference and leaves the choice to the tenant.
- **The permission model must stay shared**: any capability available to a provider-backed identity that is withheld from a built-in identity is a deliberate, documented exception — not a side effect.
- **Visibility of credential requirements**: the platform must know, before a run starts, whether a tool or connection needs per-identity credentials, otherwise the "refuse up front" commitment cannot be honoured and the evaluation experience degrades into unexplained failures.
- **License tiers must carry a built-in identity quota** per tier, with free-tier defaults of the same order as existing free-tier limits (users, agent types, monthly executions), so that quota feedback is consistent with the rest of the product.
- **Commercial alignment**: sales and support material describes the capability difference (no credentials, no external authentication) rather than prescribing which identity kind to use.
- **Strict tenant isolation**: a built-in identity belongs to exactly one tenant and grants nothing outside it.
