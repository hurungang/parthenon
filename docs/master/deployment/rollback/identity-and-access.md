# Rollback — Identity and Access

Rollback procedures for the identity and access capability: startup configuration validation, identity-provider configuration, permission resource-type naming, and service-to-service access policy.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) before any procedure here, and its **Steps 6–7** afterwards. Database downgrades are destructive — confirm the pre-deployment backup and recorded revision first.

> **Boundary rule for every procedure on this page:** only Control Center connects to the database. Never grant Agent Runtime or Communication Hub database access, credentials, or a workaround route during a rollback. Certificate validation, signed internal headers, and deny-event telemetry stay enabled throughout.

---

## Startup Validation and Configuration Sources

Rollback of the shift from provisioning external dependencies at startup to validating them at startup. Provisioning is the setup tool's responsibility; there is no migration to reverse.

*Historical annotation: `production-ready-configuration`.*

### Trigger Conditions

- Control Center refuses to start with a validation error because a previous build expected Keycloak admin credentials (`KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`) in the runtime environment
- Startup logs report an invalid identity-provider configuration or an unreachable infrastructure dependency (PostgreSQL, Redis, identity provider)
- The consolidated setup command was skipped or run incorrectly, leaving the identity provider unprovisioned
- Agent Runtime or Communication Hub fail readiness because Control Center is unreachable
- Configuration-source logging (`SERVICE_BOOTSTRAP_SOURCE_LOG`) shows a misconfigured infrastructure connection

### Steps

1. **Stop all three backend services.** Leave PostgreSQL, Redis, and the identity provider running. Completion: no backend service is serving against a half-configured environment.
2. **Redeploy the previous images** in standard order: Control Center → Agent Runtime → Communication Hub. Completion: all three report healthy at the previous versions.
3. **Restore only what the previous build requires.** If the target build provisions the identity provider at startup, return its Keycloak admin credentials to Control Center. Completion: startup logs show the previous build performing its expected startup path.
4. **Clean up variables the target build does not use (optional).** If the rollback is clean, remove the per-component infrastructure variables (`POSTGRES_*` in favour of `DATABASE_URL`, `REDIS_*` in favour of `REDIS_URL`, `OIDC_ISSUER_URL`, `OIDC_CLIENT_SECRET`, `SERVICE_BOOTSTRAP_SOURCE_LOG`). Leaving them is harmless but keeps the environment ambiguous.
5. **Validate.** Health endpoints respond, the identity provider is reachable, authentication and authorization flows work, and a test agent interaction completes end-to-end.

### Guardrails

- Do **not** leave Keycloak admin credentials on a runtime container once the validating build is stable — only the setup tool may hold them.
- Keep the setup tool (`setup/`) as the single provisioning entry point; do not revive ad-hoc init scripts such as the legacy local-dev or agent-client repair scripts.
- Do **not** re-enable startup provisioning as a permanent workaround — fix the setup flow instead.

---

## Identity Provider Configuration

Database-backed OIDC provider configuration, plus the one-time migration from the legacy `config/identity.yaml` file.

*Historical annotation: `refine-oidc-integration` (migration `49ab45b8226e`).*

### Trigger Conditions

- The OIDC migration caused schema issues, data loss, or constraint violations
- Control Center fails to start on super-admin credential errors (`SUPER_ADMIN_PASSWORD_HASH` is not a valid hash)
- The OIDC Provider Registry cannot initialize, or OIDC discovery fails for every configured provider
- The one-time `config/identity.yaml` → database migration fails (missing secret-encryption key, invalid file content, partial rows)
- OIDC login fails for all users after configuration, and super admin has already been disabled
- Super admin login is broken (wrong credentials, disabled flag, or hash mismatch)

### Failure-Point Guidance

**Migration fails before completing.** Downgrade to the last known-good revision to clean up partial schema, correct the migration cause, re-apply to head. If the schema is unrecoverably corrupted, restore the pre-deployment backup and re-run.

**Control Center fails to start.** Check super-admin credential errors first — the value must be a valid password hash, not plaintext. Then check OIDC Provider Registry errors: an empty registry with no database configuration is valid. A code-level defect requires redeploying the previous Control Center image.

**The one-time file migration fails.** Confirm the file is readable by the Control Center process and that the secret-encryption key required to store provider client secrets is present. The migration is idempotent: remove any partially created provider rows and restart Control Center to retry. There is **no runtime YAML fallback** — current builds resolve provider configuration from the database only, so do not admit traffic with a half-migrated identity plane.

**OIDC login fails after configuration.** Keep super admin enabled until OIDC is proven working. Use super admin access to correct the provider in the System Config UI, and use the connection and login test actions to validate without affecting other users. If OIDC is misconfigured and super admin is already disabled, re-enable super admin through the operational runbook, then correct the provider.

### Full Rollback Steps

1. **Stop Control Center and the Web UI.** Leave PostgreSQL and Redis running. Completion: neither service can write against a reverted dataset.
2. **Revert the migration** to the recorded pre-deployment revision. This removes the super-admin credential store and the provider-config audit table, reverts the provider-config schema and its enum values, and removes the per-scope setup-state columns. Database-stored provider configuration created through the UI or the migration is lost — export it first if it must be reconstructed.
3. **Restore the one-time source only if the target build needs it.** If the target predates database-backed provider configuration and reads the legacy file, restore `config/identity.yaml` and its mount, and restore the deprecated `OIDC_*` variables for that build. Current builds never read the file at runtime: for them, the file is needed only while the one-time migration is still pending.
4. **Redeploy the previous Control Center and Web UI images**, removing the `SUPER_ADMIN_*` variables if the previous build does not support them.
5. **Validate.** Health responds; OIDC login works against the database-backed provider configuration (or the previous build's legacy source); the setup wizard appears when neither database configuration nor a legacy source exists.

### Guardrails

- Do **not** disable super admin during a partial rollback — keep the recovery path open until OIDC login is verified.
- Do **not** delete `config/identity.yaml` before the one-time migration has completed; afterwards it is inert. It is never a runtime configuration source for current builds.
- Do **not** leave deprecated `OIDC_*` variables set after the migration is verified — they imply a configuration source that no longer exists.
- Do **not** grant Agent Runtime or Communication Hub database access during the rollback.

---

## Resource Type Namespacing

Rollback of the `module::submodule` resource-type naming used by permissions and policies.

*Historical annotation: `namespace-resource-types` (migration `868d278f04db`).*

### Trigger Conditions

- The permission engine returns 403 for legitimate requests that previously succeeded
- Wildcard evaluation (`*::*`, `module::*`) fails to match the expected modules
- Policy endpoints reject valid namespaced resource types with validation errors
- Legacy flat values remain unmigrated in policy statements or policy resources after the upgrade ran

### Steps

1. **Stop Control Center.** Leave PostgreSQL, Redis, Agent Runtime, Communication Hub, and all other services running. Completion: no writes can occur against a partially migrated policy dataset.
2. **Revert the data migration** to the previous revision. The downgrade reverses the one-to-one renames and restores the legacy wildcard form. Consolidations can only map back to a single representative value (trails to conversation permissions; consolidated system permissions to the permissions type), and any policy statements or resources created after the migration in the namespaced form are left unchanged — this is a best-effort reversal, not a full undo.
3. **Deploy the previous images** for Control Center, Agent Runtime, Communication Hub, and the Web UI.
4. **Restart in standard order:** Control Center → Agent Runtime → Communication Hub → Web UI, waiting for each health check.
5. **Verify legacy compatibility.** Log in as a system administrator; every permission page loads without 403s. Role policy statements show legacy flat resource types. Creating a policy with a legacy flat type persists and passes validation. The standard smoke test passes.

### Guardrails

- Do **not** leave the updated backend running against downgraded data — stop Control Center before the downgrade.
- Do **not** grant Agent Runtime or Communication Hub database access during the rollback.
- Do **not** skip the legacy compatibility check — flat resource types must work after the rollback.

---

## Service-To-Service Access Policy

Rollback of the caller-specific internal API allowlist between Control Center, Agent Runtime, and Communication Hub.

*Historical annotation: `service-segregation-security-audit`.*

### Trigger Conditions

Initiate this rollback if any of the following occur during or after enforcing the allowlist:

- Sustained failures on legitimate agent execution or communication workflows
- Persistent mTLS handshake failures across internal service calls
- High deny-event volume on expected allowlisted routes
- Revocation-check instability causing broad fail-closed call rejection

### Steps

1. **Downgrade the policy mode to audit.** Set the internal API policy mode from enforce to audit on Control Center, keeping deny-event logging enabled. Completion: internal workflows recover and deny telemetry continues.
2. **Revert caller images if needed.** Roll Agent Runtime and Communication Hub back to last known-good images that match the previous allowlist contract. Completion: service health is stable and known-good call patterns resume.
3. **Roll back the allowlist version.** Restore the previous approved allowlist policy bundle version on Control Center. Completion: deny rates normalize for legitimate traffic while non-contract traffic remains denied.
4. **Repair certificate and identity state (conditional).** If a certificate mismatch, renewal failure, or identity-mapping regression is confirmed: rotate affected service certificates, re-bootstrap caller service identity, and validate revocation checks and trust-chain health. Completion: mTLS and identity validation pass consistently for both caller services.
5. **Stabilize and re-qualify.** Run in audit mode until a clean validation window completes, then re-attempt the enforce cutover through the operational runbook. Completion: zero unresolved allowlist drift and an acceptable deny-event baseline.

### Guardrails

- Do **not** disable service certificate validation.
- Do **not** disable deny-event telemetry during rollback.
- Do **not** grant direct database access to Agent Runtime or Communication Hub.
