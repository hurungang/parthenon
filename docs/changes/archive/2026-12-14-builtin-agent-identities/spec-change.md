# Spec Change: Built-in Agent Identities

## Affected Spec Areas

| Spec Area | Master Doc | Nature of Change |
|---|---|---|
| Agent identity management | `docs/master/product/features/agent-identity.md` | New identity class alongside OIDC principals; edition to identity lifecycle, token-health and authentication limits |
| License tiers & quotas | `docs/master/product/features/multi-tenancy.md` | New per-tenant quota dimension for built-in identities, with tier-based limits and upgrade feedback |
| Platform identity foundation | `docs/master/product/features/foundation-platform.md` | Agent identity is no longer unconditionally provider-dependent; built-in identities join the credential model |
| Token expiry alerting | `docs/master/product/features/token-expiry-alerting.md` | Built-in identities explicitly excluded from token-health states and expiry warnings |

## New Capabilities

### Built-in agent identities
A tenant can create agent identities that live entirely inside Parthenon with no external identity provider. They are immediately usable for assigning agent roles, binding to agent types, and running agents, so a tenant can complete the end-to-end journey before any provider integration work.

### Token-free identity lifecycle
Built-in identities hold no tokens and never expire. There is no refresh cycle, no re-authentication step and no token-health state for them — the operational burden of credential housekeeping is absent by design, because there are no credentials to hold.

### On-demand limitation guidance at creation
The built-in identity creation screen shows a single, unobtrusive information bar titled "Limitations of built-in agent identity". A help affordance opens one dialog with the factual difference between the two identity kinds: no credentials and no external authentication for built-in identities, versus provider-issued credentials and pass-through authentication for identity-provider identities. Neither kind is labelled evaluation-only or production, and a route to provider configuration is available without being presented as a directive.

### Up-front refusal where per-identity credentials are required
Where a tool or connection needs credentials belonging to the identity rather than to the platform, use of a built-in identity is refused before the run starts, with an explanation naming the requirement and pointing to connecting the tenant's own provider — instead of failing mid-run.

### Built-in identity quota
A per-tenant limit on built-in identities, set by license tier (free-tier default of the same order as the existing free-tier limits). Creation beyond the limit is refused with tier, limit, current usage and the next step. Unrelated workspace actions are unaffected.

## Modified Capabilities

| Capability | Master Doc | Before | After |
|---|---|---|---|
| Agent identity types | `agent-identity.md` | An agent identity is an OIDC principal with access/refresh tokens; with no provider configured no identity can be created | Two identity classes: provider-backed (tokens, refresh, token health) and built-in (no tokens, never expire). With no provider configured, an agent identity can still be created |
| Provider-free readiness | `agent-identity.md` | Identity creation is blocked by the absence of an identity provider; the create-agent-type → assign-identity → run-agent journey cannot start | The journey completes with no provider configured, for tools that use platform-held credentials |
| Authentication scope | `agent-identity.md` | Every agent identity can authenticate through to the tenant's own MCP servers and third-party APIs | Pass-through authentication is a property of provider-backed identities only; built-in identities are internal authorization principals |
| Permission model | `agent-identity.md` | Identity → role → permission resolution applies to OIDC identities | Unchanged chain, unchanged semantics — now also applied to built-in identities with full parity (roles, agent-type binding, execution logs, audit history) |
| Token health states | `agent-identity.md` | Every identity exposes valid / expiring / expired and appears in dashboard token-expiry warnings | Applies to provider-backed identities only; built-in identities expose no token state and never generate an expiry warning |
| Quota enforcement | `multi-tenancy.md` | Quotas on users, agent types and monthly executions, enforced at the corresponding action | Additional quota on built-in agent identities, enforced at creation, using the same structured tier/limit/usage/upgrade feedback and the same "one exhausted quota does not block unrelated actions" rule |
| Agent identity provider dependency | `foundation-platform.md` | Agent identity is sourced from an OIDC provider, configured independently of the user provider | Provider-backed identities remain the external-authentication path; built-in identities provide provider-independent agent authorization, without altering the human identity model or the super-admin break-glass account |
| Token expiry alerting | `token-expiry-alerting.md` | Token-expiry warnings target identities on the identity pages for remediation | Built-in identities are excluded from all token-expiry surfaces; provider-backed identity alerts and their remediation path are unchanged |

## Removed Capabilities

None. No user-facing capability is withdrawn. Specifically preserved without change:

- Provider-backed agent identity behaviour, including token refresh, token-health states, expiry warnings and re-authentication.
- Human (platform-issued) user identity and sign-in.
- The recommendation and configuration path for connecting a tenant's own identity provider.

## Spec Update Instructions

- **`docs/master/product/features/agent-identity.md`**
  - Add a "Built-in agent identities" section: purpose, no tokens, never expire, full permission parity, no pass-through authentication.
  - Update the overview so agent identity management no longer reads as unconditionally OIDC-dependent.
  - Add user stories for the no-provider journey and for the up-front refusal where per-identity credentials are required.
  - Add acceptance criteria: journey completion without a provider against a platform-credentialed tool; an on-demand limitations dialog at creation; role assignment parity; execution-log and audit parity; no token-health state; refusal before a run, not during one; neither identity kind labelled evaluation-only or production.
  - Mark the token-health-state section as applying to provider-backed identities only.
  - Extend Out of Scope: no IdP hosting/provisioning, no per-tenant realms, no token issuance for built-in identities, no automated migration to a provider, no MFA, no password reset.
  - Add the constraint that the product states the capability difference factually and leaves the choice of identity kind to the tenant.

- **`docs/master/product/features/multi-tenancy.md`**
  - Add the built-in agent identity quota to the License Tiers & Quotas capability, including the free-tier default.
  - Add it to the quota feedback wording (tier, limit, usage, upgrade path) and to the "one exhausted quota does not block unrelated actions" statement.
  - Add a user story and acceptance criteria for quota refusal and quota release on deletion.
  - Reflect the quota dimension wherever the tier limits are summarised.

- **`docs/master/product/features/foundation-platform.md`**
  - Adjust the identity paragraphs so provider-backed identities are the external-authentication path and built-in identities are described as a provider-independent identity class, without prescribing which to use.
  - Add a key concept entry distinguishing provider-backed from built-in agent identities.
  - State explicitly that the human identity model, the user identity provider and the super-admin account are unchanged.

- **`docs/master/product/features/token-expiry-alerting.md`**
  - Add a scope note that built-in identities carry no tokens and therefore never appear in expiry warnings, dashboards or identity remediation lists.

- **`docs/master/ux/` prototype**
  - Identity list: built-in vs provider-backed distinction.
  - Built-in identity creation screen: a single limitations bar with an on-demand help dialog; no evaluation/production labelling; route to provider configuration.
  - Quota refusal message; up-front per-identity-credential refusal message.

- **Consistency pass after merge**
  - Ensure every place that describes "agent identity" either covers both classes or explicitly names the class it means.
  - Ensure no surface implies built-in identities can authenticate to external systems.
