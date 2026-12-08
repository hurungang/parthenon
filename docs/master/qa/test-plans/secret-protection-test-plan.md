# Secret Protection Test Plan (Tenant Secrets at Rest)

> Owning plan for the `encrypt-tenant-secrets` change (2026-12) and the platform-wide guarantee it establishes:
> every stored tenant credential is unreadable without a protection key held outside the database, bound to the
> tenant and record that own it, rotatable, and never disclosed to a client.
> Module deltas remain in [`mcp-hub-test-plan.md`](mcp-hub-test-plan.md),
> [`control-center-test-plan.md`](control-center-test-plan.md),
> [`refine-oidc-integration-test-plan.md`](refine-oidc-integration-test-plan.md),
> [`operations-test-plan.md`](operations-test-plan.md) and [`multi-tenancy-test-plan.md`](multi-tenancy-test-plan.md).
> Full change record: `docs/changes/encrypt-tenant-secrets/test-plan.md`.

## 1. Test Strategy

The change adds no screen or feature surface. It changes **how every stored credential is represented** and
**what every credential response may disclose**, while every consumer keeps working. The risk is therefore
residual protection gaps and asymmetric rollout: one site still writing plaintext, one envelope decrypting
across a boundary, one response echoing a value, or one rotation leaving a value owned by no generation.

Four seams carry the weight:

1. **Crypto** — envelope format, AAD binding, key generations, legacy-format detection; proven with real
   AES-256-GCM over real keys, never mocked.
2. **Scope** — tenant scope, platform scope, adoption re-protection, cross-boundary rejection; proven against
   real rows in real PostgreSQL.
3. **Disclosure** — every credential read and write path: indicator-only responses, omit-means-unchanged, no
   echo, no ciphertext, no log/telemetry leakage.
4. **Operations** — migration, seed, backfill, audit, master-key rotation, per-tenant rotation, startup refusal;
   each assertable on interruption and resume.

**What may be mocked:** HTTP boundaries only (MCP endpoints, MCP OAuth discovery/token, OIDC discovery/JWKS,
vendor model and decision-model APIs, SMTP/Slack/Teams/webhook targets). A mock must never observe a plaintext
secret beyond the single outbound call under test.

**What must not be mocked:** AES-GCM, key derivation, nonce generation, envelope parsing, AAD construction; the
key manager, tenant key store and façade in any layer claiming binding, legacy compatibility, rotation or
backfill; PostgreSQL in migration, backfill, rotation, adoption and plaintext-elimination layers. Assertions read
the stored column, not the service's return value. Fixed 32-byte test keys are acceptable — the crypto still runs.

### Layer map

| Layer | Location | Covers | Bar |
|---|---|---|---|
| Backend unit (crypto, rules) | `backend/tests/core/`, `backend/tests/unit/` | Envelope round-trip/tamper/truncation, AAD binding, key manager, key store cache/invalidation, registry completeness guard, URL sanitiser, masking/redaction helpers, startup rule matrix | 100% pass; every typed error class has an assertion |
| Backend service behaviour (real ORM + real crypto, isolated schema) | `backend/tests/services/`, `backend/tests/core/` | Backfill (dry-run/cursor/idempotence/per-row failure), rotation (dry-run/resume/one-running-run), audit classification, adoption re-protection, MCP OAuth move-and-clear, per-site legacy upgrade-on-write | 100% pass; stored columns inspected |
| Backend integration — real PostgreSQL | `backend/tests/db/`, `backend/tests/security/` | Key tables, constraint negatives, migration up/down, every adopted site round-trip, **direct-column plaintext assertions**, tenant boundary | 100% pass against a real database; skip reported, never silent |
| Backend contract / API | `backend/tests/`, `backend/tests/api/` | Response shapes for MCP, model, decision, identity-provider and notification surfaces; write-only secrets; omission semantics; 403/404 boundaries | 100% pass; field-by-field assertions |
| Operator CLI | `backend/tests/integration/` | Audit classification + exit code, backfill/master-key dry-run writes nothing, rotation status read-only, value-free stdout | 100% pass |
| Browser E2E | — | **Intentionally out of scope** (see §2) | N/A |
| Manual security verification | Operator runbook | DB-copy-without-key exercise, key-destruction semantics, screens review, audit sign-off | Operator sign-off recorded |

## 2. Backend-Only Security Changes — Browser E2E Substitution

This change has no new route or user journey, so a page-render E2E would prove nothing. The
`encrypt-tenant-secrets` role is played by two layers that assert the same outcome directly:

1. **Real-PostgreSQL direct-column "no plaintext" layer** — a uniquely identifiable sentinel secret is written
   through each real write path (API or service entry point); the underlying column is then read by SQL and
   asserted to parse as an envelope, contain no sentinel substring, and not match the pre-change base64 blob
   shape. Applied to every registered location, including the MCP server OAuth blob and session OAuth metadata
   (where the whole blob must be sentinel-free). Reference: `backend/tests/db/test_secret_no_plaintext_db.py`.
2. **API contract layer** — credential responses are asserted field-by-field for indicators, omission and
   absence of payloads. Reference: `backend/tests/api/v1/test_mcp_hub_api.py`,
   `backend/tests/services/test_credential_response_indicators.py`, `backend/tests/test_system_config_api.py`.

Two further proofs complement them: a **value-free audit run** whose exit status is the machine-checkable
verdict, and the **DB-copy-without-key** exercise (reads fail closed with a typed protection error; the dump holds
only envelopes and wrapped data keys). Because there is no UI delta, no `Real Backend Integration - ...` Playwright
block is required; the direct-column suite catches unapplied-migration failures the same way.

Existing mocked E2E fixtures that referenced the removed ciphertext field were updated to the indicator shape.

## 3. Schema-Change Expectations

`has_db_changes: true`. Beyond applying migrations, the suite asserts invariants at the database level:

- `information_schema` confirms both key tables (`tenant_data_keys`, `key_rotation_runs`) and the protected MCP
  secret columns with the expected type and nullability, against real PostgreSQL.
- **Negative constraints** are exercised, not just described: a second `active` key for one scope is rejected, a
  second `running` rotation run for one scope is rejected, and a NULL-tenant platform key row is accepted.
- **Positive legacy states** stay legal: existing secret rows are neither read nor rewritten by the migration and
  the application serves normally before backfill.
- Downgrade removes only what was added and leaves secret rows untouched; re-upgrade succeeds.
- A registry-completeness guard fails the build when a new credential column is added without classification, or
  when a hashed column is classified as envelope-protected.

## 4. Coverage Areas

| Area | Why critical | Layer |
|---|---|---|
| Envelope round-trip (empty, unicode, emoji, JSON, multi-KB), non-determinism, tamper, truncation, version/generation | The only primitive protecting every secret; parsing leniency silently disables protection | Unit |
| AAD binding to tenant, table, column, record | A value that survives a move is a cross-tenant leak; a value that fails for its own row is an outage | Unit + integration |
| Protection key manager (load/reject/no-persist/log) | The master key is the whole boundary | Unit + structural |
| Tenant key store (active/retired, cache, invalidation) | Wrong-key selection is silent corruption; a missing invalidation hook breaks rotation | Unit + integration |
| Platform scope for NULL-tenant / tenancy-off rows | Both tenancy modes must hold | Integration |
| Seed idempotency (platform + one key per tenant) | Rollout depends on a rerunnable step | Integration + migration |
| Adoption re-protection | Pre-tenancy configuration must not keep decrypting under the platform scope | Service + security |
| MCP session credentials; MCP server/session OAuth client secrets | Every tool call, sync, connection test and refresh decrypts these | Unit + API + integration |
| Model and decision provider API keys and base addresses | Highest-volume credential; address fields can hide a duplicate | Unit + API |
| Identity-provider client secrets; agent identity tokens | Continuous refresh must not create a plaintext copy | Unit + API + integration |
| Notification channel properties | Secret vs non-secret distinction must survive; delivery must still work | Unit + API + integration |
| Plaintext elimination, backfill, verification command | The business goal is zero plaintext and zero legacy values, evidenced on demand | Integration + CLI |
| API masking and omit-means-unchanged | Explicit product criteria; blanking a credential is a "must never happen" | Unit + API |
| Startup validation (production refusal, elsewhere warning) | Unsafe configuration cannot ship | Unit + process |
| Rotation: master-key re-wrap, per-tenant re-encryption, resume | Renewal without downtime and without mixed state | Integration + CLI |
| Legacy read compatibility and upgrade-on-read | A mixed estate must be a normal, non-erroring state during rollout | Unit + integration |
| Logging/error/telemetry redaction | A secret in a log is a leak independent of the database | Unit + integration |
| Hashed credentials unchanged | Passwords and API keys must not become reversible | Integration |
| Service segregation (no key or vault in Agent Runtime / Communication Hub) | Top-priority rule; a key reaching AR/CH invalidates the design | Structural |

## 5. Critical Scenarios

### Crypto and scope

- **WHEN** a value is encrypted and decrypted for the same (tenant, table, column, record) tuple **THEN** the
  plaintext is byte-identical, and encrypting twice yields different stored values that both decrypt.
- **WHEN** one byte of ciphertext, tag, nonce or header is altered, or an envelope is truncated, or a legacy
  base64 blob is presented where an envelope is expected **THEN** decryption fails closed with a typed error and
  the row is neither rewritten nor blanked.
- **WHEN** an envelope written for tenant A is decrypted under tenant B (or a different record, column, table or
  key generation) **THEN** AAD/generation verification fails before any plaintext is produced, with no fallback to
  another key or to plaintext, and the attempt is recorded as a secret-free security event.
- **WHEN** a NULL-tenant/platform-scope value is read under a tenant scope **THEN** it does not decrypt; the
  platform read succeeds and the envelope records platform scope.
- **WHEN** a scope has no active key, or only retired keys **THEN** encrypt/decrypt fail with a clear key-unavailable
  error, reads on the retired generation still succeed, and nothing is stored unprotected to compensate.

### Adoption and backfill

- **WHEN** each adopted site is written through its real entry point **THEN** the stored column is an envelope
  bound to that record, the sentinel is absent, and tool calls / model calls / sign-in / token refresh /
  notification delivery still succeed.
- **WHEN** a pre-change server or session row carries a plaintext OAuth client secret **THEN** backfill and the
  safe-write read path move it into protected storage and only then remove it from the blob; refresh still
  succeeds and the audit reports zero plaintext-suspect OAuth locations.
- **WHEN** a row holds pre-change single-key ciphertext **THEN** it is readable through the façade with identical
  plaintext, re-emitted as a tenant-bound envelope on read or next write, and the audit reports zero legacy values.
- **WHEN** backfill runs dry **THEN** its classification matches the audit, every stored value is byte-identical
  afterwards, and only counts are printed. **WHEN** a run is interrupted and restarted **THEN** it resumes from its
  cursor with no duplicate work and per-row failures do not abort the run.
- **WHEN** a tenant is created and existing configuration is adopted **THEN** adopted secrets decrypt under the
  adopting tenant's key and no longer under the platform scope, and the integrations keep working.

### Disclosure

- **WHEN** any credential surface is created, updated, read or listed **THEN** it returns only a configured /
  not-configured indicator — no submitted value, no secret and no stored payload, in list or detail, masked or raw.
- **WHEN** a form is saved without re-entering the credential **THEN** the stored value is retained (decrypts
  identically afterwards), the response still reports configured, and no other field changes.
- **WHEN** MCP OAuth configuration is read **THEN** non-secret fields (endpoints, client id, scopes, grant type)
  are still returned and usable; only the secret is an indicator.
- **WHEN** a decrypt failure, provider error carrying provider text, audit event or telemetry attribute is emitted
  **THEN** no secret, key, key fragment or ciphertext appears in logs, error text, audit detail, traces or exports
  — sentinel-bearing records come out redacted.
- **WHEN** an address or free-text setting carries embedded userinfo credentials **THEN** the save is rejected
  with an actionable field error or stored credential-free; an ordinary URL is stored unchanged.

### Rotation and startup

- **WHEN** the master key is rotated under live traffic **THEN** every data key is re-wrapped, no secret row is
  rewritten, reads succeed throughout, and the previous generation is no longer needed.
- **WHEN** one tenant's key is rotated **THEN** all of that tenant's values land on the new generation, other
  tenants are byte-identical and readable, and an interrupted run resumes from its cursor with only one running
  run per scope.
- **WHEN** Control Center starts in production with the key missing, the shipped placeholder, or too weak **THEN**
  it aborts before serving traffic with a distinct message naming the variable and printing no key material; the
  same configuration outside production warns explicitly, and a present-but-unloadable key is fatal.

### Segregation and invariants

- **WHEN** only the database is available **THEN** every registered location yields an envelope or wrapped data
  key, no plaintext can be produced by direct query, and a copied value does not decrypt elsewhere.
- **WHEN** Agent Runtime and Communication Hub are inspected statically and at runtime **THEN** they import no
  vault/key/envelope module, receive no key or stored envelope, and internal responses carry only per-call
  resolved material.
- **WHEN** the estate is inspected after rollout **THEN** passwords, agent API keys, agent-client keys and
  invitation tokens remain one-way hashes, contain no sentinel, and are byte-identical before and after.

## 6. Edge Cases & Risks

| Edge case / risk | Expected behaviour | Why it matters |
|---|---|---|
| Empty-string secret | Round-trips as an envelope; "not configured" only when nothing is stored | "Empty" and "unset" must not be conflated |
| NULL vs placeholder value | NULL stays NULL → not configured; a placeholder is a real value and is protected | Blanking a credential on save must never happen |
| Very long / unicode / emoji values | Envelope and column size hold; exact round-trip | Credential payloads can be multi-KB JSON |
| Corrupted base64 or malformed header | Typed corruption error; audit reports unreadable; never blanked | Silent repair destroys the only copy |
| Concurrent update during rotation | Last-write-wins on the row; write targets the active generation; no read fails | Rotation must not need a write freeze |
| Crash mid-backfill / mid-rotation | Resume from cursor; completed batches are no-ops; counts reconcile | Progressive conversion is a requirement |
| Old code + new rows | Cannot read new envelopes — documented point of no return | Rollback past this point needs DB + key restore |
| New code + old rows | Dual-read keeps serving; upgrade-on-read and backfill converge | The normal rollout state |
| Missing key at runtime (not startup) | Typed key-unavailable error naming the tenant; no fallback | Distinguishes key-custody incidents from credential failures |
| Non-secret OAuth fields | Stay queryable and unchanged | Over-masking breaks discovery and refresh |
| Notification secret vs non-secret property | Secret returns an indicator forever; non-secret returns its value | Current `null` is ambiguous between unset and configured |
| Rotation run stuck `running` after a crash | Operator can see and resume/cancel; only one running run per scope | Otherwise the next rotation is permanently blocked |
| Certificate-authority key on disk | Explicitly operational, not envelope-protected, not a plaintext-suspect failure | Scope boundary must be explicit or the audit can never pass |
| Registry drift (new credential column) | Completeness guard fails the build | The registry is the source of truth for audit and rotation |
| Frontend re-introduces a ciphertext field | Forms save without a credential and show "configured" | The UI is the likeliest place an old field reappears |

## 7. Acceptance Criteria

- Every listed tenant credential is unreadable without the external key; a full audit reports no plaintext and no
  legacy-format value; no unprotected duplicate exists in an address or free text.
- Passwords, agent/service API keys, invitation tokens and agent-client keys remain one-way hashes and are
  unchanged.
- Secrets are readable only in their owning tenant's context; a database copy alone reveals nothing; a moved value
  does not decrypt; adoption re-protects pre-tenancy configuration.
- Operators can renew protection platform-wide and per tenant without downtime or configuration loss, resuming
  after interruption; production refuses an unsafe key; no secret or key fragment reaches logs, audit, exports or
  telemetry.
- No API response, screen, export, notification or agent-facing interface contains a secret; surfaces show only
  configured / not-configured; newly supplied secrets are never echoed; omitting a credential retains it.
- Every existing integration keeps working after rollout without re-entering credentials, and genuine credential
  failures still surface today's re-auth guidance.
- Only Control Center can read tenant secrets; Agent Runtime and Communication Hub hold no key and no stored
  secret.

## 8. Pre-Test / Environment Checklist

- [ ] `top_priority_rules` re-read; no step requires Agent Runtime or Communication Hub to hold or decrypt a secret.
- [ ] `alembic current` matches the newest revision file (the one adding the key tables and protected MCP columns);
      otherwise `alembic upgrade head` and restart Control Center before running anything.
- [ ] Test database is real PostgreSQL; `information_schema` shows `tenant_data_keys`, `key_rotation_runs` and the
      protected MCP secret columns with the expected nullability.
- [ ] At least one constraint-violation attempt that the database must reject, and one previously-illegal state
      that must now succeed (NULL-tenant platform key).
- [ ] A dedicated 32-byte test master key plus key identifier distinct from the shipped placeholder, and a second
      key for rotation; no key material committed.
- [ ] Production-refusal tests set the production selector for the child process only.
- [ ] Seeding helper run once so every fixture scope has an active data key (or the fixture seeds and asserts it).
- [ ] Two tenants plus one NULL-tenant row available for boundary and platform-scope scenarios.
- [ ] No test writes a real vendor credential; outbound calls use mocked HTTP endpoints or marked local stubs.
- [ ] Baseline migration head recorded before the change so the point of no return and rollback cost can be stated.

## 9. Test Files (verified present)

### Crypto, registry and rules (unit)

- `backend/tests/core/test_secret_envelope.py` — round-trip breadth, non-determinism, tamper, truncation, format
  version, wrong tenant/table/column/record/generation, legacy-format detection, key manager, key store
  cache/invalidation, platform vs tenant scope.
- `backend/tests/core/test_tenant_data_key_seeding.py` — seed idempotency (platform + one key per tenant).
- `backend/tests/core/test_secret_registry.py` — registry completeness, hashed-class guard, AAD location key,
  unregistered-column guard.
- `backend/tests/core/test_api_masking.py` — indicator reduction and ciphertext stripping.
- `backend/tests/core/test_log_redaction.py` — secret/key/ciphertext redaction incl. the decrypt-failure path.
- `backend/tests/core/test_url_sanitizer.py` — embedded-credential rejection/strip and schema adoption on writes.
- `backend/tests/unit/test_startup_key_validation.py` — production refusal vs non-production warning matrix and
  app-factory wiring.

### Adoption, backfill, audit, rotation (service behaviour)

- `backend/tests/core/test_secret_site_adoption.py` — legacy ciphertext readable, re-emitted as a bound envelope,
  each adopted site.
- `backend/tests/services/test_mcp_oauth_secret.py` — MCP session/server OAuth secret move-and-clear, protected-column
  precedence, legacy blob tolerance, platform-scope server.
- `backend/tests/services/test_secret_audit.py` — classification (envelope/legacy/plaintext-suspect/unreadable/
  hashed), value-free report, pass verdict on a protected estate.
- `backend/tests/services/test_secret_backfill.py` — dry-run writes nothing, idempotent rerun, cursor resume,
  per-row failure isolation, plaintext OAuth move and clear.
- `backend/tests/services/test_secret_rotation.py` — master-key re-wrap and tenant rotation: dry-run, resume,
  interruption, missing previous key, one running run per scope, reads during rotation.
- `backend/tests/services/test_tenant_secret_reprotection.py` — adoption re-protection idempotency.
- Extended regressions: `backend/tests/services/test_mcp_oauth_service.py`,
  `backend/tests/services/test_oauth_refresh_classification.py`,
  `backend/tests/services/test_mcp_oauth_reauth_tenant.py`.

### API / contract

- `backend/tests/api/v1/test_mcp_hub_api.py` — MCP server/session masking, write-only secret, omission semantics,
  legacy blob strip, callback keeps the secret out of metadata.
- `backend/tests/services/test_credential_response_indicators.py` — the shared indicator contract for identity
  provider, MCP server, model config, decision provider and notification property responses (indicator only, no
  value, no ciphertext).
- `backend/tests/test_system_config_api.py` — identity-provider list/detail returns `has_client_secret` and never
  the stored payload (S31).
- `backend/tests/integration/test_system_one_provider_config.py` — decision provider `has_api_key` indicator and
  configured/unconfigured status.
- Regressions (no disclosure assertion changed): `backend/tests/api/test_model_configs_api.py`,
  `backend/tests/integration/test_decision_providers_crud.py`, `backend/tests/test_oidc_config_crud_slots.py`,
  `backend/tests/test_oidc_config_service.py`.
- Extended: `backend/tests/unit/test_model_config_service.py`, `backend/tests/unit/test_agent_identity_service.py`,
  `backend/tests/unit/test_notification_service.py`, `backend/tests/unit/test_mcp_proxy.py`,
  `backend/tests/unit/test_mcp_session.py`, `backend/tests/unit/test_mcp_hub.py`.

### Real PostgreSQL, security, CLI, structural

- `backend/tests/db/test_tenant_secret_encryption_schema.py` — migration up/down, `information_schema`, nullable
  protected columns, partial-unique + FK constraint negatives, representative inserts.
- `backend/tests/db/test_secret_no_plaintext_db.py` — direct-column sentinel proof for every adopted site
  (model, decision, identity provider, agent identity tokens, MCP session credentials, MCP server/session OAuth
  secrets, notification properties).
- `backend/tests/security/test_tenant_secret_boundary.py` — cross-tenant/record/column/table reuse fails closed;
  platform value does not decrypt in tenant scope; adoption re-protection.
- `backend/tests/integration/test_secret_operator_cli.py` — audit exit code is the verdict and output is value-free;
  backfill/master-key dry-run mutates nothing; rotation status read-only.
- `backend/tests/test_service_segregation_structure.py` — AR/CH import no vault/key/envelope module and read no key
  variable.
- Extended tenancy regressions: `backend/tests/integration/test_multitenant_auth_chain.py`,
  `backend/tests/security/test_cross_tenant_isolation.py`, `backend/tests/integration/test_database_isolation.py`,
  `backend/tests/integration/test_token_refresh_security.py`,
  `backend/tests/integration/test_mcp_oauth_bearer_auth.py`.

### Frontend / E2E

- `frontend/src/__tests__/IdentityProviderConfigForm.test.tsx`,
  `frontend/src/__tests__/IdentityProvidersConfigPage.test.tsx`,
  `frontend/src/__tests__/LoginPage.refined.test.tsx` — consume the secret indicator, never the ciphertext;
  configured placeholder and omission behaviour.
- `e2e/tests/oidc-login-flows.spec.ts` — updated fixture shape (`has_client_secret` replaces the removed ciphertext
  field). No new browser journey: see §2.

### Manual

- DB-copy-without-key exercise against a restored dump; key-destruction semantics; screen review confirming every
  credential surface shows an indicator; audit evidence sign-off.
