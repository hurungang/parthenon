# Test Plan: Encrypt Tenant Secrets

**Change**: `encrypt-tenant-secrets`
**Date**: 2026-12-07
**Status**: Implemented — see the Test Report for execution evidence (conductor runs the final acceptance audit)
**Scope**: `has_db_changes: true`, `has_architecture_changes: true`, `has_deployment_changes: true`, `has_operations_changes: true`, no UI changes
**Sources**: [`prd.md`](prd.md) · [`tech-spec.md`](tech-spec.md) · [`data-model.md`](data-model.md) · [`implementation-plan.md`](implementation-plan.md) · [`architecture.md`](architecture.md)

---

## 1. Test Strategy

This change does not add a screen or a feature surface. It changes **how every stored credential is represented** and **what every credential response may disclose**, while keeping every consumer working. The risk is therefore not "one broken page" but **residual protection gaps and asymmetric rollout**: one secret site still writes plaintext, one envelope decrypts across a boundary, one response still echoes a value, or one rotation leaves a value that belongs to no generation.

Four seams carry the test weight:

1. **Crypto seam** — envelope format, AAD binding, key generations, and legacy-format detection. Must be proven with real AES-256-GCM over real keys, never mocked.
2. **Scope seam** — tenant scope, platform scope, adoption re-protection, and cross-boundary rejection. Must be proven against real rows in real PostgreSQL.
3. **Disclosure seam** — every credential read path and every write path: indicator-only responses, omit-means-unchanged, no echo, no ciphertext, no log/telemetry leakage.
4. **Operations seam** — migration, seed, backfill, audit, master-key rotation, per-tenant rotation, and startup refusal, each interrupted and resumed.

### Test Layers

| Layer | Framework | Location | Covers | Bar |
|---|---|---|---|---|
| Backend unit — pure crypto and rules | pytest | `backend/tests/unit/`, `backend/tests/core/` | Envelope round-trip, tamper/truncation, AAD binding, key manager, key store cache/invalidation, registry completeness guard, URL sanitiser, masking helper, redaction helper, startup rule matrix | 100% pass; every typed error class has a dedicated assertion |
| Backend service behaviour — real ORM + real crypto on an isolated in-memory schema | pytest | `backend/tests/services/`, `backend/tests/core/` | Backfill (dry-run/cursor/idempotence/per-row failure), rotation (dry-run/resume/one-running-run), audit classification, adoption re-protection, MCP OAuth secret move-and-clear, per-site legacy upgrade-on-write | 100% pass; stored columns inspected, not service return values |
| Backend integration — real PostgreSQL | pytest + real Postgres | `backend/tests/db/` | Key tables, constraint negatives, migration upgrade/downgrade, every adopted secret site round-trip, direct-column plaintext assertions | 100% pass against a real database; skip is reported, never silently accepted |
| Backend contract / API | pytest + in-process app + test DB | `backend/tests/`, `backend/tests/api/` | MCP server/session, model, decision, identity-provider and notification response shapes; write-only secrets; omission semantics; 403/404 boundaries | 100% pass; every response asserted field-by-field, not "no crash" |
| Migration / schema | pytest + Alembic against real Postgres | `backend/tests/db/` | Upgrade, downgrade, `information_schema` assertions, constraint negatives, old-shape/new-shape coexistence | 100% pass; downgrade and re-upgrade both exercised |
| Operator CLI | pytest via in-process CLI on an isolated schema | `backend/tests/integration/test_secret_operator_cli.py` | Audit classification and exit code, backfill dry-run writes nothing, master-key dry-run writes nothing, rotation status read-only, all output value-free | 100% pass; every command's stdout asserted value-free |
| E2E / browser | Playwright | `e2e/tests/` | Existing configuration journeys still work with indicators; no screen or payload reveals a secret | No new UI journey is introduced by this change; browser E2E is intentionally out of scope and the real-PostgreSQL direct-column + API contract layers are the substitute. Existing E2E mocks that referenced the removed ciphertext field are updated to the indicator shape. |
| Manual security verification | Operator runbook | — | Database-copy-without-key exercise, key destruction semantics, screens review, audit evidence sign-off | Operator sign-off recorded in the test report |

### What may be mocked, and what must not be

**May be mocked (HTTP boundary only):** MCP server endpoints, MCP OAuth discovery/token endpoints, OIDC discovery and JWKS, vendor model and decision-model APIs, SMTP/Slack/Teams/webhook delivery targets. These are mocked so failures are deterministic, and mocks must never be allowed to observe a plaintext secret beyond the single outbound call under test.

**Must not be mocked:**

- AES-GCM, key derivation/padding, nonce generation, envelope parsing, or AAD construction — never a fake cipher.
- The protection key manager, tenant key store, or façade behaviour in any layer that claims binding, legacy compatibility, rotation, or backfill.
- PostgreSQL in migration, backfill, rotation, adoption, and plaintext-elimination layers. No `AsyncMock` sessions there — the change is precisely about what lands in columns.
- Health of the real columns: assertions read the actual stored column values, not the service's return values.

**Unit tests may use fixed test keys** (32-byte values distinct from the shipped placeholder). A fixed key is not a mock: the crypto still runs for real.

### How "no plaintext in the DB" is proven

Three independent, repeatable proofs — not one assertion:

1. **Sentinel round-trip.** A uniquely identifiable sentinel secret is written through each real write path (API or service entry point). The test then reads the underlying column directly and asserts three things: the stored value parses as an envelope, the sentinel substring is absent, and the value is not in the pre-change base64 blob shape. Applied to every registered location, including the MCP server OAuth blob and session OAuth metadata (where the whole blob must be sentinel-free).
2. **Value-free audit evidence.** The protection audit/verification command is run over the same database and must report every registered location as protected with zero plaintext-suspect and zero legacy values; its exit status is the machine-checkable verdict. The command's output is separately asserted to contain no sentinel and no ciphertext.
3. **DB-copy-without-key.** A dump restored into a database reachable by a Control Center process configured **without** the external key must yield no plaintext: reads fail closed with a typed protection error, and direct inspection of the dump reveals only envelopes and wrapped data keys. This is the manual layer's headline exercise and is also automated as far as the harness allows (no key configured → no successful decryption).

A hashed-credential companion assertion runs alongside: password, agent API-key, agent-client key and invitation-token columns remain hashes, contain no sentinel, and are byte-identical before and after the change.

### Isolation and data rules

- Sentinel prefixes: `e2e-secret-<timestamp>` for API-driven data, `sec-test-<timestamp>` for direct-service data. Every scenario that writes removes its rows and the cleanup is asserted.
- Tenant-boundary scenarios need two tenants (root plus a fixture-created second tenant) and, where relevant, a NULL-tenant/platform-scope row.
- No test may assert that a stored value was rewritten without also asserting the plaintext survived; backfill and rotation tests compare decrypted values **before and after** and expect equality.
- Tests never print secret values, key material, or ciphertext in failure messages.

---

## 2. Coverage Areas

| Area | Why it is critical | Test layer |
|---|---|---|
| Envelope crypto: round-trip, tamper, truncation, version/generation checks | This is the only primitive protecting every secret; a parsing leniency silently disables protection | Unit |
| AAD binding: tenant, table, column, record | A value that survives a move is a cross-tenant leak; a value that fails for its own row is an outage | Unit + integration |
| Protection key manager: load, reject malformed/absent, never persist or log | The master key is the entire security boundary; leakage or persistence destroys the model | Unit + structural |
| Tenant key store: active key per scope, unwrap, cache, invalidation, retired-key read allowance | Wrong-key selection is silent corruption; a missing invalidation hook breaks rotation | Unit + integration |
| Platform scope for NULL-tenant / tenancy-off rows | Both tenancy modes must hold; a silent fallback here would bind data to the wrong owner | Integration |
| Seed helper idempotency (platform + one key per tenant) | Rollout depends on a rerunnable step; duplicates break "one active key per scope" | Integration + migration |
| MCP session credentials | Tool calls, tool sync, OAuth refresh and connection tests all decrypt this site | Unit + integration + E2E |
| MCP server OAuth client secrets | Last plaintext OAuth gap on the server side; currently returns the whole blob | Unit + API + integration |
| MCP session OAuth client secrets | Persisted plaintext in `oauth_metadata` at callback time; must move and clear | Unit + integration |
| Model provider API keys and base addresses | Highest-volume credential; address fields can carry a duplicate secret | Unit + API |
| Decision-model provider API keys and base addresses | Same standard as model keys; decryption confined to the CC decision path | Unit + API + integration |
| Identity provider client secrets | Response currently leaks masked *and* raw ciphertext | Unit + API |
| Agent identity access/refresh/secondary refresh tokens | Refreshed continuously; rewrite-in-place must not create a plaintext copy | Unit + integration |
| Notification channel properties | Secret vs non-secret distinction must survive; delivery must still work | Unit + API + integration |
| Plaintext elimination + backfill + verification command | Business goal is zero plaintext and zero legacy values, evidenced on demand | Integration + CLI + manual |
| Tenant-boundary decryption and adoption re-protection | "Provable separation" is a business goal; adoption must not carry old bindings | Integration + security |
| API masking and omit-means-unchanged | The disclosure rule and the no-blanking rule are explicit PRD criteria | Unit + API + E2E |
| Startup validation (production refusal, non-production warning) | "Unsafe configuration cannot ship" must be enforced before traffic | Unit + CLI/process |
| Rotation: KEK re-wrap and per-tenant re-encryption, interruption/resume | Renewal without downtime and without mixed state is a business goal | Integration + CLI |
| Legacy read compatibility and upgrade-on-read | A mixed estate must be normal and non-erroring during rollout | Unit + integration |
| Logging, error and telemetry redaction | Any secret in a log or trace is a leak independent of the database | Unit + integration |
| Unchanged hashed credentials (regression) | The epic must not make passwords or API keys reversible | Integration + manual |
| Service segregation (no key or vault in AR/CH) | Top-priority rule; a key reaching AR/CH invalidates the design | Structural |

---

## 3. Critical Scenarios

All scenarios are WHEN/THEN, no implementation steps. Grouping follows the implementation plan phases.

### A. Envelope, key store and scope (Phase 1)

- **S1 — round-trip breadth.** **WHEN** a value is encrypted for a (tenant, table, column, record) tuple and decrypted for the same tuple, **THEN** the plaintext is byte-identical, including empty string, unicode, JSON credential payloads, and multi-kilobyte values.
- **S2 — non-determinism.** **WHEN** the same plaintext is encrypted twice for the same tuple, **THEN** the two stored values differ (fresh nonce) and both decrypt to the original.
- **S3 — tamper detection.** **WHEN** one byte of a stored ciphertext, tag, nonce, or header is altered, **THEN** decryption raises the typed corruption/binding failure, returns no plaintext, and does not rewrite or blank the row.
- **S4 — truncation.** **WHEN** an envelope is truncated or a plain base64 legacy blob is presented where an envelope is expected, **THEN** the format version/parse check fails closed with a typed error, and the legacy reader is not silently retried against it.
- **S5 — wrong tenant.** **WHEN** an envelope written for tenant A is decrypted with tenant B's scope, **THEN** AAD verification fails before any plaintext is produced, the error is a typed binding error, and the attempt is recorded as a security event naming no secret.
- **S6 — wrong record or column.** **WHEN** an envelope is presented for a different record identifier, a different column, or a different table within the same tenant, **THEN** decryption fails closed with a binding error and is never retried against another key.
- **S7 — wrong generation.** **WHEN** an envelope names a key generation the process cannot obtain, **THEN** decryption fails with the typed key-unavailable error; there is no fallback to the active key, to the legacy key, or to plaintext.
- **S8 — platform-scope separation.** **WHEN** a NULL-tenant row is protected under the platform scope and then read under a tenant scope (or vice versa), **THEN** the tenant read does not decrypt, and the platform read succeeds with the envelope recording platform scope.
- **S9 — key store lifecycle.** **WHEN** the active wrapped data key is read twice, **THEN** it is unwrapped once and served from cache; **WHEN** the cache is invalidated after a rotation step, **THEN** the next read unwraps the new generation without a process restart.
- **S10 — retired key.** **WHEN** a scope has `active` plus `retired` keys, **THEN** new writes use only `active`, reads still succeed for values on the retired generation, and a write attempt against a retired key is rejected.
- **S11 — no active key.** **WHEN** a scope has no active key, **THEN** encrypt/decrypt fail with a clear key-unavailable error naming the scope, and nothing is stored in an unprotected form to compensate.
- **S12 — seed idempotency.** **WHEN** the seeding helper runs twice over the same estate, **THEN** exactly one active key exists per scope, the second run reports zero created and all skipped, and no tenant gains a second active key.

### B. Schema and migration (Phase 2)

- **S13 — upgrade.** **WHEN** the additive migration is applied to a database at the pre-change head, **THEN** `information_schema` reports both new tables with the expected columns/nullability, the new protected MCP secret columns exist and are nullable, existing secret values are neither read nor rewritten, and the application serves normally before backfill runs.
- **S14 — downgrade and re-upgrade.** **WHEN** the migration is downgraded, **THEN** only the added tables/columns are removed, existing secret rows are untouched, and a re-upgrade succeeds.
- **S15 — constraint negatives.** **WHEN** a second `active` key is inserted for the same scope, or a second `running` rotation run is inserted for the same scope, **THEN** the database rejects the insert; **WHEN** a platform-scope key row with a NULL tenant is inserted, **THEN** it is accepted. This is the schema-change negative-test requirement, verified against the real database rather than service logic.

### C. Secret-site adoption (Phase 3)

- **S16 — MCP session credentials.** **WHEN** a session is created and updated with credentials, then used for a tool call, tool sync, connection test, and OAuth refresh, **THEN** every path round-trips through the scoped façade and the stored credential column is an envelope bound to that session record.
- **S17 — MCP server OAuth secret (write).** **WHEN** a server is saved with a confidential client secret, **THEN** the secret is stored only in the protected column bound to (tenant, server, field), the OAuth blob contains only non-secret discovery parameters, the authorization flow completes with a confidential client, and re-saving without a secret retains the stored one.
- **S18 — MCP session OAuth secret (callback).** **WHEN** the OAuth callback completes for a session, **THEN** the client secret is persisted only in the protected session column, `oauth_metadata` holds only non-secret parameters, refresh still succeeds, and a session that still carries a legacy plaintext secret in metadata is read and refreshed without error and without disclosure during the rollout window.
- **S19 — model and decision providers.** **WHEN** model configs and decision providers are created, updated, listed for models, bound at call time, and connection-tested, **THEN** the single existing credential column is the only home, values are tenant-bound envelopes, and no duplicate credential column is introduced.
- **S20 — identity-provider and agent-identity sites.** **WHEN** an identity provider is created/updated and the registry reloads, and **WHEN** an agent identity completes OAuth and later refreshes, **THEN** client secrets and access/refresh/secondary refresh tokens are envelopes bound to their records, refresh rewrites a fresh envelope in place, re-auth flags behave exactly as before, and no new plaintext column appears.
- **S21 — notification properties.** **WHEN** a channel is created and updated with secret and non-secret properties and a notification is delivered, **THEN** every property value is protected at rest, delivery decrypts only inside Control Center, non-secret values still render as values, and secret values never appear in a response.
- **S22 — embedded credentials in addresses.** **WHEN** an MCP server base address, model `api_base_url`, or decision provider `base_url` contains userinfo credentials, **THEN** the save is rejected with an actionable field error or stored credential-free; **WHEN** an ordinary URL is submitted, **THEN** it is stored unchanged.

### D. Legacy upgrade and backfill (Phase 4)

- **S23 — plaintext OAuth secret eliminated.** **WHEN** a pre-change server or session row carrying a plaintext client secret is processed by backfill (and separately by a read), **THEN** the secret appears in protected storage, the plaintext key is removed from the blob only after the protected copy is confirmed, the audit reports zero plaintext-suspect OAuth locations, and OAuth refresh still succeeds for that row.
- **S24 — legacy ciphertext upgrade.** **WHEN** a row holds pre-change single-key ciphertext, **THEN** it is readable through the new façade with an identical plaintext, is re-emitted as a tenant-bound envelope on read or next write, and the audit reports zero legacy-format values.
- **S25 — dry-run writes nothing.** **WHEN** the backfill command runs in dry-run mode, **THEN** its classification matches the audit exactly, every stored value is byte-identical afterwards, and only converted/skipped/failed counts are printed.
- **S26 — interruption and resume.** **WHEN** a backfill run is interrupted mid-batch and restarted, **THEN** it resumes from its persisted cursor with no duplicate work, processed plus skipped equals the eligible total, a completed batch re-run is a no-op, and per-row failures do not abort the run.
- **S27 — mixed estate reads.** **WHEN** legacy values, plaintext OAuth blobs, envelopes, and platform-scope rows coexist, **THEN** normal reads raise no error and no consumer sees a protection error for a value that is merely un-migrated.
- **S28 — verification verdict.** **WHEN** the verification report is run on a fully migrated estate, **THEN** it names every registered location as protected and exits success; **WHEN** any plaintext-suspect or legacy value is present, **THEN** it exits non-zero and its output contains no values or ciphertext.

### E. API disclosure and telemetry hygiene (Phase 5)

- **S29 — indicator instead of secret.** **WHEN** an MCP server, MCP session, identity provider, model config, decision provider, or notification channel is created or updated with a secret, **THEN** the response contains only a configured/not-configured indicator, the submitted value is absent, and the list and detail responses contain no secret and no ciphertext.
- **S30 — omit means unchanged.** **WHEN** any configuration form is saved without re-entering the credential, **THEN** the stored credential is retained (decrypts identically afterwards), the response still reports "configured", and no other field is altered.
- **S31 — masked-ciphertext removal.** **WHEN** identity providers are read through the system and platform routes, **THEN** neither masked nor raw stored payload is returned, and the detail shape matches the list shape in its indicator.
- **S32 — non-secret fields stay queryable.** **WHEN** MCP OAuth configuration is read, **THEN** authorization/token endpoints, client identifier, scopes and grant type are still returned and usable, while only the secret is replaced by the indicator.
- **S33 — sanitised addresses.** **WHEN** MCP, model or decision configuration is read, **THEN** the returned base address is the sanitised stored value, never the raw submitted address.
- **S34 — redaction.** **WHEN** a decrypt failure, an OAuth exchange failure carrying provider text, an audit event, or a telemetry attribute is emitted, **THEN** no secret, key, key fragment, or ciphertext appears in logs, error text, audit detail, traces, or exports; crafted records containing sentinels come out redacted.
- **S35 — sentinel leak sweep.** **WHEN** a request cycle produces responses, audit detail and telemetry for a known sentinel secret, **THEN** the sentinel is found nowhere outside the protected column, and the assertion covers every credential response builder through the shared masking helper.

### F. Rotation (Phase 6)

- **S36 — master-key rotation.** **WHEN** the external master key is rotated while traffic reads secrets, **THEN** every data key is re-wrapped under the new generation, no secret row is rewritten, reads succeed throughout, and the previous key generation is no longer required after completion.
- **S37 — tenant rotation with live traffic.** **WHEN** one tenant's data key is rotated, **THEN** every one of that tenant's values lands on the new generation with fresh binding, all of that tenant's integrations keep working throughout, and no configuration is lost or blanked.
- **S38 — other tenants untouched.** **WHEN** a single tenant is rotated, **THEN** every other tenant's stored values and key generations are byte-identical and remain readable.
- **S39 — mid-rotation failure and resume.** **WHEN** a rotation is interrupted or fails mid-batch, **THEN** it resumes from its persisted cursor, reads continue to succeed against whichever generation each envelope names, no value is left without a valid generation, the failure names the tenant and scope with no secret material, and only one running run exists per scope.
- **S40 — no silent fallback on rotation.** **WHEN** an envelope references a generation whose key is unavailable, **THEN** the read fails with the typed protection error rather than falling back to the active key, the previous key, or plaintext.

### G. Startup validation (Phase 7)

- **S41 — production refusal.** **WHEN** Control Center starts in production with the key absent, set to the shipped placeholder, or below required strength, **THEN** startup aborts before serving traffic with a distinct actionable message naming the configuration variable and printing no key material.
- **S42 — non-production warning.** **WHEN** the same unsafe configurations occur outside production, **THEN** startup proceeds with an explicit warning identifying the variable, and the warning is not logged as a silent default.
- **S43 — key load failure is fatal.** **WHEN** the key is present but structurally unloadable, **THEN** the service does not become ready and no request is served, rather than degrading to an unprotected mode.

### H. Segregation and DB-only proof (Phase 8)

- **S44 — DB copy alone reveals nothing.** **WHEN** only the database is available, without the external key, **THEN** every registered secret location yields an envelope or a wrapped data key, no plaintext can be produced by direct query, and copying any stored value elsewhere does not decrypt.
- **S45 — adoption re-protects.** **WHEN** a tenant is created and existing configuration is adopted, **THEN** adopted secrets decrypt under the adopting tenant's key and binding, no longer decrypt under the platform scope, and the adopted integrations keep working.
- **S46 — tenancy modes.** **WHEN** multi-tenancy is disabled (root-only) or enabled, **THEN** the same protection guarantees hold for all rows, including those with no tenant assignment.
- **S47 — hashed credentials unchanged.** **WHEN** the estate is inspected after rollout, **THEN** password credentials, agent API-key hashes, agent-client key hashes and invitation-token hashes remain one-way hashes with unchanged verification behaviour, and none is decryptable.
- **S48 — structural segregation.** **WHEN** Agent Runtime and Communication Hub are inspected statically and at runtime, **THEN** they import no vault, key manager, key store or envelope module, receive no key, key fragment, data key or stored envelope, and internal responses carry only resolved per-call material.

---

## 4. Edge Cases & Risks

| # | Edge case / risk | Expected behaviour | Why it matters |
|---|---|---|---|
| 1 | Empty-string secret | Round-trips as an envelope; the indicator reports "not configured" only when no value is stored | "Empty" and "unset" must not be conflated into an ambiguous response |
| 2 | NULL vs placeholder value | NULL stays NULL and reports not-configured; a placeholder string is a real value and is protected | Blanking a credential on save is an explicit "must never happen" |
| 3 | Very long values (large JSON credential blobs) | Envelope and column size hold; round-trip exact | Session credentials can be multi-kilobyte JSON |
| 4 | Unicode and emoji in secrets | Byte-identical round-trip; no truncation or encoding drift | Existing vault tests already cover unicode; must not regress |
| 5 | Corrupted base64 or malformed envelope header | Typed corruption error; audit reports the row unreadable; never blanked or rewritten | Silent repair would destroy the only copy |
| 6 | Concurrent update during rotation | Last-write-wins on the row; the write goes to the active generation; no read fails | Rotation must not require a write freeze |
| 7 | Crash mid-backfill / mid-rotation | Resume from cursor; completed batches are no-ops; counts reconcile | Progressive conversion is a PRD requirement |
| 8 | Partially migrated estate: old code + new rows | Old code cannot read new envelopes; consequence of the point of no return, documented and agreed before enabling strict startup | Rolling back past this point requires restoring DB + key state |
| 9 | Partially migrated estate: new code + old rows | Dual-read keeps serving; upgrade-on-read and backfill converge; no consumer-visible error | The stated normal state during rollout |
| 10 | Legacy row with a plaintext OAuth secret read before backfill | Value is moved and cleared on the safe-write path; the read still succeeds and no response discloses it | "Convert automatically and progressively" is a PRD criterion |
| 11 | Missing external key at runtime (not startup) | Typed key-unavailable error, tenant named in operational logs, no fallback | Distinguishes key custody incidents from credential failures |
| 12 | Platform-scope legacy rows adopted later | Re-protected under the adopting tenant; stop decrypting under platform scope | Pre-tenancy configuration is explicitly in scope |
| 13 | Non-secret OAuth fields (endpoints, client id, scopes) | Stay queryable and unchanged in shape | Over-masking would break OAuth discovery and refresh |
| 14 | Notification secret vs non-secret property | Secret returns indicator forever; non-secret returns value | Current `null` is ambiguous between unset and configured |
| 15 | Address with embedded credentials | Rejected or stripped; never persisted as a second plaintext copy | A duplicate secret defeats the whole change |
| 16 | Rotation run stuck in `running` after a crash | Operator can see and resume/cancel; only one running run per scope | Otherwise the next rotation is permanently blocked |
| 17 | Audit performance on a large estate | Batched, read-only, value-free output; runnable during normal operation | Evidence must be repeatable on demand |
| 18 | Error message from a third-party provider containing credentials | Redacted before logging; genuine credential failures still surface today's re-auth guidance | Provider responses are an uncontrolled leak channel |
| 19 | Agent identity refresh racing a rotation | Refresh writes a fresh envelope on the current active generation; no mixed-generation failure | Token refresh runs continuously and unattended |
| 20 | Certificate-authority key on disk | Explicitly classified as operational, not envelope-protected; not counted as a plaintext-suspect failure | Scope boundary must be explicit or the audit can never pass |
| 21 | Registry drift (a new credential column added later) | Completeness guard fails the build; hashed columns cannot be classified as envelope-protected | The registry is the single source of truth for audit and rotation |
| 22 | Frontend rendering of a removed ciphertext field | Forms save without a credential and show "configured"; no blanking; no secret in props or network payload | The UI is the most likely place an old field silently reappears |

---

## 5. Pre-Test / Environment Checklist

- [ ] `easyspec-config.yaml` `top_priority_rules` re-read; no test step requires AR/CH to hold or decrypt a secret.
- [ ] `.change.yaml` confirms `has_db_changes: true`; the Phase 2 additive migration file exists and is reviewed.
- [ ] **Migration state verified:** `alembic current` in `backend/` matches the newest revision file in `backend/alembic/versions/` (the one containing the key tables and protected MCP secret columns). If not, apply `alembic upgrade head` and restart Control Center before running anything.
- [ ] Test database is a real PostgreSQL instance matching the configured test URL, and `information_schema` confirms `tenant_data_keys`, `key_rotation_runs`, and the new protected MCP secret columns exist with expected nullability.
- [ ] Schema-change negative-test rule honoured: the migration suite includes at least one constraint-violation attempt that must be rejected by the database, and at least one previously-legal state that must now succeed (NULL-tenant platform key).
- [ ] Test key configuration: a dedicated 32-byte test master key and key identifier, distinct from the shipped placeholder, supplied to the test process only; a second key available for rotation scenarios; no key material committed.
- [ ] Production-refusal tests run with the production environment selector set for the child process only, so the developer's own environment is unaffected.
- [ ] Seeding helper has been run once so every scope the fixtures use has an active data key (or the fixture seeds it and asserts the count).
- [ ] Two tenants plus one NULL-tenant row available for boundary and platform-scope scenarios.
- [ ] Real-backend E2E variant has its stack and token available; if not, the skip is recorded in the test report and the run is not marked green.
- [ ] Frontend suites run with the JSON reporter per project convention; results read from the report file, not stdout.
- [ ] Baseline migration head is recorded before the change so the point of no return and rollback cost can be stated in the final report.
- [ ] No test writes a real vendor credential; all outbound calls use mocked HTTP endpoints or explicitly marked local stubs.

---

## 6. Acceptance Criteria Checklist

Status legend: `[ ]` planned; tick when the referenced scenario passes in the named layer.

### Every tenant secret is unreadable at rest

- [ ] MCP server and session credentials/API keys, OAuth client secrets for MCP servers and sessions, model-provider API keys, decision-model provider API keys, identity-provider client secrets, agent identity access/refresh tokens, and notification channel credentials cannot be read without the external key — S16–S21, S44
- [ ] A content audit of every secret-bearing location reports no plaintext value and no value in the pre-change format — S23, S24, S28
- [ ] The audit is repeatable on demand and names each secret-bearing location as protected — S28, S33
- [ ] No unprotected duplicate secret exists: an address or free-text setting carrying embedded credentials is rejected or stripped — S22, S33

### Passwords stay one-way — never reversible

- [ ] User passwords remain one-way hashed, never encrypted, never recoverable by the platform or key holders — S47
- [ ] Agent/service API keys, invitation tokens and other one-time credentials remain one-way hashed — S47
- [ ] Password hashing, policy, sign-in and reset behaviour are untouched — S47

### Tenant separation is real and testable

- [ ] A secret can only be read in its owning tenant's context; a cross-tenant read fails and is surfaced as a security event, not a transient error — S5, S8
- [ ] With only a database copy and no external key, no secret is readable by direct query or by copying a value into another record, field or tenant — S44, S5, S6
- [ ] A protected value moved to a different tenant, record or field does not decrypt — S5, S6
- [ ] Configuration predating tenancy, or belonging to the platform scope, remains readable only in its original scope — S8, S46
- [ ] Creating a tenant and adopting existing configuration re-protects those values for the new owner and keeps integrations working — S45, S8

### Key custody, rotation, and recovery

- [ ] The key is held outside the database; destroying it makes secrets permanently unrecoverable and the platform states this plainly — S44, S10, S11
- [ ] Operators can renew platform protection with zero downtime and no configuration loss; integrations keep working and an interrupted renewal resumes safely — S36, S39
- [ ] A single tenant's protection can be renewed without touching or interrupting other tenants — S37, S38
- [ ] Production startup is refused with an actionable message for a missing, placeholder or weak key; non-production warns explicitly — S41, S42, S43
- [ ] No secret, key, or key fragment appears in logs, error messages, audit records, exports or telemetry — S34, S35

### Secrets are never disclosed to clients

- [ ] No API response, screen, export, notification or agent-facing interface contains a secret value or a stored secret payload — S29, S31, S32, S35
- [ ] Where a secret field exists the client sees only a configured / not-configured indicator — S29, S31
- [ ] A newly supplied or rotated secret is never echoed back in the accepting response — S29, S30
- [ ] Saving a form without re-entering a credential retains the stored credential, reported only as "configured" — S30, S32
- [ ] An authorised operator can confirm fields are protected and protection health through existing System Config surfaces, with no new screens — S28, S32

### Compatibility and continuity

- [ ] Every existing integration keeps working after rollout without re-entering credentials: MCP tool calls and OAuth refresh, model calls, decision-model calls, identity-provider sign-in, agent identity token refresh, notification delivery — S16–S21
- [ ] Existing stored secrets convert automatically and progressively, with no manual data entry and no downtime window — S23–S27
- [ ] Genuine credential failures still surface today's actionable re-authentication guidance; protection is never reported as the cause — S18, S34
- [ ] The configured / not-configured indicator pattern becomes the pattern on every credential surface — S29, S31

### Trust boundary is unchanged and enforced

- [ ] Only the Control Center can read tenant secrets; Agent Runtime and Communication Hub receive no decrypted tenant secrets, and no secret reaches a browser, agent prompt or execution log — S48, S34, S35

---

## 7. Test File References

Paths follow `easyspec-config.yaml` → `source.tests`. Status reflects the implemented suite: **New** = created by this change; **Extended** = existing file gained cases. Files under `backend/tests/services/` and `backend/tests/core/` run the real ORM and real AES-GCM against an isolated in-memory schema; files under `backend/tests/db/` run against real PostgreSQL.

### Backend — crypto, registry and rules (unit)

| Concern | Test file/dir | Status |
|---|---|---|
| Envelope round-trip breadth (empty/unicode/emoji/JSON/multi-KB), non-determinism, tamper, truncation, format-version, wrong tenant/table/column/record/generation, legacy-format detection (S1–S7) | `backend/tests/core/test_secret_envelope.py` | New |
| Protection key manager load/reject/no-persist, wrap/unwrap, generations, previous-key read (S7, S11, S41–S43) | `backend/tests/core/test_secret_envelope.py`, `backend/tests/unit/test_startup_key_validation.py` | New |
| Tenant key store active/retired, cache + invalidation, unknown generation, platform vs tenant scope (S8–S10) | `backend/tests/core/test_secret_envelope.py` | New |
| Seed helper idempotency — platform + one key per tenant, second run a no-op (S12) | `backend/tests/core/test_tenant_data_key_seeding.py` | New |
| Registry completeness, hashed-class guard, AAD location key, synthetic-unregistered-column guard (risk 21, S47) | `backend/tests/core/test_secret_registry.py` | New |
| Masking helper reduces payloads to indicators and strips ciphertext (S29, S31) | `backend/tests/core/test_api_masking.py` | New |
| Redaction of secrets/keys/ciphertext in logs and audit detail, decrypt-failure leak path (S34) | `backend/tests/core/test_log_redaction.py` | New |
| Address credential rejection/stripping, schema adoption on MCP/model/decision writes (S22, S33) | `backend/tests/core/test_url_sanitizer.py` | New |
| Startup rule matrix: production refusal (missing/placeholder/weak/unloadable) vs non-production warning, app-factory wiring (S41–S43) | `backend/tests/unit/test_startup_key_validation.py` | New |
| Model config / model binding credential paths (S19) | `backend/tests/unit/test_model_config_service.py` | Extended |
| Agent identity token write/refresh (S20) | `backend/tests/unit/test_agent_identity_service.py` | Extended |
| Notification property encryption and delivery (S21) | `backend/tests/unit/test_notification_service.py` | Extended |
| MCP proxy/session credential use (S16) | `backend/tests/unit/test_mcp_proxy.py`, `backend/tests/unit/test_mcp_session.py`, `backend/tests/unit/test_mcp_hub.py` | Extended |
| MCP session credential-requirement guard (no credentialless per-identity binding) | `backend/tests/unit/test_mcp_session_credential_requirement.py` | New |

### Backend — secret-site adoption, backfill, audit, rotation (service behaviour)

| Concern | Test file/dir | Status |
|---|---|---|
| Legacy single-key ciphertext readable, re-emitted as a tenant/platform-bound envelope on write, each adopted site (S19, S20, S24, S27) | `backend/tests/core/test_secret_site_adoption.py` | New |
| MCP session + server OAuth client secret move-and-clear, protected-column precedence, legacy blob read/refresh tolerance, platform-scope server (S17, S18, S23) | `backend/tests/services/test_mcp_oauth_secret.py` | New |
| Audit classification (envelope/legacy/plaintext-suspect/unreadable/hashed), OAuth-blob plaintext flag, credential-bearing address finding, value-free report, pass verdict on a protected estate (S28, S33) | `backend/tests/services/test_secret_audit.py` | New |
| Backfill dry-run (classification matches audit, writes nothing), idempotent rerun, cursor resume, per-tenant derivation, per-row failure isolation, plaintext OAuth move and clear (S23–S27) | `backend/tests/services/test_secret_backfill.py` | New |
| Master-key re-wrap (previous key unusable after, audit record, idempotent rerun, dry-run, missing previous key refused, one running run per scope), tenant rotation (reads during rotation, resume to completion, second start rejected, failure attribution, dry-run, platform scope) (S36–S40) | `backend/tests/services/test_secret_rotation.py` | New |
| Adoption re-protection: platform scope becomes tenant-bound, already tenant-bound skipped, adoption integration idempotent (S45) | `backend/tests/services/test_tenant_secret_reprotection.py` | New |
| Credential response indicators for identity provider, MCP server, model config, decision provider, notification property (S29, S31, S32) | `backend/tests/services/test_credential_response_indicators.py` | New |
| Credential-requirement guard (provider-backed vs builtin identity, per-identity server) | `backend/tests/services/test_credential_requirement_guard.py` | New |
| MCP OAuth refresh classification and re-auth flag under protected secrets (S18, S20) | `backend/tests/services/test_mcp_oauth_service.py`, `backend/tests/services/test_oauth_refresh_classification.py`, `backend/tests/services/test_mcp_oauth_reauth_tenant.py` | Extended |

### Backend — API / contract

| Concern | Test file/dir | Status |
|---|---|---|
| MCP server/session response masking, write-only secret, omission-means-unchanged, legacy blob strip, callback keeps secret out of metadata (S17, S29, S30, S32) | `backend/tests/api/v1/test_mcp_hub_api.py` | Extended |
| Model config indicator-only and sanitised address (S19, S29, S33) | `backend/tests/api/test_model_configs_api.py` | Extended |
| Decision provider key-free responses, omission, sanitised address (S19, S29, S30, S33) | `backend/tests/integration/test_decision_providers_crud.py`, `backend/tests/integration/test_system_one_provider_config.py` | Extended |
| Identity provider indicator on system route; neither masked nor raw ciphertext (S31) | `backend/tests/test_system_config_api.py`, `backend/tests/test_oidc_config_crud_slots.py`, `backend/tests/test_oidc_config_service.py` | Extended |
| Agent identity guard surfaces (create/update/read) | `backend/tests/api/test_agent_type_bindings_api.py`, `backend/tests/api/v1/test_agent_identities_api.py` | Extended / New |
| Cross-surface indicator sweep across the shared masking helper (S29, S35) | `backend/tests/core/test_api_masking.py`, `backend/tests/services/test_credential_response_indicators.py` | New (covered in-process rather than through a dedicated endpoint sweep) |

### Backend — real PostgreSQL, security, CLI, structural

| Concern | Test file/dir | Status |
|---|---|---|
| Migration upgrade/downgrade, `information_schema`, nullable protected columns, partial-unique + FK constraint negatives, representative inserts (S13–S15) | `backend/tests/db/test_tenant_secret_encryption_schema.py` | New |
| Direct-column sentinel proof for every adopted site (model, decision, identity provider, agent identity tokens, MCP session credentials, MCP server/session OAuth secrets, notification property), envelope-not-plaintext, rolled-back transaction (S44, S47) | `backend/tests/db/test_secret_no_plaintext_db.py` | New |
| Cross-tenant, cross-record, cross-column/table reuse fails closed; platform value does not decrypt in tenant scope; adoption re-protection (S5–S8, S44, S45) | `backend/tests/security/test_tenant_secret_boundary.py` | New |
| Operator CLI: audit exit code is the verdict and output is value-free; backfill dry-run writes nothing; master-key dry-run mutates no data key; rotation status read-only (S25, S28, S36) | `backend/tests/integration/test_secret_operator_cli.py` | New |
| Tenancy-off and tenancy-on guarantees (S46) | `backend/tests/integration/test_multitenant_auth_chain.py`, `backend/tests/security/test_cross_tenant_isolation.py`, `backend/tests/integration/test_database_isolation.py` | Extended |
| Token refresh under protection (S20) | `backend/tests/integration/test_token_refresh_security.py` | Extended |
| MCP OAuth bearer flow with protected secrets (S17, S18) | `backend/tests/integration/test_mcp_oauth_bearer_auth.py` | Existing (regression) |
| Structural segregation: AR/CH import no vault/key/envelope module and read no key variable (S48) | `backend/tests/test_service_segregation_structure.py` | Extended |

### Frontend (no new screens; indicator and omission behaviour only)

| Concern | Test file/dir | Status |
|---|---|---|
| Identity provider form/page consume `has_client_secret`, never ciphertext; configured placeholder and omission (S30, S31) | `frontend/src/__tests__/IdentityProviderConfigForm.test.tsx`, `frontend/src/__tests__/IdentityProvidersConfigPage.test.tsx`, `frontend/src/__tests__/LoginPage.refined.test.tsx` | Extended |
| MCP, model, decision and notification credential surfaces | unchanged — no frontend field changed; their existing suites run as regression | Unchanged |

### E2E

| Concern | Test file/dir | Status |
|---|---|---|
| Existing mocked identity-provider API fixtures still match the response contract | `e2e/tests/oidc-login-flows.spec.ts` | Updated fixture (`has_client_secret` replaces the removed `encrypted_client_secret`) |

**E2E scope decision:** this change adds no screen, route, or user journey. Browser E2E is intentionally out of scope; the no-secret-in-any-payload guarantee is proven by the real-PostgreSQL direct-column suite (`backend/tests/db/test_secret_no_plaintext_db.py`) plus the API contract layer, which assert the stored columns and response bodies directly. No page-render-only E2E was added.

**Not in scope:** `sdk/parthenon-python/test/` and `mcp-demo-app/tests/` — no credential surface of theirs changes. Agent Runtime and Communication Hub suites are unchanged except the structural segregation extension above.
