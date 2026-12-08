# Rollback Runbook

Use this runbook when a deployment fails and the platform must be restored to its last known-good state. Follow each step in order. Document all actions taken for the post-mortem in Step 7.

---

## Step 1 — Identify the Failure Point

Before taking any action, determine exactly where the deployment failed.

Check the following in order:
- Service health endpoints for all deployed services — identify which service is unhealthy or unreachable
- OTEL traces for any requests that were processed — trace data may reveal which component produced errors
- Container or pod logs for the most recently deployed services — look for startup failures, connection errors, or unhandled exceptions
- Database state — confirm whether Alembic migrations ran successfully (check `alembic_version` table)

Record the failure point before proceeding. This informs which of the following steps are needed.

---

## Step 2 — Stop Failed Services

Bring down only the services involved in or affected by the failure. Leave PostgreSQL and Redis running unless the failure is in the data layer itself.

For Docker Compose: stop the affected containers individually rather than bringing down the entire stack. If the `keycloak` container was started as part of this deployment, stop and remove it as well before proceeding — do not leave it running against a partially migrated database.

For Kubernetes: scale down the affected Deployments to zero replicas. Do not delete the Deployments unless the entire release needs to be rolled back.

Stopping services cleanly prevents active connections from leaving orphaned state in Redis or PostgreSQL.

---

## Step 3 — Restore Database State

This step is only required if Alembic migrations were applied during the failed deployment and caused schema issues or data integrity problems.

Run `alembic downgrade` to the migration revision that was in place before the deployment began. The target revision identifier should be taken from the pre-deployment `alembic_version` record, which should have been noted before starting the deployment.

> **Keycloak identity bootstrap migrations:** If the `keycloak-identity-bootstrap` change was the deployment being rolled back, `alembic downgrade` will remove the `IdentityProviderConfig` table, the `IdentityProviderSetupState` table, and the `idp_subject` column from the `User` table. Verify that all three schema objects are absent after the downgrade completes.

> **Passthrough sessions migration (`5c2910c238a8`):** If this is the deployment being rolled back, note that `alembic downgrade -1` will **not** remove the `passthrough` value from the `mcp_session_auth_type_enum` type — PostgreSQL does not support removing enum values. The enum value will remain in the database, which is harmless: the rolled-back application code will simply not expose or accept `passthrough` as a valid auth type. No additional cleanup is required for this migration.

> **Agent Runtime Security Segregation migration (`385c4ae051f6`):** If this is the deployment being rolled back, **do not roll back the migration** — the new columns on `agent_identities` (`encrypted_refresh_token`, `last_token_refresh_at`, `token_status`) are nullable, so the previous code version operates correctly without them. The four new tables (`agent_instance_certificates`, `certificate_revocation_entries`, `token_refresh_logs`, `certificate_validation_logs`) can remain; they cause no harm. If a full schema rollback is required anyway, `alembic downgrade -1` drops all four tables and the three columns; any agent instance certificates and CA state stored in those tables will be lost and must be re-provisioned after re-deploying.

If data was corrupted and downgrade alone is insufficient, restore from the most recent database backup taken before the deployment. Confirm the restored schema revision matches the target revision.

If no schema changes were made during the failed deployment, skip this step.

---

## Step 4 — Revert Environment Changes

Review any environment variable or secret changes made during the failed deployment:

- If new OIDC client credentials were created in the identity provider for this deployment, decide whether to retain or delete them based on whether they were partially used
- Do not leave orphaned OIDC clients in the identity provider — they represent unused credential exposure
- If the `MCP_HUB_CREDENTIAL_ENCRYPTION_KEY` was changed, restore the previous value — changing the key invalidates all previously encrypted MCP session credentials
- If the external master key (`CREDENTIAL_VAULT_KEY`) was changed, restore the **previous generation, never an older arbitrary value** — and only while no value has been written as an envelope under the new key. Once envelopes exist, the key that wrote them is the only key that can read them; swapping it back is data loss, not a rollback. See [rollback-change-specific.md](rollback-change-specific.md) Change-Specific Rollback: Tenant Secret Encryption.
- Remove any Keycloak-specific variables added during this deployment: `KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`, `IDENTITY_PROVIDER_TYPE`, `OIDC_REALM`. Restore `OIDC_PROVIDER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, and `OIDC_AUDIENCE` to their pre-deployment values if they were modified.
- Delete `config/identity.yaml` if it was written during the failed deployment. Leaving this file in place would cause the previous API version to encounter an unrecognised configuration source on startup.
- Remove the `keycloak_data` Docker volume if the Keycloak container was started during this deployment. If no production traffic passed through the bundled Keycloak and no user accounts were created, the volume contains no data worth preserving.
- Revert all service environment variables and secrets to the values used by the last known-good image tags

---

## Step 5 — Redeploy Previous Image Tags

Roll all services back to the last known-good container image tags.

For Docker Compose: update the `image` values in the compose file (or override file) to the previous tags and bring the services back up.

For Kubernetes/Helm: run `helm rollback` to the previous release revision, or re-run `helm upgrade` with `--reuse-values` and explicitly set `image.tag` to the previous values in `values.yaml`.

Start services in the same order defined in the First-Time Deployment runbook (Step 8), waiting for each to reach a healthy state before starting the next.

---

## Step 6 — Validate Rollback

Re-run the smoke test from Step 12 of the First-Time Deployment runbook to confirm the platform is operating correctly at the previous state:

1. Confirm all service health endpoints respond
2. Confirm the database schema version matches the expected pre-deployment revision
3. Initiate a test agent interaction end-to-end and confirm a response is received
4. Confirm telemetry (OTEL trace) is visible for the test interaction

If all checks pass, the rollback is complete. Do not re-attempt the new deployment until Step 7 is complete.

---

## Step 7 — Post-Mortem

Document the following before re-attempting the deployment:

- The step at which the failure occurred (from Step 1 analysis)
- The root cause of the failure
- Any data changes or state modifications made during the failed deployment and rollback
- Changes required to the deployment procedure or configuration to prevent recurrence

Update the relevant deployment documentation if the runbook or environment variable reference contributed to the failure.

Only re-attempt the deployment after the root cause is understood and the fix is in place.

---

## Stateless Services

Stateless MCP servers (such as `mcp-demo-app`) can be rolled back without a database downgrade. The full rollback procedure is:

1. **Stop and remove the container** — Bring down the stateless service container. All in-memory state (token cache, JWKS cache) is discarded on shutdown.
2. **Remove the Hub server record** — Delete the service's slug entry from the MCP Hub via the Hub admin API or directly in the database. This removes any registered tools from the Hub's tool registry.
3. **Remove the docker-compose.yml service block** — Revert the compose file change that added the service.
4. **Remove environment variables** — Delete all service-specific variables from the deployment environment.
5. **Optionally remove the Keycloak client** — If the rollback is permanent, delete the service's client from the relevant Keycloak realm to eliminate unused credential exposure. If a future retry is planned, the client may be retained.
6. **Verify no impact on remaining services** — Confirm all remaining services are healthy and that the Hub no longer lists the removed server or its tools.

No database downgrade is required for stateless MCP servers. No other services are affected.

---

## Change-Specific Rollbacks

Per-change rollback procedures live in [rollback-change-specific.md](rollback-change-specific.md) (trigger conditions, ordered steps, completion conditions, and guardrails for each change):

| Change | Procedure |
|--------|-----------|
| Agent Runtime with Gateway | [Agent Runtime with Gateway](rollback-change-specific.md#change-specific-rollback-agent-runtime-with-gateway) |
| Service Segregation Security Audit | [Service Segregation Security Audit](rollback-change-specific.md#change-specific-rollback-service-segregation-security-audit) |
| Agent Execution Guardrails | [Agent Execution Guardrails](rollback-change-specific.md#change-specific-rollback-agent-execution-guardrails) |
| API Key MCP Hub Access | [API Key MCP Hub Access](rollback-change-specific.md#change-specific-rollback-api-key-mcp-hub-access) |
| Production-Ready Configuration | [Production-Ready Configuration](rollback-change-specific.md#change-specific-rollback-production-ready-configuration) |
| Namespaced Resource Types | [Namespaced Resource Types](rollback-change-specific.md#change-specific-rollback-namespaced-resource-types) |
| Refine OIDC Integration | [Refine OIDC Integration](rollback-change-specific.md#change-specific-rollback-refine-oidc-integration) |
| Multi-Tenant Support | [Multi-Tenant Support](rollback-change-specific.md#change-specific-rollback-multi-tenant-support) |
| Strict Tenant Isolation | [Strict Tenant Isolation](rollback-change-specific.md#change-specific-rollback-strict-tenant-isolation) |
| Tenant Secret Encryption | [Tenant Secret Encryption](rollback-change-specific.md#change-specific-rollback-tenant-secret-encryption) |
| Built-in Agent Identities | [Built-in Agent Identities](rollback-change-specific.md#change-specific-rollback-built-in-agent-identities) |
| License Tier Defaults | [License Tier Defaults](rollback-change-specific.md#change-specific-rollback-license-tier-defaults) |

Conversational activity state and durable paused turns have their own focused file: [rollback-conversational-durability.md](rollback-conversational-durability.md).

> **Secret-protection warning:** once any secret has been written or upgraded as a tenant-bound envelope, the previous build cannot read it and there is no plaintext fallback. Loss of the external master key makes every envelope-protected secret **unrecoverable by design** — restore the key from custody first and never substitute a placeholder, attempt brute force, or disable key validation to get running.

Use the general procedure above first (Steps 1–7), then the section for the change being rolled back.

