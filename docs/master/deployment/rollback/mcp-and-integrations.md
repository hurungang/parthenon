# Rollback — MCP and Integrations

Rollback procedures for MCP hub access: API-key authentication for external MCP clients, key management surfaces, and usage auditing.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) first, and its **Steps 6–7** afterwards.

> **Scope:** this page covers API-key access to the MCP hub. Third-party agent-client credentials and integration gateway routes ship with the Control Center and Communication Hub builds; their protected values are covered by [secret protection](secret-protection.md). Identity-provider and permission changes are covered by [identity and access](identity-and-access.md).

*Historical annotation: `api-key-mcp-hub-access` (migration `65b29c8fcdbc`).*

---

## Trigger Conditions

Initiate this rollback if any of the following occur after deploying API-key access:

- Control Center fails to start because of `API_KEY_HASH_SECRET` issues or migration errors
- Communication Hub fails to start with new middleware errors
- Existing internal agent (mTLS certificate) authentication is broken or degraded
- MCP tool calls from internal agents return unexpected 401/403 errors
- The API-key table migration caused constraint violations or data issues
- API-key authentication fails for valid keys or accepts revoked keys

---

## Step M1 — Stop Affected Services

Stop Communication Hub and Control Center. Leave PostgreSQL, Redis, Agent Runtime, and all other services running. Completion: both stopped, preventing new-key writes and validation against a reverted dataset.

---

## Step M2 — Roll Back Database Migrations (Conditional)

Only execute this step if the API-key tables must be reversed. If the issue is confined to the application layer (for example, disabling Communication Hub API-key authentication resolves it), skip to Step M4 — the new tables can safely remain.

Downgrade one revision. The downgrade drops the API-key and usage-log tables and removes the two associated enum types. Any keys created during the deployment window are permanently lost. Completion: the pre-deployment revision is active.

---

## Step M3 — Revert the `skills.updated_at` Backfill (Conditional)

Only needed if the backfill itself caused issues. The backfill sets missing `updated_at` values from `created_at` — it is non-destructive and normally does not need reversal. If reversal is required, the previous missing values cannot be recovered without a backup. Skip this step in most cases.

---

## Step M4 — Remove New Environment Variables

Remove the following from the deployment environment:

- `API_KEY_HASH_SECRET` from Control Center
- `CH_API_KEY_AUTH_ENABLED` from Communication Hub
- `API_KEY_PREFIX` from Control Center, if set

Completion: none of the three variables remains in any service environment.

---

## Step M5 — Redeploy Previous Service Images

Roll back to the last known-good image tags in strict order:

1. **Control Center** — previous image, without `API_KEY_HASH_SECRET` or `API_KEY_PREFIX`; confirm health.
2. **Communication Hub** — previous image, without `CH_API_KEY_AUTH_ENABLED`; confirm health.
3. **Agent Runtime** — no change expected, but confirm health and no drift.
4. **Web UI** — previous image if an updated frontend was deployed.

Completion: all services report healthy at the previous image versions.

---

## Step M6 — Validate Rollback

1. All service health endpoints respond.
2. The database revision matches the expected pre-deployment revision, if the migration was reverted.
3. Internal agent (mTLS certificate) MCP connections work — connect, discover skills, invoke a tool.
4. The Web UI loads and existing administration pages function normally.
5. API-key management pages are no longer accessible or return the expected errors.
6. The standard smoke test from the first-time deployment runbook passes.

Completion: all six checks pass.

---

## Guardrails

- Do **not** leave `API_KEY_HASH_SECRET` set on Control Center after rollback — the previous version does not expect it.
- Do **not** leave `CH_API_KEY_AUTH_ENABLED` set after rollback — the previous Communication Hub image has no API-key middleware and ignores the flag, but leaving it creates confusion for future deployments.
- Do **not** downgrade the migration if any API keys created during the deployment window must be preserved; keep the tables and roll back application code instead.
- Do **not** grant direct database access to Communication Hub or Agent Runtime during rollback — all database operations go through Control Center.
- If the rollback was triggered by the `skills.updated_at` backfill, restore the skills table from the most recent pre-deployment backup.
