# Deployment Notes: Encrypt Tenant Secrets

This change replaces the single global vault key with tenant-bound envelope encryption. The
**external master key (KEK) is operator-held, lives outside the database, and is read only by
Control Center**. Agent Runtime and Communication Hub read no key variable, hold no key
material, and perform no decryption.

Deployment is **additive and progressive**: the schema change touches nothing that already
exists, dual-read code keeps working against the current estate, and conversion to envelopes
runs in the background. There is, however, a **point of no return** — once values are written
or upgraded to envelopes, the previous build can no longer read them (see §5).

Key sources: [tech-spec.md](tech-spec.md) (configuration, rollout strategy, CLI commands),
[architecture.md](architecture.md) (crypto boundary, failure modes), [data-model.md](data-model.md)
(key records, migration outline), [implementation-plan.md](implementation-plan.md) (phases 2, 4, 6, 7).

---

## 1. Environment Variables

| Variable | Purpose | Required / optional | Default behaviour | Read by |
|---|---|---|---|---|
| `ENVIRONMENT` | Selects the production safety rule for key validation (`production` vs non-production). | Existing platform setting; must be correct in every deployed environment. | Defaults to development. Production refuses an absent, placeholder, or weak key; non-production emits an explicit warning. | Control Center applies the key policy; all three services read it for their own runtime mode. |
| `CREDENTIAL_VAULT_KEY` | The operator-held **external master key (KEK)** that wraps and unwraps every per-tenant data key. The same variable already seals the CA key and agent tokens; its role broadens to the root of all secret protection. | Required. In production there is no usable default. | The shipped development placeholder is treated as unsafe: startup is refused in production and warned about elsewhere. | **Control Center only.** Never set on, or read by, Agent Runtime or Communication Hub. |
| `CREDENTIAL_VAULT_KEY_ID` | Non-secret label naming the active master-key generation. Recorded in envelopes and key records so an operator can tell which key produced a value. | Required in production (rotation and incident triage depend on it); optional with a default identifier elsewhere. | Defaults to a single primary identifier. | Control Center only. |
| `CREDENTIAL_VAULT_KEY_PREVIOUS` | The immediately previous master key, used **only** to unwrap and re-wrap data keys during a master-key rotation. Not used for normal encrypt or decrypt. | Optional; set only for the duration of a rotation. | Unset. When unset, only the active key can unwrap. | Control Center only. |
| `CREDENTIAL_VAULT_KEY_PREVIOUS_ID` | Non-secret identifier of the previous master-key generation. It must equal the `tenant_data_keys.external_key_generation` value already stored in the database (the old `CREDENTIAL_VAULT_KEY_ID`) so `secrets-rotate-kek` can select and unwrap the existing wrapped data keys. | Optional; set (with `CREDENTIAL_VAULT_KEY_PREVIOUS`) for the duration of a rotation. | When unset, defaults to `<CREDENTIAL_VAULT_KEY_ID>-previous`; set it explicitly whenever the retired identifier did not follow that convention. | Control Center only. |
| `SECRET_ROTATION_BATCH_SIZE` | Number of records processed per batch during data-key re-encryption and data-key re-wrap. | Optional. | A conservative built-in batch size (200). | Control Center only (rotation command). |
| `SECRET_BACKFILL_BATCH_SIZE` | Number of records processed per batch during legacy/plaintext conversion. | Optional. | A conservative built-in batch size (200). | Control Center only (backfill command). |

**Key strength requirement (in words, no value prescribed).** The external key must be a
full-length, high-entropy, machine-generated value matching the strength of the AES-256
algorithm in use. A human-memorable phrase, a truncated key, or anything supplied with a
published default is rejected in production and warned about in non-production. Key material is
never printed: configuration-source logging records only where a value came from, never the
value.

**Existing deployments.** `CREDENTIAL_VAULT_KEY` is already present in every environment and
already protects the CA key, agent tokens, and stored credentials. Do **not** simply replace its
value: un-rotated replacement makes every existing protected value unreadable. Change the value
only through the master-key rotation procedure in [operations.md](operations.md) §5.

Batch sizes affect throughput and transaction size only — never correctness or resumability.

---

## 2. Infrastructure Changes

**No new service, container, external dependency, or cloud key service.** The two new tables
(wrapped per-tenant data keys and rotation runs) live in the existing Control Center database
and are managed by the existing Alembic migration path.

Required infrastructure properties:

- **Key custody in the deployment's secret store.** Supply the external key through the
  platform's existing secret mechanism — a Kubernetes Secret in production (following the
  existing secret template pattern in `infra/helm/parthenon/templates/secrets.yaml`, populated
  from operator-managed values, never from committed values files) or the equivalent Compose
  environment wiring from an operator-held, uncommitted environment file in Docker Compose
  deployments.
- **Never in the database, a backup, a container image, a committed Helm values file, a
  repository file, or a log.** The database stores only **wrapped** data keys. A database dump or
  volume snapshot must remain worthless without the externally held key — that separation is the
  entire security property, so never co-locate the key with the database backup.
- **Identical value on every Control Center replica.** Horizontal scaling requires the same
  key, key identifier, and (during rotation) previous-key value on all replicas. A replica with a
  different key will fail every unwrap it serves and will present as an intermittent,
  load-balancer-dependent outage.
- **Rotation wiring.** The previous-key slot is populated on **all** replicas and the replicas
  are restarted **before** a master-key re-wrap run starts, so no replica is left able to read
  only one generation.
- **Backup and restore.** A database restore is only readable together with the master-key
  generation that was active when the snapshot was taken. Record the key identifier alongside
  each backup, keep retired key material for as long as a backup may be restored, and do not
  destroy a key while a backup that depends on it is still retained.
- **No key on the data plane.** Confirm the Agent Runtime and Communication Hub deployment
  manifests carry no key variables at all. Adding one is a boundary violation, not a
  configuration choice.
- **Existing on-disk CA material.** The CA private key remains an operational secret on disk
  and is outside this change. If an environment supplies the CA key pre-encrypted through the
  existing `CA_PRIVATE_KEY_ENCRYPTED` variable, confirm it still loads through the new vault
  before legacy-format support is retired, and re-protect it through the supported path.

---

## 3. Pre-Deployment Checklist

Complete and record every item before rolling the new Control Center image into production.

- [ ] **Database backed up** — full PostgreSQL backup taken and verified by restoring into a
      scratch database.
- [ ] **Current key captured** — the existing `CREDENTIAL_VAULT_KEY` value, its identifier, and
      its custody location recorded. Confirm it is not the published development placeholder.
- [ ] **Migration revision recorded** — current Alembic revision noted, and the new revision file
      under `backend/alembic/versions/` identified with a reviewed, reversible downgrade.
- [ ] **Secret-store entry exists in every environment** — development, staging, and production
      each have a key entry and the intended key identifier. Production has a real key, not a
      placeholder, and the correct `ENVIRONMENT` value.
- [ ] **Rollback material available** — previous image tags, the previous key (if any), and the
      ability to restore the pre-change backup are all confirmed reachable.
- [ ] **Key replicated to every Control Center replica** — the same key and identifier will be
      presented to all pods; no per-replica override exists.
- [ ] **Rotation inputs prepared** — if a rotation is planned for the rollout window, the previous
      key value and the new key value/identifier are both staged for all replicas.
- [ ] **Operator access confirmed** — an operator can execute `python -m app.cli secrets-audit`,
      `secrets-backfill`, `secrets-rotate-kek`, and `secrets-rotate-tenant` against Control Center
      with the production key loaded.
- [ ] **Point of no return agreed** — operations and security have accepted in writing that
      conversion is one-way and that rolling back past the first envelope write requires a
      database restore plus the matching key state (§5).
- [ ] **Batch sizes decided** — defaults accepted or explicit values chosen, and the expected run
      duration for the estate size estimated.

---

## 4. Migration Steps

Ordered, zero-downtime, multi-phase. Each phase is independently verifiable and leaves the
platform serving traffic. No phase takes an exclusive lock on a secret-bearing table; backfill and
rotation commit per batch.

### Phase 0 — Provision the external key (before any new build serves production)

- Generate a fresh, high-entropy key and store it in the secret store for every environment.
  Assign a key identifier for the active generation.
- Set the correct `ENVIRONMENT` value per environment.
- Do **not** reuse the development placeholder anywhere in production; the new build refuses it.
- Because strict startup is governed by `ENVIRONMENT`, this phase is a hard prerequisite: the
  first production replica running the new code will refuse to start without a valid key.

### Phase 1 — Apply the additive migration (old code keeps serving)

- Apply the pending migration to head. It adds only the data-key and rotation-run tables plus the
  protected MCP secret columns; it reads and rewrites no existing secret.
- Verify the migration is current and the new objects exist; confirm old code still starts and
  serves normally.
- Do not downgrade after later phases have written envelopes.

### Phase 2 — Deploy dual-read code

- Roll out the new Control Center build in a rolling fashion, all replicas with the same key
  values. Agent Runtime and Communication Hub need no configuration change and receive no key.
- The build reads **both** legacy single-key values and envelopes, and writes envelopes for new or
  updated secrets. Legacy values are upgraded opportunistically on read/next write.
- Verify startup key validation behaves as intended for the environment, then run canary checks:
  one MCP tool call, one model call, one OIDC sign-in.
- **Commit point:** from the first envelope write onward, the previous build cannot read that
  value. Treat this phase as the start of the no-return window.

### Phase 3 — Provision per-scope data keys

- Data keys are created lazily and race-safely the first time a scope needs one: the first protected
  write/read for a tenant, or the first row the backfill converts for it. No separate provisioning
  step or command is required, and two workers cannot create two `active` keys for one scope.
- For automation that wants keys ready before traffic, call the idempotent helper
  `seed_tenant_data_keys()` (`backend/app/core/key_management.py`). It ensures the platform-scope key
  and one active data key per tenant exist, reporting created-versus-skipped scopes only (never key
  material); re-running it is a no-op.
- Verify with `python -m app.cli secrets-rotation-status`: exactly one `active` key per tenant scope
  plus one for the platform scope.

### Phase 4 — Dry-run classification

- Run the read-only audit: `python -m app.cli secrets-audit` (`--json` for a machine-readable
  report). It classifies every registered location as envelope / legacy / plaintext-suspect /
  hashed / unreadable and flags credential-bearing base addresses; it writes nothing.
- Run the backfill in dry-run mode: `python -m app.cli secrets-backfill --dry-run`. Confirm its
  classification matches the audit and that every stored value is byte-identical afterwards.
- Confirm no secret value appears in either command's output. Resolve obvious write-path problems
  before a real run.

### Phase 5 — Backfill in batches

- Run `python -m app.cli secrets-backfill` for real. It converts plaintext OAuth client secrets
  (moving them out of the MCP server and session blobs, clearing the plaintext only after the
  protected copy is confirmed) and re-expresses legacy ciphertext as tenant-bound envelopes.
- It is resumable and idempotent: interrupting it and re-running resumes from the persisted cursor;
  re-running a completed batch is a no-op. Useful flags: `--batch-size N`, `--location TABLE.COLUMN`
  (repeatable), `--after <cursor>` (resume from a printed cursor), and `--json`. Tune the default
  with `SECRET_BACKFILL_BATCH_SIZE`.
- Watch progress, failure counts, and decryption errors while it runs. Normal traffic continues and
  a mixed estate is expected.
- For large estates, repeat until the remaining legacy and plaintext-suspect counts reach zero.

### Phase 6 — Verify zero plaintext

- Run `python -m app.cli secrets-audit` again. It must report every registered location as protected
  and exit successfully (exit code 0); any remaining legacy-format, plaintext-suspect, or unreadable
  location (or a credential-bearing base address) makes it exit non-zero. Its output contains counts
  and location names only, never a value.
- Re-run until clean. Do not proceed on a partial pass.

### Phase 7 — Confirm production strictness and exercise rotation

- Confirm production startup refuses an unsafe key (negative check in a non-production replica) and
  that the running production replicas booted with the real key. There is no switch to disable this:
  `ENVIRONMENT=production` always validates before serving traffic.
- Run a master-key re-wrap drill (`python -m app.cli secrets-rotate-kek --dry-run`, then without
  `--dry-run`; `--resume` continues an interrupted run) and a single-tenant data-key rotation
  (`python -m app.cli secrets-rotate-tenant --tenant <slug|id|platform>`, with the same
  `--dry-run`/`--resume` flags) against a staging estate (or a low-risk tenant in production) to
  prove zero-downtime reads and resumability before relying on them in an incident. Reads must keep
  succeeding throughout; `python -m app.cli secrets-rotation-status` shows key generations and run
  progress.

### Phase 8 — Retire legacy support (later release)

- Only after `python -m app.cli secrets-audit` has been clean across a full release and the estate is fully
  converted, ship the release that removes legacy-format reading.
- From that release onward, no pre-change build can read any protected value, with or without a
  database restore to the pre-change schema. Record the retirement date against the point of no
  return.

---

## 5. Rollback Procedure

Rollback is **phase-dependent**. Rolling back code is not the same as rolling back data.

### Phase 0–1 (key provisioned, additive migration only)

- No protected value has changed. Redeploy the previous image or leave the additive schema in
  place — old code ignores the new tables and columns.
- The migration may be downgraded safely **only** while no envelope has been written and no
  rotation run exists; the downgrade removes only what was added.

### Phase 2 (dual-read code running, before any envelope write or upgrade)

- Redeploy the previous Control Center image. No conversion has happened, so the previous build
  reads every value normally.
- Verify with the audit that the estate is still legacy/plaintext only.

### After the first envelope write (practical point of no return for code rollback)

- The previous build **cannot read** any value already written or upgraded as an envelope. Reads
  fail closed; there is no plaintext fallback.
- Options, in order of preference:
  1. **Fix forward** — redeploy the current build; this is the correct response to a code defect.
  2. **Restore the pre-change database backup together with the exact key state** that was active
     at that backup. This loses all data written since the backup and must be agreed before use.
  3. **Re-enter affected credentials** by their owners where the set is small and identifiable.
- Do not "downgrade" the data by re-writing envelopes as plaintext or legacy ciphertext.

### After legacy support is retired (later release)

- Rolling back to a pre-change build is **not possible** without restoring both the pre-change
  database and the matching key history. Converted plaintext no longer exists anywhere, so it
  cannot be regenerated.

### If the external key is lost

- Loss of the master key makes every envelope-protected secret **unrecoverable by design**. This is
  the documented security property, not a defect.
- Restore the key from custody first. If custody genuinely has no copy, the platform cannot decrypt
  platform-scope or tenant data keys, and the only recovery is for each tenant to re-enter its
  credentials (MCP servers/sessions, model and decision providers, identity providers, notification
  channels) and for agents to re-authorise.
- Legacy-format values are unreadable under the same loss: they were sealed with the same
  variable. Never substitute a placeholder key, attempt brute force, or disable validation to
  "get running".

### Detecting a bad rollout early

- Startup: a key validation refusal or warning is the first signal; the platform fails closed
  rather than serving unprotected secrets.
- Runtime: any sustained increase in decryption, unwrap, or binding (AAD) failures after a deploy;
  per-tenant clusters point at key scope or restore mismatch, platform-wide clusters at key
  configuration.
- Data: `python -m app.cli secrets-audit` legacy/plaintext counts not falling, or rising, during backfill.
- Functional canaries: the first MCP tool call, model call, OIDC sign-in, token refresh, or
  notification delivery after each replica restart.

---

## 6. Post-Deployment Verification

Run after the rollout completes, and again after each key rotation or restore.

| Check | Expected result |
|---|---|
| Migration revision | Alembic `current` matches the migration shipped with this change; new tables and protected columns exist. |
| Key provisioning | Exactly one active data key per tenant scope and one for the platform scope (created lazily or by the seeding helper); `secrets-rotation-status` reports no duplicate active keys. |
| Verification report | `python -m app.cli secrets-audit` classifies every registered location `protected` with zero legacy-format and zero plaintext-suspect values and exits 0. Hashed credential classes reported unchanged. |
| Startup validation | Production replicas started with the real key and correct key identifier; no placeholder warning; a deliberately unsafe configuration is refused. |
| Real MCP tool call | An existing session-backed tool call succeeds end to end without re-entering credentials; response carries no secret or ciphertext. |
| Model call | An existing model configuration completes a real invocation without re-entering the API key. |
| Decision model call (if configured) | The active decision provider completes a call; its credential is never returned by the API. |
| OIDC sign-in | A user signs in through the tenant's identity provider; the provider client secret is not exposed anywhere in the response. |
| Agent identity token refresh | A refresh succeeds and rewrites the token in place; no re-authentication flag is set spuriously. |
| Notification test | A test notification is delivered using a protected channel property; secret properties report only "configured". |
| Logs | `backend/logs/control-center.log` shows no decryption, unwrap, corruption, or binding failure events; no secret, key, or ciphertext material appears in any log or error. |
| Boundary | Agent Runtime and Communication Hub logs and configurations contain no key variable and no key material. |

Any failed check blocks declaring the rollout complete. Prefer fix-forward over rollback once the
first envelope write has occurred.

---

## 7. Master Deployment Update Instructions

All target paths below were verified to exist in `docs/master/deployment/`.

- **`environment-variables.md`** — add an "External Key & Secret Protection" subsection:
  update the `CREDENTIAL_VAULT_KEY` row (now the external master key for all tenant secrets, not
  only CA/token sealing; changing it requires rotation, not replacement), and add
  `CREDENTIAL_VAULT_KEY_ID`, `CREDENTIAL_VAULT_KEY_PREVIOUS`,
  `CREDENTIAL_VAULT_KEY_PREVIOUS_ID`, `SECRET_ROTATION_BATCH_SIZE`, and
  `SECRET_BACKFILL_BATCH_SIZE`. Add `ENVIRONMENT` with its production-refusal semantics, and state
  that all key variables are Control Center only.
- **`database-migrations.md`** — append the new Alembic revision (revision id, description
  "tenant data keys and rotation runs; protected MCP OAuth secret columns", date, additive and
  backward compatible, reversible downgrade) to the chronological migration history.
- **`services.md`** — record in the data-access boundaries section that Control Center is the sole
  holder of the external key and the only service that decrypts; Agent Runtime and Communication
  Hub carry no key variable. Note that no new container is introduced.
- **`first-time-deployment.md`** — add external-key provisioning as a mandatory step before first
  Control Center startup, with the key-strength requirement, secret-store placement, `ENVIRONMENT`
  selector, key identifier, and the note that production refuses a placeholder key.
- **`rollback.md`** — add a pointer in "Change-Specific Rollbacks" to the new secret-protection
  section and restate that key loss is unrecoverable.
- **`rollback-change-specific.md`** — add a "Tenant Secret Encryption" rollback section covering:
  additive-migration-only rollback, the envelope-write point of no return, restore-with-key-state
  procedure, legacy-retirement consequence, and key-loss handling.
- **`operational-runbooks.md`** — add a key provisioning/validation/rotation/audit runbook summary
  that references the operator commands (`secrets-audit`, `secrets-backfill`, `secrets-rotate-kek`,
  `secrets-rotate-tenant`, `secrets-rotation-status`) and state that rotation never requires a
  maintenance window.
- **`README.md`** — update the `environment-variables.md` and `rollback-change-specific.md` contents
  descriptions, and add a "Tenant Secret Encryption Rollout Order" section mirroring §4: provision
  key → additive migration → dual-read deploy → seed → dry-run → backfill → verify → strict
  startup confirmation → rotation drill → later legacy retirement.
- **`configuration-files.md`** — no change required; review only, to confirm the key is documented
  as secret-store/environment configuration and not a platform-managed configuration file.
