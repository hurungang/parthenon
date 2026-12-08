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
| [operational-runbooks.md](operational-runbooks.md) | Targeted runbooks for specific operational tasks including permission rollout, service-segregation allowlist cutover, deny-event triage, and certificate failure response |
| [rollback.md](rollback.md) | Runbook for rolling back a failed deployment to the last known-good state — general seven-step procedure, stateless-service rollback, and the index of change-specific procedures |
| [rollback-change-specific.md](rollback-change-specific.md) | Per-change rollback procedures: trigger conditions, ordered steps, completion conditions, and guardrails (gateway, segregation policy, guardrails, API keys, production config, resource types, OIDC, multi-tenancy, strict tenant isolation, tenant secret encryption, built-in identities, licence tier defaults) |
| [rollback-conversational-durability.md](rollback-conversational-durability.md) | Rollback for the conversational-durability changes — code-only rollback first, in-flight paused-turn handling (drain or let the TTL expire), destructive schema rollback in AR → CH → CC order |
| [configuration-files.md](configuration-files.md) | Reference for platform-managed configuration files (e.g., `config/telemetry.yaml`); covers resolution order, Docker Compose bind-mounts, and Kubernetes ConfigMap mounting |
| [database-migrations.md](database-migrations.md) | Chronological log of all Alembic migration revisions applied to production; update whenever a migration is promoted |
| [github-pages-showcase.md](github-pages-showcase.md) | Deployment guide for the GitHub Pages static showcase site — trigger, setup, rollback, and custom domain configuration |

---

## Service-Segregation Security Rollout Order

Use this sequence for caller-specific internal API allowlist deployment:

1. Confirm required variables and secrets in [environment-variables.md](environment-variables.md)
2. Validate caller/service boundary expectations in [services.md](services.md)
3. Execute audit-to-enforce operational procedure in [operational-runbooks.md](operational-runbooks.md)
4. If cutover issues occur, execute the rollback sequence in [rollback.md](rollback.md)

---

## Agent Execution Guardrails Rollout Order

Use this sequence for `add-agent-execution-guardrails` and subsequent guardrail updates:

1. Confirm guardrail variables and required flags by service in [environment-variables.md](environment-variables.md)
2. Confirm service responsibility boundaries and rollout order in [services.md](services.md)
3. Execute post-deploy guardrail verification checklist in [operational-runbooks.md](operational-runbooks.md)
4. If rollout instability is detected, execute guardrail rollback sequence in [rollback.md](rollback.md)

### Rollout prerequisites

- Guardrail contract-compatible versions are prepared for Control Center, Communication Hub, and Agent Runtime.
- Required guardrail environment variables are configured before cutover.
- Guardrail threshold defaults and token fallback policy are approved for the environment.

### Verification expectations

- Guardrail outcomes are classified clearly (cycle detection, cumulative iteration, timeout, delegation depth/steps, token budget/fallback).
- Conversational token usage is continuously visible and continuation behavior is preserved.
- Guardrail metadata is preserved and persisted across direct and delegated execution paths.

## Multi-Tenancy Rollout Order

Use this sequence for the `multi-tenant-support` change (mirrors [first-time-deployment.md](first-time-deployment.md) Step 13 and the change deployment notes):

1. Prerequisites — wildcard DNS and wildcard TLS for the tenant base domain (only needed for subdomain resolution); `TENANT_CONTEXT_SIGNING_KEY` identical on CC/AR/CH; `TENANT_ADDRESS_BASE_DOMAIN` on CC
2. Migrate — apply the additive tenancy migration chain to head (`31c0e0bc9990` → `b8e4f2a6c9d1`); see [database-migrations.md](database-migrations.md)
3. Deploy — roll all three backend services + frontend together; restart via `parthenon.ps1` in the standard order
4. Single-tenant verification — confirm behavior unchanged with the switch off (`multi_tenancy_enabled` seeded `false`; no env override exists)
5. Wildcard DNS/TLS verification — test subdomain resolves, serves a valid certificate, and reaches the platform
6. Enable switch — enable `multi_tenancy_enabled` via Platform Settings; the one-time root-tenant (workspace `root`) adoption runs automatically and is audited
7. Adopt/verify — root tenant accessible, second tenant isolated, per-tenant OIDC config via `/system/identity-providers` (shared config via `/platform/identity-providers`)
8. If issues occur, execute the rollback sequence in [rollback-change-specific.md](rollback-change-specific.md) Change-Specific Rollback: Multi-Tenant Support

---

## Persistent Activity State and Conversational Turn Recovery Rollout Order

Use this sequence for the two sequential conversational-durability epics: **persistent agent activity state** (CC-owned `conversation_activities`, reaper) followed by **resumable agent turn persistence** (CC-owned resume index + checkpoint payload, durable AR checkpointing, single CH dispatch).

1. Pre-flight — back up PostgreSQL and record `alembic current`; confirm the database is at the pre-change head (see [database-migrations.md](database-migrations.md))
2. Migrate on Control Center — apply `7127b840ae80` (activity state) and `992bbc77bf6a` (durable resume) to head before any new build starts
3. Deploy Control Center — owns both migrations, the internal activity/resume/checkpoint routes, the reaper/Terminal Resolver, and the tenant-scoped resume TTL
4. Deploy Communication Hub — serves the AR-facing checkpoint relay, activity forwarding/hydration, activity heartbeat touch, and the de-duplicated conversation-scoped resume dispatch
5. Deploy Agent Runtime — durable checkpointer (flush before reporting waiting), instance-independent resume; **never ahead of CH** (a pause with no relay cannot persist and resolves terminally)
6. Deploy the Web UI — recovery vocabulary, terminal card, session badges (tolerates absent optional fields, so it may ship after the backend)
7. Verify — pause a turn, restart AR, confirm the confirmation is still actionable, approve once, confirm exactly one reply and one applied write; repeat across a CH restart and a second AR instance; see [operational-runbooks.md](operational-runbooks.md) §12
8. Watch the new signals for one full answerable window (≥ `CONVERSATION_TURN_RESUME_TTL_SECONDS`, default 900 s) before declaring the rollout complete
9. If issues occur, execute [rollback-conversational-durability.md](rollback-conversational-durability.md)

Restart guidance: on Windows use `parthenon.ps1 restart -Services backend -Force`; on macOS use `./scripts/restart-backend.sh`. The platform's standard bootstrap order is CC → AR → CH; a full-stack restart accepts a short AR-before-CH window, so schedule releases outside active approvals (turns pausing in that window resolve terminally with a clear message, never silently).

---

## Tenant Secret Encryption Rollout Order

Use this sequence for the `encrypt-tenant-secrets` change. Deployment is **additive and progressive, with zero planned downtime**, but it is **not** freely reversible: see the point of no return below.

### Key-custody prerequisite (complete before any new build serves traffic)

1. Generate a full-length, high-entropy master key and place it in the deployment secret store for **every** environment; assign a key identifier for the active generation.
2. Set `ENVIRONMENT=production` in production. The new build refuses an absent, placeholder, or weak key at startup, so a replica started without a valid key simply does not come up.
3. Present the **identical** key, identifier, and (during rotation) previous-key value to **every** Control Center replica. Do not place any key variable on Agent Runtime or Communication Hub — they must have none.
4. Record the key identifier with the current database backup and retain retired key material as long as a backup may be restored.

### Phased sequence

1. **Provision the key** (prerequisite above) and record the pre-change Alembic revision and a verified PostgreSQL backup.
2. **Apply the additive migration to head** while the current build keeps serving; verify the new tables and protected columns exist.
3. **Deploy the dual-read Control Center build** in a rolling fashion, then canary one MCP tool call, one model call, and one OIDC sign-in. AR and CH need no configuration change and receive no key.
4. **Provision per-scope data keys** — they are created lazily and race-safely on first use; automation may pre-create them with the idempotent seeding helper. Verify exactly one active key per tenant scope plus one platform-scope key.
5. **Dry-run classification** — run the read-only audit and the backfill dry-run; confirm every stored value is byte-identical afterwards and no secret appears in either output.
6. **Backfill in batches** — run the real backfill; it is resumable and idempotent, commits per batch, and normal traffic continues on a mixed estate. Watch failure counts and decryption errors.
7. **Verify zero plaintext** — re-run the audit until every registered location is protected, with no legacy-format, plaintext-suspect, or unreadable location.
8. **Confirm production strictness** — verify production replicas booted with the real key and that an unsafe configuration is refused.
9. **Exercise rotation** — run a master-key re-wrap and a single-tenant data-key rotation as a drill (dry-run first), confirming reads keep succeeding throughout.
10. **Retire legacy support later** — only after the audit has been clean across a full release, ship the release that removes legacy-format reading.

### Point of no return

**The first envelope write by the dual-read build.** Before it, redeploying the previous image is clean. After it, the previous build **cannot read** that value: there is no plaintext fallback, and recovery means either fixing forward, restoring the pre-change database **together with the exact key generation** that was active at that backup, or re-entering the affected credentials. Shipping the legacy-retirement release is a second, harder point — from then on, no pre-change build can read any protected value even with a schema restore. Operations and security must accept this in writing before step 3.

### Rollback

See [rollback-change-specific.md](rollback-change-specific.md) Change-Specific Rollback: Tenant Secret Encryption. Key loss is **unrecoverable by design** — restore from custody first; never substitute a placeholder, brute-force, or disable validation to get running.

---

## Built-in Agent Identities Rollout Order

Use this sequence for the `builtin-agent-identities` change:

1. **Migrate on Control Center** — apply the built-in identity revision to head; verify the discriminator columns are non-null and the new quota enum value exists (see [database-migrations.md](database-migrations.md)).
2. **Decide the licence value** — resolve what each existing tenant's built-in identity cap should be before enabling creation. The cap is licence data, not configuration: an explicit value in `tenant_licenses` wins; otherwise the tenant resolves to its **tier plan default** (free 5 / team 25 / enterprise 100); an unlicensed tenant resolves to the free default. Make this decision **before** the Web UI exposes creation, not after.
3. **Deploy Control Center** and confirm `/health`.
4. **Deploy the Web UI** — the new kind column, quota strip and kind-aware dialogs require the new response fields.
5. **Verify** — built-in identity creation consumes quota and has no token surface; binding a built-in identity to a server declared per-identity credentials is refused at save time; provider-backed refresh and token-health behaviour is unchanged.

Agent Runtime and Communication Hub need **no rebuild** — they consume the preflight verdict and never see the identity kind. If issues occur, follow [rollback-change-specific.md](rollback-change-specific.md) Change-Specific Rollback: Built-in Agent Identities.

---

## License Tier Defaults Rollout Order

Use this sequence for the `license-tier-defaults` change:

1. **Pre-flight** — back up PostgreSQL, record `alembic current`, and **export active licences** (tier, all four limits, active flag). The alignment step is one-way and raises limits; the export is the only record of the pre-alignment values.
2. **Migrate** — apply the tier-defaults revision and its alignment revision to head in order. The first creates and seeds the three tier rows; the second raises any active licence limit below its tier default.
3. **Deploy Control Center and Web UI together** — the platform console reads tier defaults from the API instead of built-in constants.
4. **Verify** — three tier rows exist with the shipped plan defaults (free 10 users / 5 agent types / 100 monthly executions / 5 built-in identities; team 50 / 50 / 5,000 / 25; enterprise 500 / 500 / 50,000 / 100); each tenant's effective limit is either its explicit licence value or its tier default; a newly created tenant receives an explicit active licence derived from its chosen tier; editing a tier default does not rewrite existing tenant licences.
5. **No environment variables** — tier defaults and per-tenant limits are platform data edited in the platform tenants console, not deployment configuration.

Note for tenants that deliberately held a `0` built-in identity limit: the alignment run lifts active licences to the tier default. A `0` set after the run is preserved. If a deliberate zero must survive the rollout, record it and re-apply it after the migration, or leave the tenant unlicensed only if the free default is acceptable.

---

## Quick Reference

- **Infrastructure dependencies**: PostgreSQL 16 and Redis must be healthy before any backend service starts. When `IDENTITY_PROVIDER_TYPE=keycloak_bundled`, the bundled Keycloak container is also an infrastructure dependency and must be healthy before the Control Center starts. Ensure host port `8082` is free before starting the stack in bundled mode (Keycloak uses port 8082 on the host).
- **Startup order**: Control Center (port 8000) → Agent Runtime (port 8001) → Communication Hub (port 8002). All three services must be healthy before Web UI and nginx.
- **Secrets management**: All sensitive environment variables must be supplied via Docker secrets (Docker Compose) or Kubernetes Secrets — never in plain-text configuration files
- **Secret-protection key custody**: The external master key (`CREDENTIAL_VAULT_KEY`) and its identifier live only in the deployment secret store, are identical on every Control Center replica, are recorded alongside database backups, and never appear on Agent Runtime or Communication Hub. The database stores only wrapped data keys — a database dump alone must be worthless.
- **Licence limits are data, not variables**: The built-in agent identity cap resolves from the tenant licence, else the tier plan default (free 5 / team 25 / enterprise 100); an unlicensed tenant uses the free default. There is no environment override — edit licences and tier defaults in the platform tenants console.
- **Migrations**: Alembic migrations in `backend/alembic/` must be applied against the database before the Platform API starts
- **OIDC**: For bundled Keycloak, the Bootstrap Service provisions the realm and client automatically via the setup wizard or CLI — do not register clients manually. For external providers (Keycloak or Azure EntraID), manual client registration is required before running the setup wizard or CLI.
- **Identity configuration file**: `config/identity.yaml` is written automatically by the setup wizard or CLI and serves as the secondary configuration source for resolved OIDC settings. Environment variables always take precedence over values in this file. The file is safe to commit to source control — client secrets are never written to it.
