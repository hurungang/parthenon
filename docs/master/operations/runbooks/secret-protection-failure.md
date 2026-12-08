# Runbook: Secret Protection Failure

Operator triage for envelope-encrypted tenant secrets. Applies whenever Control Center runs the envelope-encryption build; Control Center is the only service that holds key material or decrypts, so all evidence here is in `backend/logs/control-center.log` and the Control Center audit records.

Terms: **external master key (KEK)** — held by operators outside the database; **wrapped per-tenant data key (DEK)**; **platform scope** — rows with no tenant assignment; **key version** and **external key generation**; **rotation run**; **backfill**; **verification** (the secrets audit).

**Ground rules**

- Never ask for, print, or paste a secret value, ciphertext, wrapped key, or nonce. Permitted identifiers only: tenant or `platform`, location (logical table and column), key version, external key generation, outcome.
- A protection failure is **not** an authorisation denial and **not** a credential expiry. Do not ask the tenant to re-enter credentials for a decrypt/unwrap/binding failure.
- Never "repair" by blanking a row, re-encrypting under another scope, or substituting a key. Escalate with the event fields and run identifier.
- If the external key and every copy in custody are truly lost, the protected secrets are permanently unrecoverable. A database backup does not help. This is the documented property, not a defect.

---

## 1. First Triage

1. Find the event in `control-center.log` and read tenant/scope, location, key version, external key generation, and outcome. Do not ask for the value.
2. Ask what changed recently: a restart, a restore, a key change, a rotation, a tenant creation, or a new deployment.
3. Decide the blast radius: one row, one location, one tenant, or platform-wide.
4. Decide the class from the metric/event: decrypt, unwrap, binding, corruption, startup validation, backfill/rotation progress, or write-protection gap.
5. Route: binding failures and plaintext-suspect rows are **security incidents**; unwrap and startup failures are **availability incidents**; backfill/rotation issues are **change-window work**.

| Symptom | Likely cause | Action |
|---|---|---|
| One row or one location fails; everything else works | Corrupt/truncated value, or a single row written by an old build | Confirm from the audit which rows are affected; restore that value from its owner or backup. Never blank it silently |
| Failures cluster on one tenant | That tenant's data key is missing, retired without conversion, or wrapped under a generation a replica cannot unwrap | Check the tenant's key record and rotation status; resume that tenant's rotation if incomplete. Do not touch other tenants |
| Failures are platform-wide | External key absent, wrong generation, or changed without rotation; or one replica has a different key | Compare key identifier and generation on every replica; see §2 and §6 |
| Failures are binding (AAD) mismatches | Ciphertext copied between rows, tenants, or columns — tamper or a bad manual restore | Stop and treat as a security incident; see §5 |
| Failures appear intermittently across requests | One Control Center replica has a different key or lacks the previous-key slot | Align the secret on all replicas and rolling-restart; see §6 |

---

## 2. Missing or Wrong Key After Restore

The most common cause is a restored database paired with the wrong key generation, or a key that was replaced instead of rotated.

| Symptom | Likely cause | Action |
|---|---|---|
| Most/all secrets fail immediately after a database restore | Restored database carries a different key generation than the key now configured | Restore the key generation that matches the backup (it should be recorded with the backup). Reads resume once the matching key is in place |
| The key value was replaced rather than rotated | New key active without the old key available | Put the retired generation into the previous-key slot on every replica, then perform a master-key rotation to re-wrap the data keys under the new key. If the previous key is gone, the data is unrecoverable |
| A master-key rotation was started and interrupted, then the previous-key slot was removed | Stored wrapped keys still reference the old generation | Restore the previous-key slot, resume the same rotation run, and only remove the slot after every scope reports the new generation |
| Restore works but one replica fails while others succeed | That replica did not load both keys, or loaded a different key identifier | Align the key set on all replicas and rolling-restart; verify the identifier per replica |

---

## 3. One Tenant's Secrets Failing

| Symptom | Likely cause | Action |
|---|---|---|
| One tenant's decrypt calls fail; other tenants unaffected | The tenant's data key is missing, retired without every row converted, or wrapped under a generation this replica cannot unwrap | Check the tenant's key record and rotation status; verify all replicas share the key set; resume/complete that tenant's rotation. Do not touch other tenants |
| Tenant reports failures right after being created | Adoption re-protection did not complete for the adopted rows | Re-run backfill for that tenant's locations; confirm the adopted rows are protected and the old scope no longer decrypts them |
| A tenant rotation finished but failures persist | Rows still on the old generation, or a reader replica cached the retry state | Confirm coverage for that tenant, verify zero old-generation rows, then retry a real tool/model call; align replicas |
| Single tenant fails after a key-destruction/offboarding step | Key destroyed while tenant data or a backup still depended on it | Unrecoverable by design; stop, preserve evidence, and escalate. Do not attempt key substitution |

---

## 4. Rotation Stalled, Failed, or Backfill Partial

| Symptom | Likely cause | Action |
|---|---|---|
| Rotation status `running` but processed count frozen | Operator session dropped, database contention, or a batch failing repeatedly | Read the persisted run record for last error and cursor; resume the same run. **Never start a second run for the same scope.** Tune batch size only after the cause is understood |
| Rotation run ended `failed` | Per-row failure or an unexpected error aborted the run | Inspect the run's last error and cursor; resume the same scope. Do not retry blindly against another scope's key |
| Old generation still present after the expected run window | Re-encryption incomplete | Reads still succeed on the old generation, but the old key cannot be retired. Resume before any key-destruction step |
| Backfill partially complete; some locations still legacy | Run interrupted, per-row failures, or rows added by an older writer | Re-run backfill (idempotent; resume from the printed cursor), inspect per-row failures, confirm the writer is the new build, then verify |
| Backfill finished but coverage is below 100% | A location was never registered, or residual rows were missed | Do not sign off. Identify the location and residual rows and re-run the audit |
| Plaintext-suspect rows appear after cutover | A write path is still storing plaintext (old build or unregistered path) | Find the location, fix the writer, run backfill, and confirm the suspect gauge returns to zero and stays there |
| Write-protection ratio is not exactly 1.0 | A protected write failed or a path bypassed the façade | Treat as a defect or an old build running; stop the rollout and investigate |
| A single rotation command refuses to run | One-running-run rule, previous key not configured, or no resumable run | Read the refusal reason; complete or explicitly abandon the existing run first. Do not force a parallel run |

---

## 5. Binding Failure or Tamper

| Symptom | Likely cause | Action |
|---|---|---|
| Binding (AAD) failure on a specific record | Ciphertext moved between rows, tenants, or columns — tamper, or a bad manual restore | **Security incident.** Isolate the record, preserve evidence, restore the legitimate value from its owner/backup, review access records. Never retry against another key |
| Binding failures across one tenant's locations | Rows were copied between tenants or restored into the wrong tenant | Treat as tamper; determine the source tenant and whether the same ciphertext exists elsewhere; notify security before any cleanup |
| Record-level corruption failure | Truncated or damaged envelope | Restore that value from its owner or backup; the audit marks the record unreadable. Do not blank it |
| Audit trail is missing a rotation run | The `secret_rotation` audit event could not be persisted | Investigate the audit-write failure before relying on the run history; record the run identifier manually |

---

## 6. Startup Key Validation and Placeholder Keys

| Symptom | Likely cause | Action |
|---|---|---|
| Control Center refuses to start; log shows startup key validation refused | External key absent, still the published placeholder, too weak, or unloadable, with production environment | Provision the real key and identifier in the secret store for every replica, then restart. **Never disable validation to start.** See [startup-validation-failure.md](startup-validation-failure.md) |
| Production running with the placeholder key | Key never provisioned, environment label mis-set, or an old environment file reused | Stop the rollout, provision the real key on all replicas, restart, and re-run the audit. Rotate any secret that may have been written under the placeholder |
| Startup warning repeats in non-production | Placeholder or short key in development/staging | Expected safety warning; replace with a real key when the environment is shared or holds real credentials |
| Intermittent decryption failures across requests | One replica has a different key or is missing the previous-key slot | Align the secret on all replicas and rolling-restart; verify the key identifier per replica |
| CA decryption also fails | The external master key is used for CA material as well as tenant secrets | A changed key breaks both; restore the correct key or rotate properly. See [certificate-security.md](certificate-security.md) |

---

## 7. Verification and Closure

- Re-run the secrets audit; it must report zero legacy rows and zero plaintext-suspect rows for every location, with coverage at 100%.
- Confirm every Control Center replica reports the same key identifier, generation, and (during a rotation only) previous-key slot.
- Confirm rotation status shows the new generation for every scope and no old-generation rows remain.
- Perform one real tool/model call for the affected tenant before closing.
- Record the run identifier, scope, outcome, and the generations active during the incident. Capture the operator-session summary of the rotation/backfill/audit run with the record.
- If any secret value, key fragment, ciphertext, wrapped key, or nonce appeared in a log, trace, audit record, or export, open a leak incident — it is a leak, not a formatting bug.

---

## Related

- [mcp-credential-error.md](mcp-credential-error.md) — distinguish a protection failure from a genuine credential expiry/revocation.
- [startup-validation-failure.md](startup-validation-failure.md) — key validation at startup, alongside database/Redis/OIDC checks.
- [certificate-security.md](certificate-security.md) — the same external master key protects CA material.
- [tenant-adoption-and-scope-denials.md](tenant-adoption-and-scope-denials.md) — adopted rows must be re-protected for the adopting tenant.
- Monitoring: Secret Protection metric group in [../monitoring-metrics.md](../monitoring-metrics.md), alerts in [../monitoring-alerts.md](../monitoring-alerts.md), dashboard in [../monitoring-dashboards.md](../monitoring-dashboards.md).
- Logging: [../logging-security.md](../logging-security.md) under Secret Protection Log Events.
