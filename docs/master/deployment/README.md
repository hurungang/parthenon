# Deployment Documentation — Parthenon Enterprise AI Harness

This section contains all deployment documentation for the Parthenon platform. Guides cover both supported deployment targets and reference material for environment configuration and service inventory.

---

## Deployment Targets

| Target | Guide | Use Case |
|--------|-------|----------|
| Docker Compose (self-hosted) | [First-Time Deployment](first-time-deployment.md) | Local development, internal self-hosted deployments |
| Kubernetes / Helm (production) | [First-Time Deployment](first-time-deployment.md) | Enterprise production deployments with HA and autoscaling |
| GitHub Pages | [GitHub Pages Project Showcase](github-pages-showcase.md) | Static showcase site published via GitHub Actions (independent of main app stack) |

---

## Contents

| Document | Description |
|----------|-------------|
| [first-time-deployment.md](first-time-deployment.md) | Ordered step-by-step runbook for the initial deployment of a fresh Parthenon instance; Step 13 covers optional multi-tenancy (SaaS mode) enablement |
| [environment-variables.md](environment-variables.md) | Master reference table of all environment variables for every service, including the external master-key and secret-protection controls; update whenever new services are added or variables change |
| [services.md](services.md) | Master inventory of all containers and pods with their roles, plus the built-in identity and secret-protection responsibility boundaries; update whenever services are added, removed, or renamed |
| [operational-runbooks.md](operational-runbooks.md) | Targeted runbooks for specific operational tasks including permission rollout, service-segregation allowlist cutover, deny-event triage, certificate failure response, and secret rotation |
| [rollback.md](rollback.md) | Runbook for rolling back a failed deployment to the last known-good state — general seven-step procedure, stateless-service rollback, and the capability index |
| [rollback-change-specific.md](rollback-change-specific.md) | Stable entry point for capability rollback — short summary, shared rules, links to the capability modules, and a historical change index |
| [rollback/identity-and-access.md](rollback/identity-and-access.md) | Rollback for startup validation, identity-provider configuration, resource-type naming, and service-to-service access policy |
| [rollback/secret-protection.md](rollback/secret-protection.md) | Phase-dependent rollback for the external master key, wrapped data keys, and envelope-encrypted secrets, including the point of no return |
| [rollback/tenancy-and-licensing.md](rollback/tenancy-and-licensing.md) | Rollback for multi-tenancy, strict tenant isolation, built-in agent identities, and licence tier defaults |
| [rollback/agent-runtime-and-execution.md](rollback/agent-runtime-and-execution.md) | Rollback for the runtime gateway, execution guardrails, and durable conversational turns |
| [rollback/mcp-and-integrations.md](rollback/mcp-and-integrations.md) | Rollback for API-key MCP hub access, key management, and usage auditing |
| [rollback/platform-account-lifecycle.md](rollback/platform-account-lifecycle.md) | Rollback for the platform email integration, verification and registration gates, and self-service password reset and change |
| [configuration-files.md](configuration-files.md) | Reference for platform-managed configuration files (e.g., `config/telemetry.yaml`); covers resolution order, Docker Compose bind-mounts, and Kubernetes ConfigMap mounting |
| [database-migrations.md](database-migrations.md) | Revision → file → effect reference for all Alembic migrations, plus application, revision-class, and ordered-chain guidance; update whenever a migration is promoted |
| [github-pages-showcase.md](github-pages-showcase.md) | Deployment guide for the GitHub Pages static showcase site — trigger, setup, rollback, and custom domain configuration |

---

## Capability Deployment Orders

Deployment order is defined per **capability**, not per release. A release may touch several capabilities; use each order below as the minimum safe sequence and honour the prerequisites before starting. All backend orders assume migrations are applied by Control Center before a new build serves traffic.

### Identity and Access

**Prerequisites**

- The identity provider is reachable before any backend service starts. For bundled Keycloak, the **setup tool** (`setup identity`) provisions the realm, clients, roles, and admin user; runtime services only validate the resulting configuration and never hold Keycloak admin credentials.
- For an external OIDC provider, register the provider in the System Config UI. Client registration happens in the provider itself, not through the setup wizard.
- `config/identity.yaml` and the deprecated `OIDC_*` variables are needed **only** for the one-time migration of a legacy deployment to database-backed identity configuration. They are not runtime configuration and are ignored after migration.

**Sequence**

1. Apply identity and permission migrations to head from Control Center; confirm the recorded revision.
2. Deploy Control Center and confirm health plus a successfully initialised OIDC Provider Registry.
3. Deploy Agent Runtime, then Communication Hub, confirming certificate bootstrap and signed internal tenant headers.
4. Deploy the Web UI last — permission pages consume the namespaced resource-type manifest.
5. For internal API allowlist cutover, run in audit mode first, establish the deny baseline, then switch to enforce.
6. Verify OIDC sign-in for each configured scope, permission checks on representative resources, and mTLS calls between all three backend services.

If the rollout is unstable, follow [identity and access rollback](rollback/identity-and-access.md).

### Secret Protection

**Prerequisites (complete before any new build serves traffic)**

1. Generate a full-length, high-entropy master key and place it in the deployment secret store for **every** environment; assign a key identifier for the active generation.
2. Set `ENVIRONMENT=production` in production. The build refuses an absent, placeholder, or weak key at startup, so a replica without a valid key does not come up.
3. Present the **identical** key, identifier, and (during rotation) previous-key value to **every** Control Center replica. Do not place any key variable on Agent Runtime or Communication Hub — they must have none.
4. Record the key identifier with the current database backup and retain retired key material as long as a backup may be restored.

**Sequence**

1. Provision the key and record the pre-change revision and a verified PostgreSQL backup.
2. Apply the additive migration to head while the current build keeps serving; verify the new tables and protected columns exist.
3. Deploy the dual-read Control Center build in a rolling fashion, then canary one MCP tool call, one model call, and one OIDC sign-in. AR and CH need no configuration change and receive no key.
4. Provision per-scope data keys — created lazily and race-safely on first use; automation may pre-create them with the idempotent seeding helper. Verify exactly one active key per tenant scope plus one platform-scope key.
5. Run the read-only audit and the backfill dry-run; confirm every stored value is byte-identical afterwards and no secret appears in either output.
6. Run the real backfill in batches; it is resumable and idempotent, commits per batch, and normal traffic continues on a mixed estate. Watch failure counts and decryption errors.
7. Re-run the audit until every registered location is protected, with no legacy-format, plaintext-suspect, or unreadable location.
8. Confirm production replicas booted with the real key and that an unsafe configuration is refused.
9. Exercise rotation as a drill — a master-key re-wrap and a single-tenant data-key rotation, dry-run first — confirming reads keep succeeding throughout.
10. Retire legacy support only after the audit has been clean across a full release.

**Point of no return:** the first envelope write by the dual-read build. Before it, redeploying the previous image is clean. After it, the previous build cannot read that value — there is no plaintext fallback, and recovery means fixing forward, restoring the pre-change database **together with the key generation active at that backup**, or re-entering the affected credentials. Shipping the legacy-retirement release is a second, harder point. Operations and security must accept this in writing before step 3.

**Rollback:** [secret protection](rollback/secret-protection.md). Key loss is **unrecoverable by design** — restore from custody first; never substitute a placeholder, brute-force, or disable validation to get running.

### Tenancy and Licensing

**Prerequisites**

- Wildcard DNS and wildcard TLS for the tenant base domain, only needed for subdomain resolution.
- `TENANT_CONTEXT_SIGNING_KEY` identical on Control Center, Agent Runtime, and Communication Hub; `TENANT_ADDRESS_BASE_DOMAIN` on Control Center only when subdomain resolution is used.
- Export active licences (tier, all four limits, active flag) before migration. The tier alignment is one-way and raises limits; the export is the only record of pre-alignment values.
- Multi-tenancy is off by default (`multi_tenancy_enabled` seeded `false`); no environment override exists.

**Sequence**

1. Back up PostgreSQL and record the active revision.
2. Apply the additive chains to head in order: multi-tenancy → strict tenant isolation → built-in identities → licence tier defaults (revision order is in [database-migrations.md](database-migrations.md)).
3. Deploy Control Center and confirm health.
4. Deploy the Web UI — identity-kind columns and the platform licence console require the new response fields.
5. Agent Runtime and Communication Hub need **no rebuild** for built-in identities or licence defaults. Multi-tenancy and strict isolation are cross-service contracts: deploy Control Center, Agent Runtime, Communication Hub, and the Web UI as one version set, never in mixed versions.
6. With tenancy still off, verify single-tenant behaviour is unchanged and `alembic current` reports head.
7. Verify wildcard resolution and TLS when subdomain resolution is enabled.
8. Enable `multi_tenancy_enabled` in Platform Settings; the one-time root-tenant (workspace `root`) adoption runs automatically and is audited.
9. Adopt and verify: root tenant accessible, a second tenant isolated, per-tenant OIDC configuration via the System Config UI, and quota enforcement returning the structured upgrade payload when a limit is reached.

If issues occur, follow [tenancy and licensing rollback](rollback/tenancy-and-licensing.md) — disable the switch before rolling back images.

### Agent Runtime and Execution

**Prerequisites**

- Contract-compatible Control Center, Communication Hub, and Agent Runtime versions for the guardrail and conversational-durability contracts.
- Guardrail environment variables configured before cutover; guardrail threshold defaults and the token fallback policy approved for the environment.
- A database backup and the recorded pre-change revision.

**Sequence**

1. Apply the migration chain to head from Control Center before any new build starts.
2. Deploy Control Center — it owns guardrail policy/persistence and the activity, resume, and checkpoint state.
3. Deploy Communication Hub — it preserves guardrail metadata and relays activity and checkpoint traffic.
4. Deploy Agent Runtime — it enforces guardrails and checkpoints durably. **Never deploy AR ahead of CH:** a pause with no relay cannot persist and resolves terminally.
5. Deploy the Web UI — guardrail surfaces and recovery vocabulary tolerate absent optional fields, so it may ship after the backend.
6. Verify guardrail outcomes are classified clearly (cycle, cumulative iteration, timeout, delegation depth/steps, token budget/fallback), conversational token usage stays visible, and metadata survives direct and delegated paths.
7. Verify a paused turn survives an AR restart, is approved exactly once, and applies one write; repeat across a CH restart and a second AR instance.
8. Watch the new signals for one full answerable window (at least `CONVERSATION_TURN_RESUME_TTL_SECONDS`, default 24 hours) before declaring the rollout complete.

Restart guidance: use the platform management script (`parthenon.ps1 restart -Services backend -Force` on Windows; `./scripts/restart-backend.sh` on macOS). The standard bootstrap order is Control Center → Agent Runtime → Communication Hub; a full-stack restart accepts a short AR-before-CH window, so schedule releases outside active approvals.

**Rollback:** [agent runtime and execution](rollback/agent-runtime-and-execution.md).

### MCP and Integrations

**Prerequisites**

- `API_KEY_HASH_SECRET` in the deployment secret store, identical on every Control Center replica.
- Decide the API-key authentication posture for Communication Hub before cutover; enable it only after the Control Center key-hash path is healthy.
- For the public third-party integration gateway: `INTEGRATION_GATEWAY_ENABLED` on Communication Hub, a non-empty `INTEGRATION_CORS_ORIGINS` allowlist, and nginx forwarding the `Origin` header unchanged on `/integrate/*`.

**Sequence**

1. Apply API-key and client migrations to head from Control Center.
2. Deploy Control Center with the key-hash secret and key prefix; confirm health and key-management endpoints.
3. Deploy Communication Hub with API-key middleware available; confirm health and that internal mTLS agent authentication still works.
4. Agent Runtime needs no rebuild; verify no drift.
5. Deploy the Web UI — key-management and client-management surfaces.
6. Enable API-key authentication and verify: a valid external key discovers and calls a tool, a revoked key is rejected, internal mTLS calls are unaffected, and non-allowlisted origins are rejected at the gateway.

If issues occur, follow [MCP and integrations rollback](rollback/mcp-and-integrations.md). Never grant Communication Hub or Agent Runtime database access to work around a failure.

### Platform Account Lifecycle

Self-serve registration with email verification, self-service password reset/change, and the platform email integration that carries their mail. No new service, port, database user/role, or outbound dependency class: platform mail is a new sender identity over the operator's existing SMTP / SendGrid / Resend account, denominated at the platform level and never in a tenant channel.

**Prerequisites**

- PostgreSQL backup and the recorded pre-change revision.
- `FRONTEND_BASE_URL` on Control Center set to the public Web UI origin (verification and reset links are built from it).
- `CREDENTIAL_VAULT_KEY` stable and backed up with the database — the platform credential is decrypted with it.
- Control Center egress to the provider: SMTP 587/465 or HTTPS 443. Agent Runtime and Communication Hub need no egress rule.
- A root-tenant member holding a platform role with platform settings manage, to configure and test the integration.

**Sequence**

1. Take the backup and record the active revision.
2. Apply the additive chain to head in order: `8f3940ed743a` (platform email) → `2fa75d5b298e` (password reset), both from Control Center.
3. Deploy Control Center and confirm health; keep it out of service until the migration is applied so no request reaches schema-dependent code first.
4. Deploy Agent Runtime (restart only — no code change) and then Communication Hub. **Control Center must precede Communication Hub:** the hub's platform-token check delegates credential-generation validation to a new Control Center internal route, and a new hub against an old Control Center fails closed.
5. Deploy the Web UI last — the platform settings card, check-email screen, verification result page, forgot/reset password and signed-in change surfaces call the new endpoints.
6. Confirm the `platform_users` grandfathering backfill: existing accounts read verified and can sign in immediately, while new rows default to unverified.
7. **Configure the platform email integration and complete a successful test send.** Registration technically opens once the integration is configured, enabled and not known-failing, but treat a delivered test as the real go-live.
8. Verify end to end: registration issues no session and leaves the account unverified; unverified sign-in is refused distinctly; a valid link verifies; reset produces one `password_reset` delivery row and ends every session; a signed-in change keeps the acting session; unknown and known reset addresses get identical acknowledgements.
9. Watch delivery outcomes, registration availability and unverified sign-in refusals for one day before declaring the rollout complete.

**Degradation:** email is optional for deploying the platform, for existing verified accounts and for OIDC-federated sign-in, but **mandatory for self-serve registration and password reset**. Absent, disabled or failing, registration is refused up front with nothing written and unverified accounts cannot sign in; every email-dependent step reports the true outcome instead of claiming a send. Existing verified and federated users are unaffected, so watch the signals rather than the product surface. Tenant notification channels are untouched.

**Rollback:** [platform account lifecycle](rollback/platform-account-lifecycle.md). Disable the integration first (which closes registration), then prefer code-only rollback; export delivery, verification and reset-request records before any downgrade.


### UI and Experience

**Sequence**

1. Deploy all backend capabilities the UI consumes first, and confirm their health.
2. Deploy the Web UI last, after Control Center in every case.
3. Verify authentication, permission-gated pages, and each newly exposed surface against the deployed backend contract.

The UI has **no standalone rollback module**: roll it back with the backend capability that changed its contract. Never roll the UI back ahead of Control Center when API response shapes changed (licence presets, identity-kind fields, resource-type manifest).

---

## Quick Reference

- **Infrastructure dependencies**: PostgreSQL 16 and Redis must be healthy before any backend service starts. When the bundled identity provider is used, its container is also an infrastructure dependency and must be healthy before Control Center starts. Ensure the host port reserved for the bundled provider is free before starting the stack.
- **Startup order**: Control Center (port 8000) → Agent Runtime (port 8001) → Communication Hub (port 8002). All three services must be healthy before the Web UI and nginx.
- **Secrets management**: All sensitive environment variables must be supplied via Docker secrets (Docker Compose) or Kubernetes Secrets — never in plain-text configuration files
- **Secret-protection key custody**: The external master key (`CREDENTIAL_VAULT_KEY`) and its identifier live only in the deployment secret store, are identical on every Control Center replica, are recorded alongside database backups, and never appear on Agent Runtime or Communication Hub. The database stores only wrapped data keys — a database dump alone must be worthless.
- **Licence limits are data, not variables**: The built-in agent identity cap resolves from the tenant licence, else the tier plan default (free 5 / team 25 / enterprise 100); an unlicensed tenant uses the free default. There is no environment override — edit licences and tier defaults in the platform tenants console.
- **Migrations**: Alembic migrations in `backend/alembic/` must be applied against the database before the Control Center starts; only Control Center connects to the database.
- **OIDC**: For bundled Keycloak, the **setup tool** (`setup identity`) provisions the realm, clients, roles, and admin user — do not register clients manually, and do not place Keycloak admin credentials on runtime containers. Runtime services validate the resulting configuration at startup and fail fast rather than provisioning. For external providers (Keycloak or Azure EntraID), register the client in the provider and configure it through the System Config UI.
- **Platform account lifecycle**: The platform email integration is configured once in Platform Settings (database-backed, platform-scope credential) — never in a tenant channel or `NOTIFY_*` variable. `FRONTEND_BASE_URL` on Control Center must be the public Web UI origin. Email is optional for deploying the platform and for OIDC sign-in, but self-serve registration is refused up front and password-reset mail is unavailable until a successful test send proves it working; existing verified accounts are unaffected.
- **Identity configuration file**: `config/identity.yaml` is written by the setup tool for bundled Keycloak deployments and may carry connection-level values for a legacy deployment. It is consumed **only** by the one-time `identity.yaml` → database migration; no runtime service reads it after migration. Runtime identity configuration is database-backed and managed through the System Config UI. The file is excluded from source control and client secrets are never written to it.
