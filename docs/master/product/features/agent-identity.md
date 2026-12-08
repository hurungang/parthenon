# Agent Identity Management (Business Overview)

## Overview
Agent identity management in Parthenon is centralized in the Control Center as a core service-segregation control. Agents are never issued identity tokens directly. Internal Agent Runtime instances authenticate via unique certificates, while external third-party agents authenticate via API keys. Both paths resolve to a bound agent identity and role, with token lifecycle and authorization governance remaining outside runtime execution surfaces. This model protects sensitive identity material, reduces privilege overlap between internal services, and provides a single audit trail for identity-related decisions and outcomes.

Agent identity is no longer unconditionally dependent on an external identity provider. There are two identity kinds. A **provider-backed** identity is a first-class OIDC principal in the tenant's own identity provider, holding provider-issued credentials that let it authenticate through to the tenant's MCP servers and third-party APIs; this remains the path for external authentication (bring your own identity provider). A **built-in** identity is created and managed entirely inside Parthenon: it holds no credentials, never expires, and acts purely as an internal authorization principal with full permission parity. A tenant with no identity provider configured can therefore create an identity, assign it a role, bind it to an agent type, and run the agent. The product states the capability difference and leaves the choice of identity kind to the tenant.

## Business Goals
- Centralize agent identity management to eliminate credential exposure in runtime environments
- Provide a single audit trail for all identity-related operations and decisions
- Enable security administrators to audit and revoke agent identities from one place
- Decouple identity lifecycle from agent execution surfaces
- Remove the setup blocker: a tenant with no identity provider configured completes the create-agent-type → assign-identity → run-agent journey unassisted, with zero external setup
- Shorten time-to-first-value: a new tenant reaches a first successful agent run in its first session rather than waiting on an identity provider integration
- Keep governance consistent: permissions, role assignment, agent-type binding, execution logging and audit behave identically for both identity kinds

## User Stories
- As a **security administrator**, I want to view and revoke agent identities centrally so that I can respond to security incidents without touching individual runtime instances.
- As a **platform operator**, I want agent identity tokens to be managed automatically so that I never need to handle or distribute credentials manually.
- As a **compliance officer**, I want to review audit logs of all identity operations so that I can demonstrate boundary enforcement during audits.
- As a **platform administrator**, I want to create an API key bound to an existing agent identity and role so that a third-party agent can securely connect to Parthenon.
- As a **platform administrator**, I want to revoke an API key so that I can immediately terminate access for a compromised or decommissioned integration.
- As a **prospective evaluator with no identity provider**, I want to create a working agent identity without leaving the product, so that I can evaluate a complete agent run on my first day.
- As a **tenant admin**, I want to see the limitation of a built-in identity when I ask for it, so that I can make an informed choice without being pushed toward a decision.
- As an **agent manager**, I want to assign a role to a built-in identity exactly as I would to any other identity, so that I do not have to learn a second permission model.
- As a **tenant admin**, I want built-in identities to show up in execution logs and audit history like any other identity, so that I can still trace who did what.
- As a **tenant admin**, I want to be stopped from creating more built-in identities than my tier allows, with a message that tells me my tier, my limit, my usage and how to proceed, so that I am never left guessing.
- As a **tenant admin**, I want built-in identities to be free of token expiry, refresh and re-authentication duties, so that an evaluation is never interrupted by credential housekeeping.
- As a **prospective evaluator running an agent**, I want to be told before a run starts that a tool needs my own identity credentials, rather than watching a run fail partway through, so that I understand exactly when connecting my provider becomes necessary.
- As an **existing customer using my own provider**, I want nothing about my identities or their token behaviour to change, so that this capability is invisible to me.

## Acceptance Criteria
- Agent identities are managed centrally and never distributed to agent runtimes
- Internal agent instances are authenticated using unique certificates; external agents authenticate via API keys
- API keys are bound to an existing agent identity and role, with the chain API key → agent identity → agent role → permissions
- All identity operations — including API key creation and revocation — are logged for compliance and audit
- Token refresh and authorization are handled automatically by the Control Center
- Non-approved internal identity access paths are denied by default
- An identity's role assignments can be changed through conversation with the same permission enforcement as the UI, and the change is applied only after the preview is approved
- Optimization runs under the agent's own identity and role, with no separate optimizer identity or role to create, review, or revoke
- A tenant admin with no identity provider configured can create a built-in agent identity, assign it an agent role, bind it to an agent type, and run that agent successfully against a tool that uses platform-held credentials
- The creation screen shows a single, unobtrusive information bar titled "Limitations of built-in agent identity"; a help affordance opens one dialog stating that the identity holds no credentials and cannot authenticate to MCP servers or third-party APIs that require per-identity credentials, contrasted factually with a provider-backed identity
- Neither identity kind is labelled evaluation-only, production, or recommended; a route to identity-provider configuration is available but is not presented as a directive
- The identity list distinguishes built-in identities from provider-backed identities at a glance
- A built-in identity can be assigned agent roles and bound to agent types exactly as a provider-backed identity can, with no separate flow and no reduced capability; permission resolution follows the same identity → role → permission chain
- A built-in identity appears in execution logs and audit history with the same detail as a provider-backed identity, and an attempt to use a role binding or agent type it is not entitled to is refused with the same message a provider-backed identity would receive
- A built-in identity holds no tokens and never expires; no token refresh, re-authentication, or token-health warning is shown for it anywhere in the product
- Where a tool or connection requires per-identity credentials, use of a built-in identity is refused up front with an explanation — before the run starts — naming the requirement and pointing to connecting the tenant's own provider
- Creating built-in identities beyond the tenant's tier limit is refused with the tier, the limit, current usage and the next step (upgrade or connect your own provider); exhausting this quota blocks no unrelated action
- Invalid input (for example, a duplicate name or a required field left empty) is rejected with a clear, specific message
- A created identity appears in the identity list immediately with all entered details correct, and the identity counts and summaries beside the list reflect it without a page reload
- Editing a built-in identity (for example, its role assignments) opens pre-filled with current values, saves successfully, and the identity list reflects the change without a manual page reload
- Deleting a built-in identity requires confirmation, removes it from the list, frees its quota slot and makes the name available again, and is refused while an agent type still references it with a message naming what must be re-pointed first
- Retiring a built-in identity requires confirmation, keeps it in the list as Deprovisioned, retains its execution and audit history, and prevents it from being newly bound to an agent type
- After deleting a built-in identity, a new one can be created with the same name, proving the deletion was real and that the quota slot was released
- Deleting or retiring a built-in identity does not disturb any provider-backed identity, and provider-backed identities keep token refresh, token-health states, expiry warnings and re-authentication in full
- Built-in identities remain strictly contained within their owning tenant; no identity, role or log entry is visible to another tenant

## Key Principles
- Agent identities are managed centrally and never distributed to agent runtimes
- Internal Agent Runtime instances are authenticated using unique certificates
- External third-party agents are authenticated using API keys, which are bound to an existing agent identity and role
- The binding chain is: API key → agent identity → agent role → permissions — the API key inherits the full permission set of the bound role
- All identity operations are logged for compliance and audit
- Token refresh and authorization are handled automatically by the Control Center
- Sensitive identity handling remains segregated from runtime execution surfaces
- Non-approved internal identity access paths are denied by default
- An agent identity is one of two kinds — provider-backed or built-in — and both use the same permission model; the kind decides whether the identity holds credentials, not what it is allowed to do
- Bring your own identity provider remains the supported path for external authentication; built-in identities are described by what they can and cannot do, never endorsed or discouraged
- Stored provider-backed credentials (access and refresh tokens) are covered by the platform's [Secret Protection](secret-protection.md) guarantee: protected at rest, tenant-bound, and never returned to a client

## User Impact
- Security administrators can audit and revoke agent identities centrally
- Platform operators do not manage or distribute identity tokens
- Compliance officers can demonstrate boundary enforcement using evidence of permitted and blocked identity access paths
- Platform administrators can sign in / provision a new agent identity inline from the Agent Management Panel while configuring an agent; this reuses the existing identity sign-in/provisioning flow and does not change standalone identity management behaviour
- Agent identity role assignments can also be managed conversationally through the Control Center Assistant, at the same parity as the identity editor (additive assignment, no removal by silent omission), with a preview and approval before anything changes
- Optimization introduces **no** new agent identity, role, or permission: the optimizer acts with exactly the agent's existing identity, role, and tool permissions and can never act more broadly, so governing the agent is enough to govern its optimization
- A tenant with no identity provider can complete its first agent run using a built-in identity, and can move to provider-backed identities whenever it connects its own provider
- Built-in identities carry no credential housekeeping: no token refresh, no re-authentication, and no token-health warning to act on

## Identity Kinds: Provider-Backed and Built-in

- **Provider-backed identity** — the external-authentication path. A first-class OIDC principal in the tenant's own identity provider, holding provider-issued credentials that let it authenticate to the tenant's MCP servers and third-party APIs. It exposes refresh-token health and expiry warnings, renews automatically, and can be re-authenticated when its provider discards the refresh token. Bring your own identity provider remains the supported path for this, and its behaviour is unchanged.
- **Built-in identity** — created and managed entirely inside Parthenon, with no external identity provider involved. It holds no credentials and never expires, so there is no refresh cycle, no re-authentication step, and no token-health state. It is an internal authorization principal only: it cannot authenticate through to an MCP server or third-party API that requires per-identity credentials. Where such a requirement exists, a built-in identity is refused before the run starts with an explanation that names the requirement and points to connecting the tenant's own provider.
- **Shared governance.** Roles, agent-type binding, permission resolution, execution logging, audit history and refusal messages are identical for both kinds. No capability is silently weaker for a built-in identity, and any difference is a deliberate, documented limitation of external authentication.
- **Lifecycle.** Both kinds are listed, editable and auditable in one place, with the kind visible at a glance. A built-in identity can be deleted (its quota slot is released and its name freed) or retired to Deprovisioned (its history is retained and it can no longer be newly bound to an agent type); deletion is refused while an agent type still references it. Provider-backed retirement and token actions are unchanged.
- **Choice, not prescription.** The product states the capability difference factually where identities are created and leaves the choice of kind to the tenant; it does not label either kind as evaluation-only or production.

Built-in identities are per-tenant by design: they are owned by one tenant, grant nothing outside it, and are capped by the tenant's tier quota (see [Multi-Tenancy](multi-tenancy.md)).

## Token Health States

For **provider-backed identities only**, each identity exposes a visible **refresh-token** health state: **valid**, **expiring within 7 days**, or **expired**, and the identity list shows the refresh-token expiry explicitly. Access tokens renew automatically, so an expired access token alone is not an alert; an identity with no refresh token falls back to its access-token expiry. Identity pages serve as the remediation target for dashboard token-expiry warnings — an administrator clicking a dashboard warning lands here to refresh/re-authenticate the identity. Warnings clear automatically once the refresh token is refreshed. Built-in identities hold no tokens, never expire, and therefore have no health state and never appear in these warnings (see [Token Expiry Alerting](token-expiry-alerting.md)).

## Out of Scope
- Technical implementation details, code, or architecture diagrams
- Legacy identity management models without certificate-based security
- Hosting, operating or provisioning an identity provider for tenants, including any bundled-provider administration integration
- Per-tenant identity provider realms
- Issuing tokens, credentials or OAuth clients for built-in identities
- Automated migration of built-in identities into a tenant's identity provider
- Password reset for human identities, and multi-factor authentication
- Using built-in identities for pass-through authentication to MCP servers or third-party APIs — explicitly not a goal
- Backup or disaster-recovery guarantees for built-in identities as production principals

## Dependencies & Constraints
- Requires Control Center for identity, certificate, and API key management
- Provider-backed identities rely on the tenant's OIDC-compliant identity provider; built-in identities require no provider at all
- Requires clear service-boundary governance between runtime and control surfaces
- API keys require existing agent identities and roles to be provisioned before binding
- All changes must comply with Parthenon’s security and audit conventions
- The permission model must stay shared: any capability available to a provider-backed identity but withheld from a built-in identity is a deliberate, documented exception — not a side effect
- The platform must know before a run starts whether a tool or connection needs per-identity credentials, otherwise the up-front refusal becomes an unexplained mid-run failure
- A built-in identity quota must exist per license tier (see [Multi-Tenancy](multi-tenancy.md)), with a free-tier value of the same order as the other free-tier limits, so quota feedback is consistent across the product
- Product direction is unchanged: bring your own identity provider remains the supported external-authentication path, and commercial material describes the capability difference rather than prescribing which kind to use

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md)), agent identities and their credentials are tenant-owned: an identity authenticates and acts only within its owning tenant, cross-tenant agent messaging is prohibited, and creating built-in identities counts against that tenant's tier quota. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
