# Operations Notes: Encrypt Tenant Secrets

Applies whenever Control Center runs the envelope-encryption build. The external master key is
held by operators outside the database; **Control Center is the only service that holds key
material or decrypts**. Agent Runtime and Communication Hub never receive a key, a data key, or a
stored envelope, so none of the key events below exist in their logs.

Terms used here follow [tech-spec.md](tech-spec.md): *external master key (KEK)*, *wrapped
per-tenant data key (DEK)*, *platform scope* (rows with no tenant assignment), *key version*,
*external key generation*, *rotation run*, *backfill*, *verification*.

---

## 1. Monitoring

The Control Center alerting contract is defined on the signals below. **Labels must never carry a secret value, ciphertext, wrapped
key bytes, key material, a nonce, or any tenant-identifying secret material.** Permitted labels
are: tenant identifier or platform scope, registry location name, key version, external key
generation, and outcome. Never emit a credential name or value, a host or URL drawn from a secret
field, or a hash of a secret.

| Signal | Threshold | Action |
|---|---|---|
| `secret.protection.decrypt_failures_total` (labels: tenant, location, error class) | Any sustained non-zero rate in production; more than a handful in 5 minutes | Page on-call. Check key identifier/generation against the stored envelope, whether a rotation is running, and whether a restore occurred (§4). |
| `secret.protection.unwrap_failures_total` (labels: scope, external key generation) | Any occurrence | Treat as key-custody incident: the KEK or wrapped DEK cannot be unwrapped. Verify key presence and generation on **every** replica; do not restart-loop a replica with a bad key. |
| `secret.protection.binding_failures_total` (labels: tenant, location) | Any occurrence | **Security event.** AAD mismatch means ciphertext was moved between tenant, column, or record, or a value arrived with the wrong binding. Investigate as tamper (§4), preserve evidence, do not retry against another key. |
| `secret.protection.corruption_failures_total` (labels: location) | Any occurrence | Row-level failure. The audit marks the record unreadable; restore that value from its owner or backup, never blank it silently. |
| `secret.key.startup_validation_failures_total` | Any occurrence | Startup was refused (production) or warned (non-production). Block rollout until the key is valid; see §4 and the startup runbook. |
| `secret.protection.legacy_rows` (gauge, labels: location) | Should trend monotonically to zero during backfill; no decrease over 24 h of an active run | Backfill is not progressing or is failing per-row. Re-run with the same cursor and inspect failure counts. |
| `secret.protection.plaintext_suspect_rows` (gauge, labels: location) | Greater than zero at any time after cutover | Critical: a write path is still storing plaintext. Find the location, check for an unregistered path or an old-format blob, run backfill, and fix the writer. |
| `secret.protection.coverage_ratio` (envelope-protected ÷ registered rows, per location) | Below 100% after backfill is declared complete | Do not sign off. Identify the location and residual rows, and re-run `python -m app.cli secrets-audit`. |
| `secret.rotation.runs_failed_total` (labels: scope, phase) | Any run ending `failed` | Inspect the run's last error and resume cursor; a failed run must not be retried blindly against another scope's key. |
| `secret.rotation.progress_ratio` (labels: scope) | No increase in processed records for 15 minutes while status is `running` | Treat as stalled (§4): check the run cursor, database health, and whether the operator session stopped. Resume, do not start a second run for the same scope. |
| `secret.rotation.old_generation_remaining` (labels: scope, key version) | Greater than zero for longer than the expected run window | Re-encryption incomplete. Reads still succeed on the old generation, but the old key cannot be retired. Resume before any key-destruction step. |
| `secret.verification.failures_total` | Any non-zero exit from `python -m app.cli secrets-audit` | Not clean: remains legacy or plaintext-suspect work. Re-run backfill and re-verify. |
| `secret.protection.new_secrets_total` vs `secret.protection.protected_new_secrets_total` (labels: location) | Ratio must be exactly 1.0 | A protected write failed or a path bypassed the façade. Any divergence is a defect or a rollout of old code; stop and investigate. |
| `secret.key.age_days` (labels: key identifier) | Above the agreed rotation policy interval | Schedule a master-key rotation (§5); no emergency unless compromise is suspected. |

Alert routing: binding failures and plaintext-suspect rows are **security alerts**; unwrap and
startup failures are **availability alerts** (credentials stop working platform-wide for the
affected scope); backfill/rotation signals are **change-window alerts**.

---

## 2. Logging

### What is logged

Protection failures and operator runs record what is available of: tenant identifier or `platform`
scope, **location** (logical table and column name, never the value), key version, external key
generation, outcome, and the typed error class. Rotation and backfill additionally record
batch/processed/failed counts and whether it was a dry run; rotation runs are also persisted as
`secret_rotation` tenant audit events (scope, versions, counts, trigger only).

Representative messages (all in `backend/logs/control-center.log`):

| Message / event | Meaning |
|---|---|
| `secret.key.validation_refused variable=CREDENTIAL_VAULT_KEY strength=… environment=production` | Production startup refused: the master key is missing, a known placeholder, weak, or unloadable. |
| `secret.key.validation_warning variable=CREDENTIAL_VAULT_KEY strength=… environment=…` | Non-production startup continued with an unsafe key; the risk is explicit. |
| `Master-key rotation refused: …` / `Data-key rotation refused: …` | `secrets-rotate-kek` / `secrets-rotate-tenant` rejected the run (one-running-run rule, missing previous key, no resumable run). |
| `Master-key rotation raised an unexpected error: …` / `Data-key rotation raised an unexpected error: …` | The run aborted; inspect the persisted `key_rotation_runs` row (`secrets-rotation-status`) for the cursor and last error. |
| `Secret backfill failed for <location> record=<id> tenant=<id>: <typed error>` | One row could not be converted; the run continues and the failure is counted. Messages are redacted before logging. |
| `Secret backfill error for <location> record=<id> tenant=<id>: …` | Unexpected per-row error (same isolation and redaction rules). |
| `Adoption re-protection failed for <table.column> record=<id> tenant=<id>: …` | A single adopted row could not be re-protected; tenant creation still completes and the row is retried by the next backfill. |
| `Failed to write secret_rotation audit event <scope>` | The rotation run completed but its audit record could not be persisted; investigate before relying on the audit trail. |
| `Failed to decrypt credentials …` | A stored credential could not be decrypted (e.g. model listing); tenant/location context is kept, the value is never logged. |

The `secret_rotation` tenant audit event type is the durable record of every rotation run: it names
the scope, from/to key versions, counts, and trigger actor, and contains no secret or key material.

`secrets-audit`, `secrets-backfill`, and the rotation commands print their summary to the operator's
session; capture it with the run record. It contains counts and locations only, never a value.

### What must NEVER be logged

Plaintext secret values; the external master key or any fragment of it; wrapped or unwrapped data
key bytes; nonces; ciphertext or envelope bytes; Authorization headers or tokens copied out of a
provider error; and any field whose only content is a secret. The log-redaction filter is attached
to decrypt and OAuth failure paths precisely because provider error text can echo request content.
A secret-shaped value appearing in any log, trace, audit record, or export is an incident in its
own right — treat it as a leak, not a formatting bug.

### Investigating a decryption failure

1. Find the event in `backend/logs/control-center.log` and read the tenant/scope, location, key
   version, and external key generation. Never ask for the value.
2. Check whether the platform recently restarted, restored, or rotated. A key-generation mismatch
   after a restore or a partial rotation is the most common cause.
3. Confirm every Control Center replica holds the same key identifier and, during a rotation, the
   previous-key slot. An intermittent failure that moves between requests is a replica-key mismatch.
4. Check whether the record was copied or restored between tenants/columns/rows — a binding failure
   is tamper, not a key problem, and must be escalated as a security event.
5. Confirm the value is not corrupt/truncated; the audit lists affected locations without values.
6. If the failure is scoped to one tenant, only that tenant's data key is in question. If it is
   platform-wide, suspect the external key itself.
7. Do not attempt to "repair" by re-encrypting under another scope, blanking the row, or
   substituting a key. Escalate with the event fields and run identifier.

---

## 3. Dashboards

Add a **Secret Protection** dashboard (Control Center only). Panels:

- **Coverage** — protected ÷ registered rows per location, as a percentage; the headline number for
  compliance sign-off.
- **Legacy and plaintext remaining** — two time series per location; both must reach zero and stay
  there. Annotate the backfill start and completion.
- **Failures by tenant** — decryption, unwrap, and binding failures broken down by tenant/scope, so
  one tenant's incident is visibly isolated from a platform-wide key problem.
- **Key state** — active key identifier, external key generation, key age, startup validation
  outcome per replica, and whether a previous-key slot is configured.
- **Rotation state** — one row per run: scope, status, processed/total, failed, cursor present, last
  error, duration; plus a stalled indicator.
- **Write protection rate** — new secrets created versus protected on write; must be flat at 100%.
- **Verification history** — last verification verdict and time, with the count of non-clean
  locations.

Do not put any credential value, ciphertext, or secret-derived identifier on a dashboard.

---

## 4. Common Issues / Runbook

| Symptom | Likely cause | Action |
|---|---|---|
| Control Center refuses to start; log shows `secret.key.validation_refused` | External key absent, still the published placeholder, too weak, or unloadable, with `ENVIRONMENT=production` | Provision the real key and identifier in the secret store for every replica, then restart. Never disable validation to start. See [startup-validation-failure.md](../../master/operations/runbooks/startup-validation-failure.md). |
| All or most secrets fail to decrypt right after a restore or key change | Restored database paired with the wrong key generation, or the key was replaced instead of rotated | Restore the key generation that matches the backup (recorded with it). If the value was replaced, re-wrap from the previous key with `python -m app.cli secrets-rotate-kek` (set `CREDENTIAL_VAULT_KEY_PREVIOUS` and `CREDENTIAL_VAULT_KEY_PREVIOUS_ID` to the retired generation first); if the previous key is gone, the data is unrecoverable. |
| One tenant's secrets fail while others work | That tenant's data key is missing, retired without conversion, or wrapped under a generation this replica cannot unwrap | Check the tenant's key record with `python -m app.cli secrets-rotation-status`; verify all replicas share the key set; resume/complete that tenant's rotation with `python -m app.cli secrets-rotate-tenant --tenant <slug|id> --resume`. Do not touch other tenants. |
| Rotation run shows `running` but processed count is frozen | Operator session dropped, database contention, or a batch failing repeatedly | Inspect `secrets-rotation-status` for the last error and cursor; resume the same run (`secrets-rotate-kek --resume` or `secrets-rotate-tenant --tenant … --resume`). Never start a second run for the same scope. Raise `SECRET_ROTATION_BATCH_SIZE` only after the cause is understood. |
| Backfill partially complete; some locations still legacy | Run interrupted, batch failures, or rows added by an older writer | Re-run `python -m app.cli secrets-backfill` (idempotent; `--after <cursor>` resumes from the printed cursor), inspect per-row failures, and confirm the writer is the new build. Re-verify with `secrets-audit` afterwards. |
| Adopted legacy rows left unprotected after tenant creation | Adoption path skipped re-protection, or rows were adopted before the new build | Re-run `python -m app.cli secrets-backfill` for the adopting tenant's locations; confirm `secrets-audit` shows the adopted locations protected and that the old scope no longer decrypts them. |
| Binding (AAD) failure on a specific record | Ciphertext copied between rows, tenants, or columns — tamper or a bad manual restore | Treat as a security incident: isolate the record, preserve evidence, restore the legitimate value from its owner/backup, and review access logs. Never retry against another key. |
| Production running with the placeholder key | Key never provisioned, `ENVIRONMENT` mis-set, or an old environment file reused | Stop the rollout, provision the real key on all replicas, restart, and re-run `secrets-audit`. Rotate any secret that may have been written under the placeholder. |
| Startup warning repeats in non-production | Placeholder or short key in development/staging | Expected safety warning; replace with a real key when the environment is shared or holds real credentials. |
| Intermittent decryption failures across requests | One Control Center replica has a different key or is missing the previous-key slot | Align the secret on all replicas and perform a rolling restart; verify the key identifier per replica. |

---

## 5. Key Lifecycle Procedures

### Scheduled master-key rotation (no data movement)

1. Generate a new high-entropy key and a new key identifier; stage both in the secret store.
2. Place the **current** key in `CREDENTIAL_VAULT_KEY_PREVIOUS` alongside the new active key on
   **every** Control Center replica, then roll the replicas so each loads both. Set
   `CREDENTIAL_VAULT_KEY_PREVIOUS_ID` to the generation identifier recorded in the existing
   `tenant_data_keys.external_key_generation` values (the old `CREDENTIAL_VAULT_KEY_ID`); it must
   match those rows or the rotation cannot locate and unwrap the stored wrapped keys. (If unset it
   defaults to `<CREDENTIAL_VAULT_KEY_ID>-previous`, which only matches when the retired identifier
   followed that convention — when in doubt, set it explicitly.)
3. Optionally preview with `python -m app.cli secrets-rotate-kek --dry-run`, then run
   `python -m app.cli secrets-rotate-kek`. It unwraps each data key with the previous key and
   re-wraps it under the new key, updating the external key generation; no tenant data is rewritten.
4. Reads and writes continue throughout. Interruption is safe; resume the same run with
   `python -m app.cli secrets-rotate-kek --resume`. `secrets-rotation-status` shows progress.
5. Verify: every data key unwraps with the new key (`secrets-rotation-status` lists the new
   generation for every scope), no row was rewritten, and `secrets-audit` is clean.
6. Remove the previous-key slot from all replicas and restart them. Retain the retired key only as
   long as a backup that depends on it is retained, then destroy it through custody records.

### Per-tenant data-key rotation (batched re-encryption)

1. Confirm no other run is active for the tenant (`python -m app.cli secrets-rotation-status`), and
   that the external key is stable.
2. Optionally preview with `python -m app.cli secrets-rotate-tenant --tenant <slug|id|platform>
   --dry-run`, then run `python -m app.cli secrets-rotate-tenant --tenant <slug|id|platform>`. A new
   data-key generation is created and that tenant's envelopes are re-encrypted in batches with fresh
   binding; other tenants are untouched. Use `--tenant platform` for pre-adoption rows with no
   tenant assignment.
3. Reads continue on whichever generation an envelope carries. Interruption resumes with
   `--resume` from the persisted cursor. Tune `SECRET_ROTATION_BATCH_SIZE` only after the cause of a
   slow run is understood.
4. The old generation is retired only after every row is confirmed converted. Verify the tenant's
   coverage (`secrets-audit`), `secrets-rotation-status`, and a real tool/model call for that tenant
   before retiring.
5. Record the run identifier and outcome; no maintenance window is required.

### Compromise response

1. **Contain** — rotate the external master key first (re-wrap only). Assume any key material that
   may have leaked is the KEK.
2. **Re-key data** — rotate data keys for the affected tenant, or for every tenant if the exposure
   was platform-wide or the database plus key were both exposed.
3. **Advise upstream rotation** — because protected values were once readable (or may have been),
   tenants must rotate the corresponding credentials at the vendor: MCP server/session credentials,
   model and decision provider API keys, identity-provider client secrets, notification channel
   credentials, and agent authorisations.
4. **Evidence** — preserve logs and audit records, confirm no secret material was written to logs or
   backups, and record which generations were active during the exposure window.
5. **Validate** — re-run `python -m app.cli secrets-audit`, confirm zero plaintext and zero legacy rows, and confirm all
   replicas share the new key set.

### Key destruction and tenant offboarding

- Destroy a tenant's data key only after the tenant's data is deleted under the offboarding policy
  and any backup that contains it has passed its retention date.
- Destroying a key is a one-way operation: the wrapped data keys and every secret they protect
  become permanently unreadable. Record the destruction, the key identifier, and the scope in the
  custody log.
- Never destroy a key that a retained database backup still depends on; a restore would produce a
  database with unreadable secrets.
- Offboarding never exports secret values; there is no supported path to recover them.

### Unrecoverable on loss — the documented property

The external key is held only by operators, outside the database. Loss of the key (and of every
copy in custody) makes all protected secrets permanently unrecoverable; the platform cannot
regenerate them, and a database backup does not help. This is intentional: a stolen database copy
must yield nothing. Custody therefore requires at least the redundancy the business has agreed for
disaster recovery, kept separate from the database backup.

---

## 6. Master Operations Update Instructions

All target paths below were verified to exist except the one new runbook, which is explicitly
marked as new.

- **`monitoring.md`** — add a "Secret Protection" forwarding pointer in the topic index and
  "Where to Start" section, linking the protection dashboard, metrics, alerts, and runbook.
- **`monitoring-metrics.md`** — add a Control Center "Secret Protection & Key Custody" group with
  the metrics from §1 (protection failures, startup validation, legacy/plaintext gauges, coverage,
  rotation progress/stalled/failed, verification, write-protection rate, key age) and the label
  rule: identifiers and locations only, never values or ciphertext.
- **`monitoring-alerts.md`** — add alerts: `SecretDecryptionFailureSpike`,
  `SecretKeyUnwrapFailure`, `SecretBindingFailure` (security severity), `SecretStartupKeyRefused`,
  `SecretPlaintextRemaining`, `SecretLegacyRowsNotDraining`, `SecretRotationStalled`,
  `SecretVerificationFailed`, `SecretWriteProtectionGap`. Include threshold, severity, and first
  action from §1.
- **`monitoring-dashboards.md`** — add the "Secret Protection" dashboard definition from §3.
- **`monitoring-tenancy.md`** — add a cross-reference: protection failures are attributable per
  tenant; tenant-scoped failures must not be interpreted as platform-wide key loss.
- **`logging.md`** — add the Secret Protection log topic to the topic index and the forwarding
  pointers, and point to `control-center.log` and operator-captured rotation/backfill output.
- **`logging-security.md`** — add the secret-protection log entries from §2: the two startup
  validation events (`secret.key.validation_refused`, `secret.key.validation_warning`), the
  rotation/backfill/adoption failure messages, and the `secret_rotation` tenant audit event, with
  their required fields (tenant/scope, location, key version, generation, outcome) and an explicit
  "Sensitive Data Exclusions" subsection listing plaintext, key material, wrapped key bytes, nonces,
  and ciphertext as never-loggable.
- **`README.md`** — add the Secret Protection dashboard row to Dashboards; add secret-protection log
  keywords to Log Sources; add the runbook below to the Runbooks table.
- **`runbooks/mcp-credential-error.md`** — revise: distinguish a **protection failure** (decrypt,
  unwrap, binding, corruption — escalate, do not ask the tenant to re-enter credentials) from a
  **genuine credential failure** (revoked/expired — existing re-authentication guidance). Replace
  stale references to a separate MCP credential key with the external master key and the wrapped
  per-tenant data key.
- **`runbooks/certificate-security.md`** — update the `CREDENTIAL_VAULT_KEY` guidance: it is now the
  external master key for all tenant secrets, it must never be replaced without rotation, and a
  changed value breaks CA decryption as well as tenant secrets.
- **`runbooks/startup-validation-failure.md`** — add the key-validation failure event to the
  dependency table and resolution steps: missing/placeholder/weak key, production refusal versus
  non-production warning, and the "never disable validation" rule.
- **`runbooks/secret-protection-failure.md`** *(new)* — operator runbook covering: key loss, wrong
  key after restore, one tenant failing, binding/tamper failures, stalled rotation, partial
  backfill, and placeholder key in production, using the triage in §2 and §4.
- **`runbooks/api-key-auth.md`** and **`runbooks/tenant-adoption-and-scope-denials.md`** — add a
  one-line cross-reference only: a protection failure is not an authorisation denial, and adopted
  secrets must be re-protected for the adopting tenant.
- Do **not** add key or protection events to `logging-agents.md`: Agent Runtime and Communication
  Hub hold no key and emit no protection events by design.
