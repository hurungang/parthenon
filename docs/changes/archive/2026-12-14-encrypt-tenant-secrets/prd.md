# Epic PRD: Encrypt Tenant Secrets

## Epic Overview

Parthenon holds the credentials that connect a tenant's workspace to systems the tenant does not own: MCP server and session API keys, OAuth client secrets, model-provider and decision-model API keys, identity-provider client secrets, agent identity OAuth tokens, and notification channel credentials. Today that protection is uneven. Some of these secrets are stored in a form that is readable in the database; confidential OAuth client secrets can still be stored in plaintext and can be handed back to a browser; and the one platform-wide protection key ships with a publicly known default that only has to be the right length. There is no separation between tenants in how a secret is protected, no way to rotate the key, no way to tell whether a stored value is protected at all, and therefore no way for the business to prove that tenant data privacy is being kept. A single database copy, backup, or read-only operator session is enough to expose credentials to other systems. This epic makes every tenant secret unreadable without a key held outside the database, binds each secret to the tenant and record that own it, adds a supported way to renew that protection without downtime, refuses to start in production on an unsafe key configuration, and stops secret values from ever being returned to a client — all without requiring tenants to re-enter the credentials they already have.

## Business Goals

- **Zero readable secrets at rest.** A full audit of every credential-bearing location reports zero plaintext values and zero values still in a legacy format after rollout.
- **Provable separation.** Zero successful decryptions across tenant boundaries, and zero successful reads using only a database copy without the external key — demonstrated, not asserted.
- **Rotation is routine.** The platform protection can be renewed at least once with zero downtime and zero lost configuration; a single tenant can be re-protected without disturbing others.
- **No secret ever leaves the server.** Every credential surface returns only a configured / not-configured indicator — measured across every secret-bearing API and screen.
- **Unsafe configuration cannot ship.** 100% of attempts to run production with an absent, placeholder, or weak protection key are refused at startup with an actionable message.
- **No regression in connectivity.** MCP tool calls, OAuth refresh, model and decision-model calls, identity provider sign-in, token refresh, and notification delivery keep succeeding at pre-change rates.

## Users & Personas

- **Tenant Administrators** — Configure MCP servers and sessions, model and decision providers, identity providers, notification channels and agent identities. They need to confirm a credential is in place without ever being shown it, and to trust that their credentials are not visible to platform staff or other tenants.
- **Tenant Business Owners / Data Owners** — Rely on the platform to hold credentials to *their* systems. Their need is contractual: a database compromise must not become a credential compromise.
- **Platform Operators** — Run and upgrade deployments. They need a safe deployment path, a rotation procedure, and clear refusal instead of silent misconfiguration.
- **Security, Risk & Compliance Stakeholders** — Need evidence that no plaintext secret remains, that tenants are separated, and that a lost or stolen backup is not a leak.
- **Integration Owners** — Set up OAuth-protected MCP servers and third-party providers. Their need is that a confidential OAuth client secret is protected to the same standard as an API key, and that rotating one does not expose it.
- **Platform Engineers / On-call** — Need decryption failures to be visible, attributable, and recoverable without a tenant-by-tenant incident.

## User Stories

- As a tenant administrator, I want the credentials I enter for my MCP servers, providers, identity providers and notification channels to be unreadable in the database, so that a copy of the database does not expose my accounts in other systems.
- As a tenant administrator, I want to see whether a credential is configured without ever being shown its value, so that I can confirm setup is complete without creating a new exposure.
- As a tenant administrator, I want my secrets to be readable only within my own workspace, so that another tenant — or someone holding only a database copy — cannot use them.
- As a tenant administrator, I want a rotated or replaced credential never echoed back to me or my colleagues, so that routine rotation does not leak the secret through a screen or an API response.
- As an integration owner, I want confidential OAuth client secrets for MCP servers and sessions protected exactly like API keys, so that adding an OAuth-protected server does not silently lower my security.
- As a tenant administrator, I want existing configurations to keep working when this ships, so that I do not have to re-enter every credential and re-test every integration.
- As a tenant administrator being onboarded, I want configuration carried into my new workspace to keep working, so that tenant creation does not break the integrations it adopts.
- As a platform operator, I want to renew the protection without downtime or data loss, so that I can respond to a suspected key compromise on my own schedule.
- As a platform operator, I want startup to refuse an unsafe protection key in production, so that we cannot run with an openly known default.
- As a security or compliance stakeholder, I want the platform to prove that no plaintext secret remains and that passwords are one-way, so that I can sign off on tenant data privacy.
- As a compliance stakeholder, I want destruction of the external key to make secrets unrecoverable by design, so that disposal and compromise scenarios behave predictably.
- As an on-call engineer, I want a tenant-scoped protection problem to be isolated and diagnosable, so that one tenant's incident does not become a platform outage.

## Acceptance Criteria

**Every tenant secret is unreadable at rest**
- All of the following are stored so they cannot be read without the external key: MCP server and MCP session credentials and API keys; OAuth client secrets for MCP servers and sessions; model-provider API keys; decision-model provider API keys; identity-provider client secrets; agent identity access and refresh tokens; notification channel credentials.
- After rollout, a content audit of every secret-bearing location reports no plaintext value and no value in the pre-change format.
- The audit is repeatable on demand and names each secret-bearing location as protected, so the claim can be evidenced rather than assumed.
- No unprotected duplicate of a secret is created elsewhere: an address or free-text setting that carries embedded credentials is rejected or stripped before it is stored.

**Passwords stay one-way — never reversible**
- User passwords are one-way hashed today and remain one-way hashed after this change. They are never encrypted, never decryptable, and never recoverable by the platform, its operators, or anyone holding the protection key.
- Agent and service API keys, invitation tokens, and other one-time credentials also remain one-way hashed.
- Password hashing, password policy, sign-in, and reset behaviour are untouched by this epic.

**Tenant separation is real and testable**
- A secret can only be read in the context of the tenant that owns it; an attempt to read it under another tenant fails and is surfaced as a security event, not a transient error.
- Someone holding only a database copy, without the external key, cannot read any secret — by direct query, or by copying a stored value into another record, another field, or another tenant's data.
- A protected value moved to a different tenant, record, or field does not decrypt.
- Configuration that predates tenancy, or that belongs to the platform scope, remains readable only in its original scope.
- Creating a tenant and adopting existing configuration re-protects those values for the new owner, so adopted integrations keep working and stay tenant-bound.

**Key custody, rotation, and recovery**
- The protection key is held outside the database. Destroying it makes every protected secret permanently unrecoverable, and the platform states this plainly instead of appearing to recover.
- Operators can renew the platform protection with zero downtime and no loss of configuration; integrations keep working throughout, and an interrupted renewal can be resumed safely rather than leaving mixed state.
- A single tenant's protection can be renewed without touching or interrupting other tenants.
- Production startup is refused, with an actionable message, when the protection key is missing, a known placeholder, or too weak. Non-production environments warn explicitly instead of silently accepting it.
- No secret, key, or key fragment is written to logs, error messages, audit records, exports, or telemetry.

**Secrets are never disclosed to clients**
- No API response, screen, export, notification, or agent-facing interface contains a secret value or a stored secret payload.
- Where a secret field exists, the client sees only a configured / not-configured indicator.
- A newly supplied or rotated secret is never echoed back in the response that accepted it.
- Saving a configuration form without re-entering a credential retains the stored credential rather than blanking it, and the outcome is still reported only as "configured".
- An authorised operator can confirm that fields are protected and whether protection is healthy, using existing System Config surfaces; no new screens are introduced.

**Compatibility and continuity**
- Every existing integration keeps working after rollout without re-entering credentials: MCP tool calls and OAuth refresh, model calls, decision-model calls, identity provider sign-in, agent identity token refresh, and notification delivery.
- Existing stored secrets are converted automatically and progressively — no manual data-entry step and no downtime window for the conversion.
- Genuine credential failures (revoked, expired, or withdrawn authorisation) still surface today's actionable re-authentication guidance; protection is never reported as the cause of a real credential problem.
- The configured / not-configured indicator pattern already used on most credential surfaces becomes the pattern everywhere.

**Trust boundary is unchanged and enforced**
- Only the Control Center can decrypt stored tenant secrets. Communication Hub may carry a short-lived resolved credential for a single tool call but never stores, caches, or persists one; agent runtime receives neither keys nor stored secrets. No secret reaches a browser, an agent prompt, or an execution log.

## Out of Scope

- Encrypting non-secret business content: prompts, system instructions, conversations, execution logs, agent outputs, saved agent data, uploaded files, and application logs.
- Encryption in transit (TLS), certificate issuance, and renewal of service or agent certificates — already covered elsewhere.
- Client-side or browser-side encryption, end-to-end encryption, and customer-managed keys.
- Procuring or integrating an external secret manager or cloud key service.
- Changing password hashing algorithms, password policy, multi-factor authentication, or session lifetimes.
- Rotating the tenant's own credentials at third-party vendors; this epic protects storage, not vendor-side credential lifecycle.
- Protecting Redis contents, filesystem caches, or certificate authority material stored on disk.
- A tenant self-service key management screen or per-tenant key controls beyond operator-driven renewal.
- Retroactive re-encryption of archived backups or historical database snapshots.

## Dependencies & Constraints

- **Operator key custody is a prerequisite.** An external protection key must be provisioned and held by the operator before deployment, with a documented custody and recovery process. Loss is unrecoverable by design, so custody discipline is a business dependency, not a technical detail.
- **Existing deployments already carry a protection key.** Rollout must remain compatible with secrets protected under the current key; no tenant may be forced to re-enter credentials.
- **Service separation is a top-priority rule.** Only the Control Center may connect to the database and decrypt stored secrets; agent runtime and communication hub must never hold keys or persisted secrets. Passing a short-lived resolved credential through Communication Hub for a single tool call remains an accepted, temporary exception. Any design that stores a key or a persisted secret outside Control Center is rejected.
- **Both tenancy modes must hold.** The guarantees apply with multi-tenancy disabled (single root workspace) and enabled, including configuration that carries no tenant assignment.
- **Conversion is one-way for affected data.** Rolling back to a pre-change build cannot read newly protected secrets; the rollback point and its consequences must be agreed with operations before rollout.
- **Performance must be measured, not assumed.** Protection overhead on tool calls, model calls, and token refresh must stay negligible and be verified under realistic load.
- **No new screens.** Any protection status must fit inside existing configuration surfaces.
- **Compliance sign-off.** Security and compliance stakeholders must review the audit evidence and key custody process before production go-live.
- **Progressive rollout is required.** Conversion must tolerate a mixed estate of old and new values without erroring, since a single release cannot convert large deployments atomically.
