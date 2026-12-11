# Secret Protection (Tenant Secrets at Rest)

## Overview

Parthenon holds the credentials that connect a tenant's workspace to systems the tenant does not own: MCP server and session API keys and OAuth client secrets, model-provider and decision-model API keys, identity-provider client secrets, agent identity tokens, and notification channel credentials. It also holds one platform-scoped credential — the platform email integration used for account-lifecycle mail, which belongs to platform settings rather than to any tenant. Secret Protection is the platform-level guarantee that covers all of them. Every one of these values is stored so that it cannot be read without a protection key held outside the database, and each value is readable only for the tenant and the exact record that own it — a database copy, a backup, or a read-only operator session reveals nothing usable. The protection can be renewed without downtime, production refuses to start on an unsafe key configuration, and no credential surface ever returns a secret value — only whether one is configured. User passwords are deliberately outside this mechanism: they remain one-way hashed and can never be read back by anyone, including the platform.

## Business Goals

- **Zero readable secrets at rest** — a full audit of every credential-bearing location reports no plaintext value and no value left in the old storage form after rollout.
- **Provable separation** — zero successful reads of a tenant secret from another tenant, another record, or a database copy held without the protection key; demonstrated rather than asserted.
- **Rotation is routine** — the platform protection can be renewed at least once with zero downtime and no lost configuration, and a single tenant can be re-protected without disturbing the others.
- **No secret ever leaves the server** — every credential surface reports only configured or not-configured, measured across every secret-bearing screen and response.
- **Unsafe configuration cannot ship** — production refuses to start with a missing, placeholder, or weak protection key, with an actionable message.
- **No regression in connectivity** — MCP tool calls, OAuth refresh, model and decision-model calls, identity provider sign-in, token refresh, and notification delivery keep succeeding at pre-change rates without tenants re-entering credentials.

## Who Uses It

- **Tenant Administrators** — configure MCP servers and sessions, providers, identity providers, notification channels, and agent identities. They need to confirm a credential is in place without being shown it, and to trust that it is not visible to platform staff or other tenants.
- **Tenant Business Owners / Data Owners** — rely on the platform to hold credentials to their own systems; a database compromise must not become a credential compromise.
- **Platform Operators** — need a safe deployment path, a renewal procedure, and a clear refusal instead of silent misconfiguration.
- **Security, Risk & Compliance Stakeholders** — need evidence that no plaintext secret remains, that tenants are separated, and that a lost backup is not a leak.
- **Integration Owners** — need a confidential OAuth client secret protected to the same standard as an API key.
- **Platform Engineers / On-call** — need protection failures to be visible, attributable to one tenant, and recoverable.

## What It Does

- Protects every tenant credential family under one guarantee: MCP server and session credentials and API keys (including OAuth client secrets entered at registration or captured during session authorisation), model-provider API keys, decision-model provider API keys, identity-provider client secrets, agent identity access and refresh tokens, and notification channel credentials. The same guarantee covers the platform email integration credential, which is bound to the platform settings record rather than to a tenant or a tenant record.
- Binds each protected value to the tenant and the exact record and field that own it. A value moved to another tenant, record, or field does not decrypt, and an attempt to read a secret under the wrong tenant is refused and surfaced as a security event rather than a transient error. Platform-scope values (the platform email integration) remain readable only in their original scope and are never adopted by, exported to, or listed for a tenant.
- Requires configuration that carries embedded credentials to be rejected or stripped before storage, so no unprotected duplicate of a secret is created in an address or free-text setting.
- Returns only a **configured / not-configured** indicator from every credential surface. A newly supplied or renewed secret is never echoed back, and saving a form without re-entering a credential retains the stored value instead of blanking it.
- Re-protects configuration adopted into a tenant when that tenant is created, so adopted integrations keep working and stay bound to their new owner.
- Renews protection platform-wide with zero downtime, resumable if interrupted, and per tenant without touching other tenants; integrations keep working throughout.
- Refuses production startup, with an actionable message, when the protection key is missing, a known placeholder, or too weak; non-production environments warn explicitly instead of silently accepting it.
- Converts existing stored secrets to the protected form automatically and progressively, with no re-entry step and no downtime window, tolerating a mixed estate of old and new values during rollout.
- Provides repeatable evidence: an on-demand audit enumerates every credential-bearing location and reports whether it holds protected values or values still in the legacy form.
- States plainly that the protection key is held outside the database and that destroying it makes every protected secret permanently unrecoverable — the platform does not appear to recover what it cannot.
- Keeps secrets out of every disclosure path: no API response, screen, export, notification, log, error message, audit record, or telemetry entry carries a secret, a key, or a key fragment.
- Keeps secrets out of conversation: no secret value ever reaches an assistant prompt or a conversation transcript, and one-time secret material (an agent API key, an agent client secret) is delivered only through the existing secure UI surface. An assistant transcript records the operation, its preview and its outcome — never the minted value.
- Preserves the trust boundary: only the Control Center can read stored tenant secrets. The Communication Hub may carry a short-lived resolved credential for a single tool call but never stores, caches, or persists one, and the Agent Runtime receives neither keys nor stored secrets.
- Leaves password hashing, password policy, sign-in, and reset behaviour untouched. Passwords are one-way hashed and never encrypted or recoverable; agent and service API keys, invitation tokens, and other one-time credentials remain one-way hashed as well.
- Introduces no new screens: whether a field is protected, and whether protection is healthy, is visible inside existing System Config surfaces.

## Key Concepts

- **Protected Secret**: A credential stored so it can only be read through the platform, for the owner that record belongs to — a tenant and record, or the platform settings record for the platform email integration — and never returned to a client in readable form.
- **Protection Key**: The single piece of secret material held outside the database that makes protected values readable. It is operator-custodied; losing it is unrecoverable by design.
- **Configured Indicator**: The only thing a credential surface reveals — whether a value is present. It never reveals the value, its length, or a fragment of it.
- **Tenant and Record Binding**: A protected value is readable only for the exact tenant, record, and field it was written for; copies of it elsewhere do not decrypt.
- **Protection Renewal**: The supported replacement of the platform protection without downtime, either platform-wide or for one tenant.
- **One-Way Credential**: A credential the platform hashes rather than protects — user and service passwords, agent and service API keys, and invitation tokens. The platform cannot read it back, so it is governed separately from protected secrets (see [API Key Management](api-key-management.md)).

## User Stories

- As a **tenant administrator**, I want the credentials I enter for MCP servers, providers, identity providers and notification channels to be unreadable in the database, so that a copy of the database does not expose my accounts in other systems.
- As a **tenant administrator**, I want to see whether a credential is configured without ever being shown its value, so that I can confirm setup without creating a new exposure.
- As a **tenant administrator**, I want my secrets readable only inside my own workspace, so that another tenant — or someone holding only a database copy — cannot use them.
- As a **tenant administrator**, I want a replaced credential never shown back to me or my colleagues, so that routine rotation does not leak it through a screen or a response.
- As an **integration owner**, I want confidential OAuth client secrets protected exactly like API keys, so that adding an OAuth-protected server does not lower my security.
- As a **tenant administrator**, I want my existing configurations to keep working when this ships, so that I do not have to re-enter every credential and retest every integration.
- As a **tenant being onboarded**, I want configuration carried into my new workspace to keep working, so that tenant creation does not break the integrations it adopts.
- As a **platform operator**, I want to renew the protection without downtime or data loss, so that I can respond to a suspected key compromise on my own schedule.
- As a **platform operator**, I want startup to refuse an unsafe protection key in production, so that we cannot run with an openly known default.
- As a **compliance stakeholder**, I want the platform to prove that no plaintext secret remains and that passwords are one-way, so that I can sign off on tenant data privacy.
- As a **compliance stakeholder**, I want destruction of the protection key to make secrets unrecoverable by design, so that disposal and compromise behaviour is predictable.
- As an **on-call engineer**, I want a tenant-scoped protection problem to be isolated and diagnosable, so that one tenant's incident does not become a platform outage.

## Acceptance Criteria

**Every tenant secret is unreadable at rest**
- MCP server and session credentials and API keys, OAuth client secrets for servers and sessions, model-provider and decision-model provider API keys, identity-provider client secrets, agent identity access and refresh tokens, notification channel credentials, and the platform email integration credential are all stored so they cannot be read without the protection key.
- After rollout, an audit of every credential-bearing location reports no plaintext value and no value still in the old storage form; the audit can be repeated on demand and names each location as protected, including the platform-scope email integration credential.
- No credential is stored a second time in an unprotected form: an address or free-text setting that carries embedded credentials is rejected or stripped before storage.

**Tenant separation is real and testable**
- A secret is readable only in the context of the tenant and record that own it; an attempt to read it under another tenant fails and is recorded as a security event, not a transient error.
- A protected value copied into another record, field, or tenant does not decrypt, and holding only a database copy — without the protection key — yields no secret.
- Configuration that predates tenancy, or that belongs to the platform scope, remains readable only in its original scope.
- Creating a tenant and adopting existing configuration re-protects those values for the new owner, so adopted integrations keep working and stay tenant-bound.

**Key custody, renewal, and recovery**
- The protection key is held outside the database; destroying it makes every protected secret permanently unrecoverable, and the platform states this plainly instead of appearing to recover.
- Operators can renew the platform protection with zero downtime and no loss of configuration; integrations keep working throughout, and an interrupted renewal can be resumed safely rather than leaving mixed state.
- A single tenant's protection can be renewed without touching or interrupting other tenants.
- Production startup is refused, with an actionable message, when the protection key is missing, a known placeholder, or too weak; non-production environments warn explicitly.
- No secret, key, or key fragment is written to logs, error messages, audit records, exports, or telemetry.

**Secrets are never disclosed to clients**
- No response, screen, export, notification, or agent-facing interface contains a secret value or a stored secret payload.
- Where a secret field exists, the client sees only a configured / not-configured indicator; a newly supplied or renewed secret is never echoed in the response that accepted it.
- Saving a configuration form without re-entering a credential retains the stored credential rather than blanking it, and the outcome is still reported only as "configured".
- No secret value reaches an assistant prompt or a conversation transcript; a credential-minting change is announced as "the secret is collected from the secure UI", and the transcript holds the operation, preview and outcome only.
- The platform email integration credential is reported only as configured, is preserved when its form is saved without re-entering it, and is covered by the audit's enumeration of credential-bearing locations.
- An authorised operator can confirm from existing System Config surfaces that fields are protected and whether protection is healthy; no new screens are introduced.

**Passwords stay one-way — never reversible**
- User passwords remain one-way hashed and are never encrypted, decryptable, or recoverable by the platform, its operators, or anyone holding the protection key.
- Agent and service API keys, invitation tokens, and other one-time credentials remain one-way hashed.
- Password hashing, password policy, sign-in, and reset behaviour are unchanged.

**Compatibility and continuity**
- Every existing integration keeps working after rollout without re-entering credentials: MCP tool calls and OAuth refresh, model calls, decision-model calls, identity provider sign-in, agent identity token refresh, and notification delivery.
- Existing stored secrets are converted automatically and progressively, with no manual data-entry step and no downtime window.
- Genuine credential failures (revoked, expired, or withdrawn authorisation) still surface today's actionable re-authentication guidance; protection is never reported as the cause of a real credential problem.

**Trust boundary is unchanged and enforced**
- Only the Control Center can read stored tenant secrets. The Communication Hub may carry a short-lived resolved credential for a single tool call but never stores, caches, or persists one; the Agent Runtime receives neither keys nor stored secrets.
- No secret reaches a browser, an agent prompt, or an execution log.

## Out of Scope

- Protecting non-secret business content: prompts, system instructions, conversations, execution logs, agent outputs, saved agent data, uploaded files, and application logs.
- Encryption in transit, certificate issuance, and renewal of service or agent certificates — covered elsewhere.
- Client-side encryption, end-to-end encryption, and customer-managed keys.
- Procuring or integrating an external secret manager or cloud key service.
- Changing password hashing, password policy, multi-factor authentication, or session lifetimes.
- Rotating a tenant's credentials at third-party vendors — this protects storage, not vendor-side credential lifecycle.
- Redis contents, filesystem caches, and certificate authority material stored on disk.
- A tenant self-service key-management screen or per-tenant key controls beyond operator-driven renewal.
- Retroactive re-protection of archived backups or historical database snapshots.

## Dependencies & Constraints

- **Operator key custody is a prerequisite.** The protection key must be provisioned and held by the operator before deployment, with a documented custody and recovery process; loss is unrecoverable by design, so custody discipline is a business dependency.
- **Existing deployments already carry a protection key.** Rollout must remain compatible with secrets protected under the current key; no tenant is forced to re-enter credentials.
- **Service separation is a top-priority rule.** Only the Control Center may connect to the database and read stored secrets; the Agent Runtime and Communication Hub must never hold keys or persisted secrets. Passing a short-lived resolved credential through the Communication Hub for a single tool call is an accepted, temporary exception.
- **Both tenancy modes must hold**, including configuration that carries no tenant assignment.
- **Conversion is one-way for affected data.** Rolling back to a pre-change build cannot read newly protected secrets; the rollback point and its consequences must be agreed with operations before rollout.
- **Overhead must be measured, not assumed**, on tool calls, model calls, and token refresh under realistic load.
- **Compliance sign-off** on the audit evidence and key custody process is required before production go-live.

## Multi-Tenancy Note

Secret Protection applies identically with multi-tenancy disabled (the deployment behaves as the root tenant's workspace) and enabled: in both cases a protected value belongs to exactly one tenant, is readable only in that tenant's context, and is re-protected for the new owner when configuration is adopted at tenant creation. The platform email integration credential follows the same protection standard while belonging to the platform settings record, so no tenant can read, change, or adopt it. Cross-tenant use is impossible by construction rather than by policy (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)).
