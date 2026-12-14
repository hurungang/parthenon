# Spec Change: Encrypt Tenant Secrets

## Affected Spec Areas

**Product**
- [docs/master/product/features/mcp-hub.md](../../master/product/features/mcp-hub.md) — server and session credentials, OAuth client secrets, session authorisation capture.
- [docs/master/product/features/model-configurations.md](../../master/product/features/model-configurations.md) — provider API keys, base addresses.
- [docs/master/product/features/decision-model-providers.md](../../master/product/features/decision-model-providers.md) — decision provider API keys.
- [docs/master/product/features/identity-provider-setup.md](../../master/product/features/identity-provider-setup.md) — client secrets, secret indicators in configuration.
- [docs/master/product/features/agent-identity.md](../../master/product/features/agent-identity.md) — identity access and refresh tokens.
- [docs/master/product/features/notification-integration.md](../../master/product/features/notification-integration.md) — channel credentials.
- [docs/master/product/features/api-key-management.md](../../master/product/features/api-key-management.md) — the one-way hashed class, kept explicitly distinct from reversible protection.
- [docs/master/product/features/strict-tenant-isolation.md](../../master/product/features/strict-tenant-isolation.md) and [multi-tenancy.md](../../master/product/features/multi-tenancy.md) — tenant binding of secrets, data adoption.
- [docs/master/product/features/foundation-platform.md](../../master/product/features/foundation-platform.md) — new platform-level data protection guarantee.

**Architecture / Data Model**
- [docs/master/architecture/security/](../../master/architecture/security/) — secret protection and key custody; who may read a tenant secret.
- [docs/master/architecture/modules/control-center/](../../master/architecture/modules/control-center/) and [modules/mcp-hub/](../../master/architecture/modules/mcp-hub/) — where protection is applied and where it must not be bypassed.
- [docs/master/data-model/modules/security/](../../master/data-model/modules/security/) and [modules/tenancy/](../../master/data-model/modules/tenancy/) — tenant protection state as a business attribute.

**Technology**
- [docs/master/technology/modules/](../../master/technology/modules/) — `mcp-hub`, `agents`, `identity`, `notifications`, `decision-tools`, `foundation`, `multi-tenancy`.

**Deployment & Operations**
- [docs/master/deployment/environment-variables.md](../../master/deployment/environment-variables.md), [database-migrations.md](../../master/deployment/database-migrations.md), [first-time-deployment.md](../../master/deployment/first-time-deployment.md), [rollback.md](../../master/deployment/rollback.md).
- [docs/master/operations/runbooks/](../../master/operations/runbooks/) — startup validation, credential errors; new rotation and lost-key runbooks.
- [docs/master/operations/monitoring.md](../../master/operations/monitoring.md) and [logging-security.md](../../master/operations/logging-security.md) — protection health signals and safe logging.

**QA**
- [docs/master/qa/test-plans/](../../master/qa/test-plans/) — secret protection scenarios.

## New Capabilities

- **Platform-wide secret protection at rest.** Every tenant credential family is stored unreadable without the external key: MCP server/session credentials and API keys, OAuth client secrets, model and decision provider API keys, identity provider client secrets, agent identity tokens, notification channel credentials.
- **Tenant-bound protection.** Each protected value is readable only for the tenant and record that own it; cross-tenant, cross-record, and cross-field reuse is detectable and refused.
- **Protection lifecycle for operators.** Provision, verify, and renew protection — platform-wide renewal with zero downtime, plus per-tenant renewal that leaves other tenants untouched and an interrupted renewal resumable.
- **Evidence of protection.** An on-demand audit enumerates every secret-bearing location and reports whether it holds protected or legacy values, giving the business a repeatable proof that no plaintext remains.
- **Refusal of unsafe configuration.** Production startup is refused for a missing, placeholder, or weak protection key, with an actionable message; non-production warns.
- **Secret status without secret disclosure.** Every credential surface exposes only configured / not-configured, including OAuth client secrets for MCP servers and sessions.
- **Automatic conversion of existing secrets.** Stored legacy values are re-protected progressively with no tenant re-entry and no downtime window.
- **Predictable destruction semantics.** Losing the external key makes protected secrets permanently unrecoverable, stated explicitly rather than silently degrading.

## Modified Capabilities

| Capability | Before | After |
|---|---|---|
| Identity provider configuration read | A configuration response included the stored protected client-secret payload alongside other settings | The response carries a client-secret *configured* indicator and no secret payload of any kind |
| MCP server OAuth configuration | The OAuth configuration was returned whole to the browser, and could include the client secret | Only non-secret OAuth parameters are returned; the client secret is reduced to a configured indicator |
| Confidential OAuth client secret storage | A client secret entered at server registration, or captured during a session authorisation, was kept in plaintext next to token endpoint and client id | The client secret is treated as a tenant secret like any other: unreadable at rest, tenant-bound, and never returned |
| Protection key lifecycle | One platform-wide key with a published placeholder default, validated only for length, and no renewal path | Key must be operator-supplied; absent, placeholder, or weak keys refuse production startup; supported renewal path exists |
| Tenant boundary of a stored secret | Any stored protected value could be read by the platform regardless of ownership, and values were interchangeable between rows, fields, and tenants | Reading is bound to the owning tenant and the exact record and field; cross-boundary reuse fails and is flagged as a security event |
| Tenant creation and data adoption | Adopted configuration moved with its existing protection, with no re-protection step | Adopted configuration is re-protected for the adopting tenant, so credentials keep working and stay tenant-bound |
| Assurance about stored values | Operators could not tell whether a stored value was protected, nor which protection generation it used | Every secret-bearing location can be enumerated and reported as protected or legacy |
| Provider base addresses | Free-text base addresses were stored verbatim and could carry credentials embedded in the address | Addresses carrying embedded credentials are rejected or stripped before storage, so no unprotected duplicate secret appears |
| Protection availability inside the backend | Protection was available to any backend service | Only Control Center may decrypt stored secrets; agent runtime and communication hub hold no keys and no persisted secrets (a single-call resolved credential passed through Communication Hub is an accepted exception) |
| Credential surfaces in general | A minority of surfaces still exposed or implied stored secret material | The configured / not-configured indicator is the single pattern across every credential surface |
| Secret lifecycle in incident response | A suspected key compromise had no remediation short of restoring data | An operator can renew protection without downtime or data loss, per tenant or platform-wide |

## Removed Capabilities

- **Disclosing stored secret payloads to API clients.** No response returns a protected client secret — the identity provider configuration echo is retired, not deprecated.
- **Returning an MCP server's OAuth client secret to browser clients.** The OAuth configuration is no longer returned whole.
- **Storing a confidential OAuth client secret in plaintext**, at server registration or at session authorisation.
- **Running production with a placeholder, absent, or weak protection key.** Startup refusal replaces silent acceptance.
- **Unbound, unversioned stored secrets.** A protected value that carries no tenant or record binding is no longer a supported state.

## Spec Update Instructions

- **Add a platform data protection guarantee** to `docs/master/product/features/foundation-platform.md`: tenant secrets unreadable at rest, key held outside the database, tenant-bound, renewable, and evidence-producing; state that passwords are one-way hashed and are not covered.
- **Update `mcp-hub.md`**: OAuth client secrets are tenant secrets; servers and sessions expose only configured indicators; session authorisation never persists a plaintext secret.
- **Update `model-configurations.md` and `decision-model-providers.md`**: API keys unreadable at rest, configured indicator only, replacement never echoed, base addresses cannot carry embedded credentials.
- **Update `identity-provider-setup.md`**: remove any description of reading a stored client secret back; document the configured indicator and that changing a secret requires re-entry.
- **Update `agent-identity.md`**: access and refresh tokens are protected at rest and remain refreshed transparently; no token is ever returned to a client.
- **Update `notification-integration.md`**: channel credentials are protected at rest and shown only as configured.
- **Update `strict-tenant-isolation.md` and `multi-tenancy.md`**: add that secrets are tenant-bound, cross-tenant use is impossible by construction, and tenant adoption re-protects adopted configuration.
- **Update `api-key-management.md`**: keep the two credential classes clearly separated — one-way hashed keys that the platform cannot read, versus protected secrets it can read for the tenant's benefit.
- **Add/extend a security page under `docs/master/architecture/security/`**: who may read a tenant secret, the protection lifecycle, refusal-at-startup behaviour, and destruction semantics.
- **Update `docs/master/data-model/modules/security/` and `modules/tenancy/`**: represent tenant protection state and protection generation as business attributes; keep out of scope for schema detail.
- **Update `docs/master/technology/modules/`** (`mcp-hub`, `agents`, `identity`, `notifications`, `decision-tools`, `foundation`, `multi-tenancy`): describe the shared protection path and refresh the code reference maps.
- **Update `deployment/environment-variables.md`**: the protection key is mandatory in production and must not be a placeholder; **`first-time-deployment.md`**: key provisioning is a pre-flight step; **`database-migrations.md`**: conversion of existing secrets is automatic and progressive; **`rollback.md`**: newly protected values cannot be read by a pre-change build — record the rollback point.
- **Update `docs/master/operations/runbooks/startup-validation-failure.md`**: add the unsafe-key refusal case. **Add runbooks** for renewing protection (zero downtime, resumable) and for a lost external key (unrecoverable by design, per-tenant impact).
- **Update `docs/master/operations/monitoring.md` and `logging-security.md`**: alert on decryption failures, remaining legacy values, key age, and any log line that would carry secret material.
- **Update `docs/master/qa/test-plans/`**: add scenarios for plaintext-free audit, cross-tenant and cross-record reuse refusal, zero-downtime renewal, startup refusal, indicator-only responses, and post-conversion integration continuity.
