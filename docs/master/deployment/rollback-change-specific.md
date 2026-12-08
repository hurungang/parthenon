# Rollback — Change-Specific Procedures

Per-change rollback procedures for Parthenon deployments. The general seven-step rollback procedure (identify failure point → stop failed services → restore database state → revert environment → redeploy previous images → validate → post-mortem) lives in [rollback.md](rollback.md); execute its **Steps 1–2** before any procedure below, and its Steps 6–7 after.

Each section states its trigger conditions, ordered steps with completion conditions, and guardrails. Database downgrades are destructive — always confirm the pre-deployment backup and recorded revision first.

---

## Change-Specific Rollback: Agent Runtime with Gateway

Use this section when rolling back the **Implement Agent Runtime with Gateway** deployment. Execute steps R1–R5 in order after completing Steps 1–2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Platform API health check fails and cannot be restored by restart
- `agent-session-worker` fails to dequeue sessions and the Redis queue (`AGENT_SESSION_QUEUE_NAME`) length grows unbounded
- LangGraph dependency issues or state machine errors prevent session execution
- Database migration `df2225d787c5` caused unexpected constraint violations or data loss
- The Agent Gateway (Communication Hub) returns 5xx errors for all inbound lifecycle requests

### Step R1 — Revert Communication Hub

Deploy the previous `communication-hub` image. Remove `AGENT_GATEWAY_BASE_URL` and `AGENT_GATEWAY_REQUEST_TIMEOUT_SECONDS` from its environment.

**Completion condition:** Communication Hub health check passes; WebSocket messaging for existing conversations is restored.

### Step R2 — Stop Agent Session Worker

Stop and remove the `agent-session-worker` container.

**Completion condition:** No worker containers are running. Sessions remaining in the Redis list at `AGENT_SESSION_QUEUE_NAME` will stay queued; discard or replay them after the incident is resolved.

### Step R3 — Revert Platform API

Deploy the previous `control-center` image. Remove all `AGENT_RUNTIME_*`, `AGENT_SESSION_*`, `AGENT_PERMISSION_*`, and `AGENT_GATEWAY_*` environment variables.

**Completion condition:** Platform API health check passes; existing endpoints respond normally.

### Step R4 — Database Rollback (conditional)

Run only if migration `df2225d787c5` must be reversed:

Run `alembic downgrade -1` to revert the last migration.

> **Warning — data loss:** This will drop the `agent_role`, `agent_role_sop`, `agent_role_skill`, `agent_identity`, and `agent_session` tables and revert `agent_type` column changes. Any data entered via the new agent admin UI will be permanently lost. Confirm with the team before executing.

**Completion condition:** `alembic current` reports the previous migration ID. The `agent_role` table does not exist. The `agent_type` table has its original columns (`sop_id`, `identity_subject`, `system_prompt`, `mode`).

### Step R5 — Flush Permission Cache

Remove all Agent Permission Manager cache keys from Redis to prevent stale data from affecting a subsequent redeployment attempt:

Use `redis-cli --scan --pattern 'agentperm:*'` to list matching keys, then delete each key. Confirm afterwards that no keys matching `agentperm:*` exist in Redis.

**Completion condition:** No keys matching `agentperm:*` exist in Redis.

---

## Change-Specific Rollback: Service Segregation Security Audit

Use this section when rolling back the caller-specific Control Center internal API allowlist deployment. Execute steps S1–S5 after completing Steps 1–2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur during or after enforce activation:

- sustained failures on legitimate agent execution or communication workflows
- persistent mTLS handshake failures across internal service calls
- high deny-event volume on expected allowlisted routes
- revocation-check instability causing broad fail-closed call rejection

### Step S1 — Downgrade Policy Mode to Audit

Set `INTERNAL_API_POLICY_MODE` from `enforce` to `audit` on Control Center while keeping deny-event logging enabled.

**Completion condition:** Internal workflows recover and deny telemetry continues.

### Step S2 — Revert Caller Service Images (if needed)

Roll Agent Runtime and Communication Hub back to last known-good image tags that match the previous allowlist contract.

**Completion condition:** Service health is stable and known-good call patterns resume.

### Step S3 — Roll Back Allowlist Version

Revert Control Center to the previous approved allowlist policy bundle version.

**Completion condition:** Deny rates normalize for legitimate internal traffic while non-contract traffic remains denied.

### Step S4 — Repair Certificate and Identity State (conditional)

If certificate mismatch, renewal failure, or identity mapping regression is confirmed:

1. rotate affected service certificates
2. re-bootstrap caller service identity
3. validate revocation checks and trust chain health

**Completion condition:** mTLS and identity validation pass consistently for both caller services.

### Step S5 — Stabilize and Re-qualify

Run in audit mode until a clean validation window is completed, then re-attempt enforce cutover using the operational runbook.

**Completion condition:** Zero unresolved allowlist drift and acceptable deny-event baseline.

### Rollback Guardrails

- do not disable service certificate validation
- do not disable deny-event telemetry during rollback
- do not grant direct database access to Agent Runtime or Communication Hub

---

## Change-Specific Rollback: Agent Execution Guardrails

Use this section when rolling back the `add-agent-execution-guardrails` deployment. Execute steps G1-G5 after completing Steps 1-2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur after guardrail rollout:

- unexpected guardrail stops on known-good workloads
- conversational sessions hard-stop solely because token threshold is reached
- missing or corrupted guardrail stop metadata in status or log paths
- missing or corrupted conversational token-usage or continuation metadata
- cross-service contract mismatch causing execution failures

### Step G1 — Disable Runtime Guardrail Enforcement Flags

Disable newly introduced Agent Runtime guardrail enforcement flags while keeping baseline execution available.

**Completion condition:** New guardrail-triggered stops cease and baseline execution paths recover.

### Step G2 — Revert Communication Hub Guardrail Forwarding Flags

Revert Communication Hub guardrail forwarding and passthrough toggles to the last known-good behavior.

**Completion condition:** Session outcome routing is stable and metadata forwarding no longer regresses traffic.

### Step G3 — Revert Control Center Guardrail Policy and Persistence Toggles

Revert Control Center guardrail policy-enforcement and persistence toggles to the previous stable mode.

**Completion condition:** Policy payloads and persistence paths match last known-good expectations.

### Step G4 — Redeploy Last Known-Good Versions in Reverse Rollout Order

Redeploy services in this order:
1. Agent Runtime
2. Communication Hub
3. Control Center

**Completion condition:** All three services are healthy and contract-compatible at prior stable versions.

### Step G5 — Stabilization Validation

Run direct and delegated smoke sessions and verify:

- guardrail stop metadata is present and parseable where expected
- conversational sessions no longer hard-stop due to token threshold alone
- no service acquires direct database access during rollback

### Rollback Guardrails

- do not grant direct database access to Agent Runtime or Communication Hub
- do not remove stop-outcome visibility needed for audit and triage
- keep stop-reason field compatibility stable to prevent downstream parsing regressions

---

## Change-Specific Rollback: API Key MCP Hub Access

Use this section when rolling back the **API Key MCP Hub Access** deployment. Execute steps R1–R6 after completing Steps 1–2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Control Center fails to start due to `API_KEY_HASH_SECRET` issues or database migration errors
- Communication Hub fails to start with new middleware errors
- Existing internal agent (mTLS cert) authentication is broken or degraded
- MCP tool calls from internal agents return unexpected 403/401 errors
- The `agent_api_keys` table migration caused constraint violations or data issues
- API key authentication is failing for valid keys or accepting revoked keys

### Step R1 — Stop Affected Services

Stop the Communication Hub and Control Center. Leave PostgreSQL, Redis, Agent Runtime, and any other services running.

**Completion condition:** Communication Hub and Control Center containers/Deployments are stopped.

### Step R2 — Roll Back Database Migrations (Conditional)

Only execute this step if the `agent_api_keys` migration must be reversed. If the issue is only in the application layer (e.g., `CH_API_KEY_AUTH_ENABLED=false` resolves the problem), skip to Step R4 — the new tables can safely remain.

Run from the `backend/` directory: `alembic downgrade -1`

> **Migration reversal behaviour:** The `downgrade()` function drops the `agent_api_keys` and `api_key_usage_logs` tables and removes the two new enum types (`agent_api_key_status_enum`, `api_key_usage_action_enum`). Any API keys created during the deployment window will be permanently lost.

**Completion condition:** `alembic current` reports the previous revision ID (pre-deployment head).

### Step R3 — Revert `skills.updated_at` Backfill (Conditional)

Only needed if the backfill itself caused issues. The backfill sets `updated_at = created_at` for skills with `NULL` timestamps — this is non-destructive and typically does not need reversal. If reversal is required, the previous `NULL` values cannot be recovered without a backup. Skip this step in most cases.

### Step R4 — Remove New Environment Variables

Remove the following from the deployment environment:
- `API_KEY_HASH_SECRET` from Control Center
- `CH_API_KEY_AUTH_ENABLED` from Communication Hub
- `API_KEY_PREFIX` from Control Center (if set)

**Completion condition:** None of the three variables remain in the environment for any service.

### Step R5 — Redeploy Previous Service Images

Roll back to the last known-good image tags in strict order:

1. **Control Center** — Deploy the previous image. Remove `API_KEY_HASH_SECRET` and `API_KEY_PREFIX` from its environment. Confirm the `/health` endpoint responds.
2. **Communication Hub** — Deploy the previous image. Remove `CH_API_KEY_AUTH_ENABLED` from its environment. Confirm the `/health` endpoint responds.
3. **Agent Runtime** — Confirm the `/health` endpoint responds (no changes needed, but verify no drift).
4. **Web UI** — Deploy the previous Web UI image (if an updated frontend was deployed).

**Completion condition:** All services report healthy at previous image versions.

### Step R6 — Validate Rollback

1. Confirm all service health endpoints respond.
2. Confirm the database schema version matches the expected pre-deployment revision (if migration was rolled back).
3. Verify internal agent (mTLS cert) MCP connections work — connect, discover skills, invoke a tool.
4. Verify the Web UI loads and existing admin pages function normally.
5. Verify API Key management pages are no longer accessible or return appropriate errors.
6. Run the standard smoke test from the first-time deployment runbook to confirm full platform functionality.

**Completion condition:** All six checks pass.

### Rollback Guardrails

- Do NOT leave `API_KEY_HASH_SECRET` set on Control Center after rollback — the previous version does not expect it.
- Do NOT leave `CH_API_KEY_AUTH_ENABLED=true` after rollback — the previous CH image does not have the API key middleware and will ignore the flag, but leaving it set creates confusion for future deployments.
- Do NOT downgrade the database migration if any API keys were created during the deployment window that need to be preserved (e.g., for testing). Consider keeping the tables and just rolling back the application code.
- Do NOT grant direct database access to Communication Hub or Agent Runtime during rollback — all database operations go through Control Center.
- If rollback was triggered by a `skills.updated_at` backfill issue, restore the `skills` table from the most recent pre-deployment backup.

---

## Change-Specific Rollback: Production-Ready Configuration

Use this section when rolling back the **production-ready-configuration** deployment. Execute steps R1–R5 after completing Steps 1–2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Control Center fails to start with a validation error because Keycloak admin credentials (`KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`) are missing from the runtime environment
- Control Center startup log shows `Keycloak configuration invalid` or a validation failure for an unreachable infrastructure dependency (PostgreSQL, Redis, Keycloak)
- The consolidated setup command was run incorrectly or skipped entirely, leaving the identity provider unprovisioned
- Agent Runtime or Communication Hub fail to start due to Control Center reachability validation failures
- Configuration source logging (`SERVICE_BOOTSTRAP_SOURCE_LOG`) reveals a misconfigured infrastructure connection

### Step R1 — Stop Failed Services

Stop all three backend services (Control Center, Agent Runtime, Communication Hub). Leave PostgreSQL, Redis, and Keycloak running.

**Completion condition:** All three backend service containers/Deployments are stopped.

### Step R2 — Revert to Previous Service Images

Roll all three backend services back to the last known-good image tags. Start them in standard order (Control Center → Agent Runtime → Communication Hub).

**Completion condition:** All three services report healthy at previous image versions.

### Step R3 — Restore Keycloak Admin Credentials to Control Center

The previous version expects `KEYCLOAK_ADMIN` and `KEYCLOAK_ADMIN_PASSWORD` to be present in the Control Center environment and will auto-provision the Keycloak realm at startup. Restore these variables to the Control Center's environment or Secrets references.

**Completion condition:** The Control Center startup log shows `provisioning Keycloak realm` (not `validating Keycloak configuration`) and the service starts successfully.

### Step R4 — Remove New Environment Variables (Optional)

If the rollback is clean, remove the new per-component infrastructure variables that are specific to this change from the deployment environment:
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` (revert to `DATABASE_URL` only)
- `REDIS_HOST`, `REDIS_PORT`, `REDIS_PASSWORD`, `REDIS_DB_INDEX` (revert to `REDIS_URL` only)
- `OIDC_ISSUER_URL`, `OIDC_CLIENT_SECRET` (if newly added)
- `SERVICE_BOOTSTRAP_SOURCE_LOG` (if set)

These variables are harmless if left in place — the previous version ignores them — but removing them keeps the environment clean for future deployments.

### Step R5 — Validate Rollback

Re-run the standard smoke test from Step 12 of the First-Time Deployment runbook to confirm the platform is operating correctly at the previous state. Verify:

1. All service health endpoints respond
2. The Keycloak realm and client are accessible
3. Authentication and authorization flows work correctly
4. A test agent interaction completes end-to-end

**Completion condition:** All four checks pass.

### Rollback Guardrails

- Do NOT leave Keycloak admin credentials on the Control Center after a successful deployment — this defeats the security purpose of this change. Remove them after confirming the new version is stable.
- Do NOT revert to individual ad-hoc scripts (`scripts/init-local-dev.py`, `scripts/fix-agent-client.py`, etc.) after the consolidated setup tool has been deployed — maintain the setup tool as the single entry point.
- Do NOT re-enable Keycloak auto-provisioning at CC startup as a permanent workaround — fix the setup command flow instead.

---

## Change-Specific Rollback: Namespaced Resource Types

Use this section when rolling back the **namespace-resource-types** deployment. Execute steps R1–R5 after completing Steps 1–2 of the general procedure above.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Permission Engine returns 403 for legitimate requests that previously succeeded
- Wildcard policy evaluation (`*::*`, `module::*`) fails to match expected modules
- Policy CRUD endpoints reject valid namespaced resource types with validation errors
- Legacy flat values appear unmigrated in `policy_statements` or `policy_resources` after the upgrade ran

### Step R1 — Stop Control Center

Stop the Control Center container or scale its Deployment to zero replicas. Leave PostgreSQL, Redis, Agent Runtime, Communication Hub, and all other services running.

**Completion condition:** Control Center is stopped, preventing any writes against a partially migrated dataset.

### Step R2 — Roll Back the Database Migration

Run the Alembic downgrade to revert the data migration from the `backend/` directory:

Run `python -m alembic downgrade -1`.

> **Downgrade behaviour:** The `downgrade()` function reverses all 1:1 renames and transforms `*::*` back to `*`. For consolidation reversals, `agent::trails` maps back to `conversation` (not `result`) and `system::permissions` maps back to `permissions` (not the other four consolidated types). Any policy statements or resources created after the migration using the new namespaced format will be **left unchanged** — these were not present before the upgrade and the downgrade is a best-effort reversal, not a magical undo.

Verify the downgrade:

Run `python -m alembic current` and confirm the output shows the previous revision.

**Completion condition:** Output shows the previous revision (the pre-upgrade head).

### Step R3 — Deploy Previous Backend and Frontend Images

Redeploy the previous Control Center, Agent Runtime, Communication Hub, and Web UI images (the versions in use before this change was deployed).

For Docker Compose: update image tags to the previous versions and bring services up.
For Kubernetes: run `helm rollback` or re-apply with the previous image tags.

**Completion condition:** All four service images are at their pre-deployment versions.

### Step R4 — Restart Services

Start services in the standard dependency order: Control Center → Agent Runtime → Communication Hub → Web UI. Wait for each health check to pass before starting the next.

**Completion condition:** All services report healthy with `/health` endpoints responding.

### Step R5 — Verify Legacy Compatibility

1. Log in as `system_admin` and confirm all `/permissions` pages load without 403 errors.
2. Navigate to role policy statements — confirm flat resource types display correctly (e.g., `agent`, `mcp_server`, `role`).
3. Create a policy statement using a legacy flat type — confirm it persists and the legacy validation logic accepts it.
4. Run the standard smoke test to confirm end-to-end platform functionality.

**Completion condition:** All four checks pass. The platform operates correctly with legacy flat resource types.

### Rollback Guardrails

- Do NOT leave the updated backend running against downgraded data — stop Control Center before running the downgrade.
- Do NOT grant direct database access to Agent Runtime or Communication Hub during rollback.
- Do NOT skip the legacy compatibility verification in Step R5 — flat resource types must work after the rollback.

---

## Change-Specific Rollback: Refine OIDC Integration

Use this section when rolling back the **refine-oidc-integration** deployment. Execute steps after completing Steps 1–2 of the general procedure above. Identify the failure point before choosing which steps to execute — not all steps are needed for every failure.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Database migration `49ab45b8226e` caused schema issues, data loss, or constraint violations
- Control Center fails to start due to super admin credential errors (`SUPER_ADMIN_PASSWORD_HASH` is not a valid hash)
- OIDC Provider Registry cannot initialize or OIDC discovery fails for all configured providers
- The one-time `config/identity.yaml` → DB migration fails (MCP_HUB_CREDENTIAL_ENCRYPTION_KEY missing, invalid YAML, partial DB rows)
- OIDC login fails for all users after configuration and super admin is already disabled
- Super admin login is broken (wrong credentials, disabled flag, or hash mismatch)

### Failure Point: Database Migration (Step 1 of Deployment)

If the Alembic migration fails before completing:

1. Run `alembic downgrade` to the last known-good revision to clean up partial schema changes
2. Fix the migration issue (enum conflicts, constraint violations, data type mismatches)
3. Re-run `alembic upgrade head`
4. If the migration failed due to unrecoverable data corruption, restore the database from the pre-deployment backup and re-run

### Failure Point: Backend Startup (Step 2 of Deployment)

If Control Center fails to start after deployment:

1. Check logs for "super admin credentials" errors — ensure `SUPER_ADMIN_PASSWORD_HASH` is a valid bcrypt/argon2id hash, not a plaintext password
2. Check logs for "OIDC Provider Registry" errors — the registry should initialize with an empty cache if no DB config exists
3. If the failure is a code-level bug, roll back to the previous `control-center` image and fix before retrying

### Failure Point: Identity.YAML Migration (Step 3 of Deployment)

If the one-time migration from `config/identity.yaml` to database fails:

1. Check that `config/identity.yaml` is valid and readable by the Control Center process
2. Check that `MCP_HUB_CREDENTIAL_ENCRYPTION_KEY` is set (needed for client secret encryption)
3. The migration is idempotent — if it fails after creating partial DB rows, delete the affected `IdentityProviderConfig` rows and restart Control Center to retry
4. If the migration cannot complete, the system falls back to reading `config/identity.yaml` directly — the rollback is partial and the platform remains operational

### Failure Point: OIDC Login (Step 8 of Deployment)

If OIDC login fails after configuration:

1. **Do not disable the super admin** until OIDC is confirmed working
2. Use super admin access to correct the OIDC provider configuration via the System Config UI
3. Use "Test Connection" and "Test Login" buttons to validate without affecting other users
4. If OIDC is misconfigured and super admin is already disabled, follow the operational runbook to re-enable super admin via setting `SUPER_ADMIN_ENABLED=true` and restarting Control Center

### Full Rollback Steps

If a full rollback to pre-refinement state is required:

**Step R1 — Stop affected services.** Bring down `control-center` and `web-ui` containers/pods. Leave PostgreSQL and Redis running.

**Completion condition:** Control Center and Web UI are stopped.

**Step R2 — Revert database migrations.** Run `alembic downgrade` to the pre-deployment revision. This will:
- Drop the `super_admin_credentials` table — super admin bootstrap data is lost; it will be re-seeded if the change is re-deployed
- Drop the `identity_provider_config_audits` table — all audit history is lost
- Revert `identity_provider_configs` to its pre-change schema (restore removed columns, drop new columns, rename columns back, revert enum values)
- Drop `user_provider_configured` and `agent_provider_configured` from `identity_provider_setup_state`
- Any DB-stored OIDC configs created via the UI or migration are lost; `config/identity.yaml` is the restoration source

**Completion condition:** `alembic current` reports the pre-deployment revision.

**Step R3 — Restore `config/identity.yaml` usage.** If the YAML file or its mount was removed:
- Ensure `config/identity.yaml` is present and accessible from the Control Center container
- Re-add the bind mount (Docker Compose) or ConfigMap volume mount (Kubernetes) for `config/identity.yaml`
- Restore the deprecated `OIDC_*` environment variables to their pre-deployment values

**Completion condition:** `config/identity.yaml` is accessible and `OIDC_*` variables are set.

**Step R4 — Redeploy previous image tags.** Roll `control-center` and `web-ui` back to the last known-good images. Remove the `SUPER_ADMIN_*` environment variables.

**Completion condition:** Both services report healthy at previous image versions.

**Step R5 — Validate rollback.** Confirm:
- Control Center `/health` responds
- OIDC login works using `config/identity.yaml` as the config source
- The setup wizard appears if `config/identity.yaml` is absent and no DB config exists

**Completion condition:** All three checks pass. Platform operates correctly at pre-refinement state.

### Rollback Guardrails

- Do NOT disable super admin (set `SUPER_ADMIN_ENABLED=false`) during a partial rollback — keep the escape path open
- Do NOT delete `config/identity.yaml` before confirming the database migration completed successfully and OIDC login works
- Do NOT leave deprecated `OIDC_*` environment variables set after confirming the new system is stable — their presence may cause confusion about which config source is authoritative
- Do NOT grant direct database access to Agent Runtime or Communication Hub during rollback — all database operations go through Control Center

---

## Change-Specific Rollback: Multi-Tenant Support

Use this section when rolling back the **multi-tenant-support** deployment. Rollback is **data-preserving by design** — the tenancy switch can be turned off and back on repeatedly without data loss. Execute Steps 1–2 of the general procedure above first.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Tenant resolution middleware rejects legitimate traffic at scale (`tenant.resolution` non-`resolved` outcomes in `backend/logs/control-center.log`)
- Signed tenant-header verification failures block all internal calls (`tenant.signature` in AR/CH logs — typically a signing-key mismatch, fixable without rollback; align the key and restart CC first)
- Root-tenant adoption was incomplete (`tenant.adoption` ERROR in `backend/logs/control-center.log`) and cannot be re-run safely
- Sustained cross-tenant isolation-probe signals that require reverting to single-tenant posture while investigated

### Step T1 — Disable the Tenancy Switch FIRST (if enabled)

Disable `multi_tenancy_enabled` via the Platform Settings page/API. This restores exact single-tenant behavior (middleware inert, provider registry platform-wide), keeps all data, and is audited.

**Do NOT roll back images while the switch is on** — pre-tenant code cannot operate against tenant-bound data paths.

**Completion condition:** Tenant-free requests succeed; `platform.settings` log event records the toggle; no `tenant.resolution` rejections appear.

### Step T2 — Roll Back All Service Images Together

Roll back Control Center, Agent Runtime, Communication Hub, and Web UI **together** — the middleware and signed-header changes span all three services; mixed versions are unsupported. Restart via `parthenon.ps1` in the standard order (infra → control-center → agent-runtime → communication-hub → frontend).

The applied migration chain (`31c0e0bc9990` … `b8e4f2a6c9d1`, see [database-migrations.md](database-migrations.md)) does **not** need to be rolled back — it is additive and backward compatible with the previous code. Only downgrade if the tenant tables must be removed (Step T3).

**Completion condition:** All services healthy at previous image versions; single-tenant smoke checks pass; `alembic current` matches the expected revision.

### Step T3 — Database Downgrade (only if tenant tables must be removed)

> **Warning — data loss:** Downgrading the tenancy chain **drops** the tenant tables and the tenant reference columns on existing tables. Tenants, memberships, invitations, tenant audit events, per-tenant OIDC configurations, and any rows written while tenancy was on are unrecoverable except from backup. Export/backup this data before running the downgrade.

Run `alembic downgrade` from `31c0e0bc9990` to its `down_revision`. Verify with `alembic current`.

**Completion condition:** Tenant tables absent; `alembic current` reports the pre-tenancy revision.

### What cannot be rolled back

- **Tenant data created after enabling** — tenants, memberships, invitations, tenant audit events, per-tenant OIDC configurations, quota-exhaustion history, and rows written while tenancy was on. Disabling the switch keeps them; a migration downgrade drops them.
- **Root-tenant adoption backfill** — existing rows keep their root-tenant references after switch-off (data-preserving; harmless in single-tenant mode, reused if tenancy is re-enabled).
- **Tenant deletions performed while enabled** — tenant delete cascades are permanent; the slug becomes reusable and prior data is unrecoverable except from backup.
- General safety net: restore the pre-deployment PostgreSQL backup only as a last resort — it reverts **all** data to the backup point, not just tenancy state.

### Rollback Guardrails

- Do NOT roll back images while `multi_tenancy_enabled` is still on — disable the switch first.
- Do NOT remove `TENANT_CONTEXT_SIGNING_KEY` from only some services — the three services are version-rolled together or not at all.
- Do NOT downgrade the tenancy migration chain while any tenant data still needs to be preserved.
- Do NOT grant direct database access to Agent Runtime or Communication Hub during rollback.

---

## Change-Specific Rollback: Strict Tenant Isolation

Use this section when rolling back the **strict-tenant-isolation** deployment. Execute Steps 1–2 of the general procedure above first.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Sustained 401s on `/api/v1/internal/*` data-plane routes from legitimate internal traffic that cannot be traced to missing/stale headers (see operational-runbooks troubleshooting)
- Tenant lookups fail at scale after migration (rows expected but not visible — possible un-adopted NULL rows if migrations were skipped)
- Per-tenant MCP slug or identity-provider `provider_scope` constraint violations block legitimate registrations

### Step S1 — Roll Back Services in Order: CH → AR → CC

Reverse of the deploy order: stop forwarding traffic on the newest behaviors first — Communication Hub, then Agent Runtime, then Control Center. Restart via `parthenon.ps1` in reverse order so certificates bootstrap with CC up.

**Completion condition:** All services healthy at previous image versions.

### Step S2 — Code Rollback (schema kept — the common case)

If only code rollback is needed, **no `alembic downgrade` is required**: the pre-change code tolerates the NOT NULL tenant columns and treats all rows as root-owned, which matches the adopted state.

**Completion condition:** Internal calls succeed; single-tenant smoke checks pass.

### Step S3 — Database Downgrade (only with a full code rollback)

> **Warning — adopted rows keep their root-tenant binding.** The `b8c9d0e1f2a3` downgrade restores the schema only (platform-wide slug unique, global partial indexes, nullable `tenant_id`); it does **not** re-NULL adopted rows. Once any code performing strict `(tenant_id = own)` matching has served traffic, those rows are invisible to strict predicates if re-NULLed — the NULL-shared slot is retired.

Run `alembic downgrade` back through `c9d0e1f2a3b4` and `b8c9d0e1f2a3` **only if** you are also rolling the application code back to a build that still understands the NULL-shared slot. Verify NULL-tenant row counts match the pre-flight baseline afterwards.

**Completion condition:** `alembic current` reports the pre-deployment revision; NULL counts match the pre-flight baseline.

### Rollback Guardrails

- Do NOT re-NULL adopted rows (do not treat the downgrade as a data reversal) once strict matching has served traffic.
- Do NOT roll back service images one at a time — the signed-header contract spans CC, AR, and CH; roll them together in CH → AR → CC order.
- Do NOT run the downgrade without the pre-deployment PostgreSQL backup and the pre-flight NULL-row counts.
- Do NOT grant direct database access to Agent Runtime or Communication Hub during rollback.

---

## Change-Specific Rollback: Tenant Secret Encryption

Use this section when rolling back the **encrypt-tenant-secrets** deployment. Rollback is **phase-dependent**: rolling back code is not the same as rolling back data. Execute Steps 1–2 of the general procedure above first, then the phase that matches how far the rollout progressed.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Control Center refuses to start on key validation (absent, placeholder, weak, or production-mode key) — fix the key first; this is usually configuration, not a code defect
- Sustained decryption, unwrap, or binding (AAD) failures after a deploy, clustered per tenant (key scope / restore mismatch) or platform-wide (key configuration)
- The backfill run reports repeated decryption errors that do not clear on resume
- The audit never reaches a clean state: legacy or plaintext-suspect counts stop falling or rise during backfill

### Step K1 — Decide whether rollback is even appropriate

- **Before the first envelope write:** code rollback is clean and safe; proceed to Step K2.
- **After the first envelope write:** fix forward is the correct response to a code defect. Rolling back the build makes every already-converted value unreadable. Proceed to Step K3 only if fix-forward is impossible.

### Step K2 — Code-only / additive-schema rollback (before any envelope write)

1. Redeploy the previous Control Center image. Agent Runtime and Communication Hub were never changed.
2. The additive migration may be downgraded **only** while no envelope has been written and no rotation run exists; the downgrade removes only what was added. Otherwise leave the schema in place — old code ignores the new tables and columns.
3. Confirm with the audit that the estate is still legacy/plaintext only.

**Completion condition:** Previous image healthy; `alembic current` at the recorded pre-change head (if downgraded); audit shows no envelopes; protected reads succeed.

### Step K3 — After the first envelope write (practical point of no return)

The previous build **cannot read** any value already written or upgraded as an envelope; reads fail closed with no plaintext fallback.

Options, in order of preference:

1. **Fix forward** — redeploy the current build.
2. **Restore the pre-change database backup together with the exact key generation** that was active at that backup. This loses all data written since the backup and must be agreed before use. A backup is only readable with the master key that was active when it was taken.
3. **Re-enter affected credentials** by their owners where the set is small and identifiable (MCP servers/sessions, model and decision providers, identity providers, notification channels) and re-authorize agents.

Do **not** "downgrade" the data by re-writing envelopes as plaintext or legacy ciphertext, and do **not** drop the data-key tables while envelopes exist — that removes the only wrapped keys and makes the values unrecoverable even with the external key.

### Step K4 — After legacy support is retired (later release)

Rolling back to a pre-change build is **not possible** without restoring both the pre-change database and the matching key history. Converted plaintext no longer exists anywhere, so it cannot be regenerated.

### If the external key is lost

- Loss of the master key makes every envelope-protected secret **unrecoverable by design** — this is the documented security property, not a defect.
- Restore the key from custody first. If custody genuinely has no copy, each tenant must re-enter its credentials and agents must re-authorize.
- Never substitute a placeholder key, attempt brute force, or disable validation to "get running".

### Rollback Guardrails

- Do NOT rotate or replace `CREDENTIAL_VAULT_KEY` outside the recorded rotation procedure — an un-rotated replacement makes every protected value unreadable.
- Do NOT place key material on Agent Runtime or Communication Hub during an incident — the boundary does not relax.
- Do NOT co-locate the key with a database backup, a container image, or a committed values file.
- Do NOT declare rollback complete until the audit is clean and the first MCP tool call, model call, and OIDC sign-in after restart succeed.

---

## Change-Specific Rollback: Built-in Agent Identities

Use this section when rolling back the **builtin-agent-identities** deployment. The common rollback is **code-only** — the schema is designed to tolerate the previous build. Execute Steps 1–2 of the general procedure above first.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Identity list or tenant usage reads return 500 with a missing-column error (usually an unapplied migration — verify first)
- Built-in identity creation is offered where the credential declaration should have refused it
- Quota enforcement on the built-in dimension misbehaves at scale

### Step B1 — Code-only rollback (preferred, always safe)

1. Redeploy the previous Control Center and Web UI images.
2. Leave the migration applied. The discriminator and credential-declaration columns are non-null with server defaults so old inserts still succeed; the licence column is nullable and unread; the extra quota enum value is an unknown value the old code never selects or writes.
3. Old code cannot create built-in identities, so the population cannot grow during the rollback window.

**Completion condition:** Previous images healthy; identity list and tenant usage load; no identity reports a phantom token failure.

### Step B2 — Full schema downgrade (only with a full code rollback, after handling new data)

Before downgrading, resolve the data written under the new semantics — the downgrade does not do it for you:

1. **Built-in identities must be resolved first.** Dropping the discriminator erases the only marker: every built-in row becomes indistinguishable from a provider-backed principal and the old UI will present phantom token failures and re-authentication prompts that can never succeed. Delete unreferenced built-in identities; delete is **blocked while any agent type references one**, so re-point those agent types to a provider-backed identity first, or retire the row and delete it after unlinking.
2. **Export credential declarations** (session id, auth type, declared requirement, tool overrides). Dropping the column loses any session declared `none` and any tool-level override; on a later re-upgrade those declarations must be re-entered by hand.
3. **Quota usage rows:** none are written by this change (the dimension is derived live) — confirm rather than assume.
4. Run `alembic downgrade` to the recorded pre-change revision (this also steps back through the later secret-encryption and licensing revisions) and redeploy the previous images (CC → AR → CH).

**Completion condition:** `alembic current` at the recorded pre-change head; no built-in identity rows remain; identity list and tenant usage load.

### What is genuinely one-way

- **The `builtin_agent_identities` enum value cannot be removed** — PostgreSQL has no `DROP VALUE`; the downgrade for that statement is a **no-op** by design. After a rollback the value remains unused and ignored by the old code. Do **not** attempt a type swap to strip it — that rewrites a column referenced by live data.
- **The discriminator's information is not recoverable** once the column is dropped. Rolling the schema back is only safe when no built-in identity needs to survive.
- The built-in identity **licence value** is data, not schema: a downgrade does not reverse the tier defaults nor restore earlier per-tenant values (see License Tier Defaults below).

### Rollback Guardrails

- Do NOT downgrade while built-in identities are still referenced by agent types.
- Do NOT attempt a `CREATE TYPE … / ALTER TABLE … USING …` swap for the enum value.
- Do NOT grant Agent Runtime or Communication Hub database access during rollback.

---

## Change-Specific Rollback: License Tier Defaults

Use this section when rolling back the **license-tier-defaults** deployment. Execute Steps 1–2 of the general procedure above first.

### Trigger Conditions

Initiate this rollback if any of the following occur after deploying this change:

- Platform console fails to load licence dialogs or tier defaults (usually an unapplied migration or a frontend/backend version mismatch)
- Tenant creation or licence assignment fails because tier defaults cannot be read
- Limits resolved from defaults are materially wrong for the business and must be corrected immediately

### Step L1 — Code-only rollback (schema kept)

1. Redeploy the previous Control Center and Web UI images together. The tier-defaults table may remain — the previous code does not read it and continues to use its built-in constants.
2. Correct any wrong limits through the platform tenants console instead of reverting data where possible; adjusting a licence is a normal, auditable operation.

**Completion condition:** Previous images healthy; tenant list, licence dialog and tenant creation work.

### Step L2 — Schema rollback (rarely appropriate)

> **Warning — not a data reversal.** Dropping the tier-defaults table permanently loses the editable per-tier defaults; the platform falls back to built-in application constants. The alignment revision's downgrade is a deliberate **no-op** — the previous, lower limits are not recorded anywhere, so limits raised by the rollout stay raised.

If a full schema rollback is genuinely required, run `alembic downgrade` to the recorded pre-change revision (stepping back through the later revisions in reverse order), then redeploy the previous images. Re-apply any deliberate `0` built-in identity limits that the alignment raised, using the pre-flight export.

**Completion condition:** `alembic current` at the recorded pre-change head; platform console works at previous versions; effective limits match the agreed values.

### Rollback Guardrails

- Do NOT assume the downgrade lowers tenant limits — it cannot.
- Do NOT drop the tier-defaults table to "reset" pricing or quotas; edit the defaults or the licences instead.
- Do NOT roll the Web UI back without Control Center (the console derives presets from the API).

---

## Persistent Activity State and Resumable Turns

This change has its own focused file: [rollback-conversational-durability.md](rollback-conversational-durability.md) (code-only rollback first, in-flight paused-turn handling, destructive schema rollback in AR → CH → CC stop order, and the guardrail that the resume index is never hand-deleted).
