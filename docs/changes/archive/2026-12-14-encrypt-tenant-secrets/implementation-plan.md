# Implementation Plan: encrypt-tenant-secrets

## Overview

Replace the single global vault key and the remaining plaintext credential gaps with tenant-bound AES-256-GCM envelope encryption whose master key lives only in Control Center's environment. Every secret-bearing site is adopted behind one façade, legacy values are read and upgraded progressively, operators can rotate and audit protection without downtime, and production refuses to boot on an unsafe key. Passwords and other one-way hashed credentials stay hashed and are asserted, not changed.

## Task Checklist

### Phase 0 — Safety net & inventory

- [x] 0.1 — Create the canonical secret registry enumerating every secret-bearing location
- [x] 0.2 — Add a guard test that fails when a secret-bearing column is not registered
- [x] 0.3 — Record hashed and operational secret classes and add a read-only baseline audit command
- [x] 0.4 — Capture baseline behaviour tests for every existing vault consumer

### Phase 1 — Key & envelope service in Control Center

- [x] 1.1 — Define the versioned ciphertext envelope contract
- [x] 1.2 — Implement the protection key manager for the external master key
- [x] 1.3 — Implement the tenant key store access layer for wrapped data keys
- [x] 1.4 — Implement AAD-bound encrypt and decrypt with envelope verification
- [x] 1.5 — Add legacy-format read compatibility and upgrade-on-read
- [x] 1.6 — Build the compatibility façade that preserves every `get_vault()` consumer
- [x] 1.7 — Add platform-scope resolution for NULL-tenant legacy rows
- [x] 1.8 — Unit-test envelope round-trip, tamper detection, and binding failures

### Phase 2 — Schema & migration

- [x] 2.1 — Add the `TenantDataKey` model
- [x] 2.2 — Add the `KeyRotationRun` model
- [x] 2.3 — Register the new models and adjust the MCP secret-bearing model fields
- [x] 2.4 — Autogenerate and review the additive Alembic migration with downgrade
- [x] 2.5 — Make reads tolerate both old and new row shapes during rollout
- [x] 2.6 — Add an idempotent helper that seeds the platform key and one key per tenant
- [x] 2.7 — Test migration upgrade and downgrade against a real database

### Phase 3 — Adopt all secret sites

- [x] 3.1 — Route MCP session credentials through the scoped façade
- [x] 3.2 — Move MCP session OAuth client secrets out of plaintext metadata
- [x] 3.3 — Move MCP server OAuth client secrets out of the plaintext blob
- [x] 3.4 — Route model-provider API keys through the scoped façade
- [x] 3.5 — Route decision-model provider API keys through the scoped façade
- [x] 3.6 — Route identity-provider client secrets through the scoped façade
- [x] 3.7 — Route agent identity tokens through the scoped façade
- [x] 3.8 — Route notification channel properties through the scoped façade
- [x] 3.9 — Reject or strip credentials embedded in base addresses and URLs

### Phase 4 — Legacy upgrade & backfill

- [x] 4.1 — Upgrade legacy values on read for every secret site
- [x] 4.2 — Add the operator backfill command with a dry-run mode
- [x] 4.3 — Implement a resumable, idempotent batch engine with a cursor
- [x] 4.4 — Backfill the plaintext OAuth client secrets for servers and sessions
- [x] 4.5 — Re-express legacy ciphertext as tenant-bound envelopes
- [x] 4.6 — Produce a verification report that classifies every location
- [x] 4.7 — Re-protect adopted configuration during tenant creation

### Phase 5 — API & telemetry hygiene

- [x] 5.1 — Replace MCP server OAuth secret disclosure with a configured indicator
- [x] 5.2 — Replace identity-provider ciphertext disclosure with a configured indicator
- [x] 5.3 — Confirm model and decision-provider surfaces stay indicator-only
- [x] 5.4 — Enforce "omit means unchanged" for every secret-bearing write
- [x] 5.5 — Add the shared API masking helper
- [x] 5.6 — Add the log redaction helper and apply it to decrypt failure paths
- [x] 5.7 — Redact secrets from audit and telemetry payloads and add leak tests

### Phase 6 — Rotation

- [x] 6.1 — Implement external master-key rotation that re-wraps data keys only
- [x] 6.2 — Implement per-tenant data-key rotation with batch re-encryption
- [x] 6.3 — Persist rotation-run progress, resume support, and audit records
- [x] 6.4 — Expose rotation through operator CLI commands
- [x] 6.5 — Test zero-downtime reads and resumable interruption

### Phase 7 — Startup validation

- [x] 7.1 — Refuse production startup on a missing, placeholder, or weak key
- [x] 7.2 — Warn explicitly in non-production environments
- [x] 7.3 — Wire validation into the startup sequence with an actionable message
- [x] 7.4 — Test production refusal and development warning paths

### Phase 8 — Tests & documentation

- [x] 8.1 — Consolidate unit coverage for the registry, envelope, facade, and masking
- [x] 8.2 — Add integration tests asserting no plaintext remains in the database
- [x] 8.3 — Add tenant-boundary and cross-record reuse tests
- [x] 8.4 — Add a structural test that no key or vault reaches Agent Runtime or Communication Hub
- [x] 8.5 — Write the rollout, rollback, and operations notes
- [x] 8.6 — Run the final zero-plaintext acceptance audit

## Phase 0 — Safety net & inventory

### 0.1 — Create the canonical secret registry enumerating every secret-bearing location

Create a single registry module that lists every place a tenant secret can be stored: MCP session credentials, MCP server and session OAuth client secrets, model-provider API keys and base addresses, decision-provider API keys and base addresses, identity-provider client secrets, agent identity access/refresh/secondary refresh tokens, notification channel property values, and the address fields that can embed credentials. Each entry records table, column, owning model, protection class (envelope-protected, one-way hashed, operational, or address-scan), and the AAD location key used for binding. This registry is the only source of truth for audits, backfill, and rotation.

**Done when** the registry module exists, every entry compiles into a strongly typed record, and the set of locations matches the inventory in `data-model.md`.

### 0.2 — Add a guard test that fails when a secret-bearing column is not registered

Add a test that introspects the SQLAlchemy metadata for known secret-bearing tables and fails if a credential-shaped column is present but absent from the registry, or if a registry entry points at a missing model or column. The test also fails if a hashed column is classified as envelope-protected.

**Done when** the guard test passes on the current schema and fails when a synthetic unregistered secret column is added in the test fixture.

### 0.3 — Record hashed and operational secret classes and add a read-only baseline audit command

Register the one-way hashed credentials (platform user password credential, agent API key hash, agent client key hash, invitation token hash) and the operational secrets (CA private key on disk, super-admin password in environment) as explicit non-reversible classes. Add a read-only audit command that scans every registered location and reports counts of envelope-protected, legacy-format, plaintext-suspect, and hashed values, plus address fields with embedded credentials. The command prints counts and location names only, never a value.

**Done when** running the audit command against the current development database produces a report that names each location and its classification, and the hashed classes are asserted as never envelope-protected.

### 0.4 — Capture baseline behaviour tests for every existing vault consumer

Add or extend tests that exercise each current vault consumer through its public entry point: MCP proxy auth header build, tool sync, OAuth refresh, MCP session connection test, model config create/read/update, decision provider create/read/update, identity provider create/read, agent identity OAuth completion and refresh, notification channel create/read, permission resolution, API key identity resolution, and certificate authority load. These become the regression baseline for the façade.

**Done when** the baseline suite passes against the current single-key vault and each consumer has at least one asserted round-trip.

## Phase 1 — Key & envelope service in Control Center

### 1.1 — Define the versioned ciphertext envelope contract

Define a self-describing envelope that carries format version, scope (tenant or platform), key version, external key generation, nonce, and ciphertext+tag. The envelope must be serialisable into the existing text columns and must be distinguishable from the legacy base64 blob without a database flag. Document the contract in code comments and align it with `data-model.md`.

**Done when** the envelope type exists, serialises and parses deterministically, and a parse of the legacy format is unambiguously rejected as non-envelope.

### 1.2 — Implement the protection key manager for the external master key

Implement a Control Center-only manager that loads the external master key from configuration, records its key identifier and generation, and exposes wrap and unwrap operations for data keys. It must never persist the master key, never log it, and must reject absent or structurally invalid keys at construction. It exposes the active generation so envelopes can record which master key wrapped the data key.

**Done when** the manager loads a valid key, rejects a missing or malformed key, exposes the active key identifier and generation, and no code path writes the key to logs or the database.

### 1.3 — Implement the tenant key store access layer for wrapped data keys

Implement the access layer that reads the active wrapped data key for a scope from the key table, unwraps it with the master key, and caches it only in process memory with an explicit invalidation hook. It supports tenant scope and platform scope, rejects a retired key for new writes, and allows reads against a superseded generation while rotation completes.

**Done when** the layer returns an unwrapped key for a tenant and for the platform scope, returns a clear error when no active key exists, and its cache can be invalidated without a restart.

### 1.4 — Implement AAD-bound encrypt and decrypt with envelope verification

Implement encrypt and decrypt that bind the ciphertext to (tenant or platform scope, table, column, record identifier) as additional authenticated data. Decrypt must verify the envelope's format version, scope, key generation, and AAD tuple before returning plaintext; any mismatch raises a typed binding error rather than attempting another key. Encrypt must accept the record identifier before the row is persisted or use the already-assigned identifier.

**Done when** an envelope produced for one tenant/table/column/record decrypts only for that tuple, and every other tuple combination fails with a typed error.

### 1.5 — Add legacy-format read compatibility and upgrade-on-read

Detect the legacy single-key format, decrypt it with the current master key as today, and return plaintext to the caller. On the next write, or immediately when a migration context allows it, re-emit the value as an envelope. A mixed estate of legacy and envelope values must never raise during normal reads.

**Done when** a legacy-format value is readable through the new service and is re-written as an envelope on the next persist, with no consumer-visible error.

### 1.6 — Build the compatibility façade that preserves every `get_vault()` consumer

Keep the existing accessor name and call shape so MCP proxy, tool sync, OAuth refresh, model binding, config and identity services, token refresh, permission resolution, notifications, certificate authority, and API routers continue to compile. The façade delegates to the envelope service, requires a tenant or platform scope (resolved from the request/session tenant context when not supplied), and rejects unscoped calls for envelope-protected locations.

**Done when** every existing consumer compiles and its baseline test passes through the façade, and an unscoped call for a protected location raises a typed scope error.

### 1.7 — Add platform-scope resolution for NULL-tenant legacy rows

Implement resolution that maps rows with no tenant assignment (pre-adoption and tenancy-disabled data) to the platform-scope data key. The resolution must be explicit, not a silent fallback to another tenant's key, and it must be recorded in the envelope so an audit can distinguish platform-scope values.

**Done when** a NULL-tenant row encrypts and decrypts under the platform scope and a scoped tenant read of that row does not decrypt.

### 1.8 — Unit-test envelope round-trip, tamper detection, and binding failures

Add unit tests for successful round-trip, single-byte ciphertext tampering, truncated envelopes, wrong tenant, wrong table or column, wrong record identifier, wrong key generation, legacy-format read, and platform-scope separation.

**Done when** all envelope unit tests pass and each failure mode raises the specific typed error defined in Phase 1.

## Phase 2 — Schema & migration

### 2.1 — Add the `TenantDataKey` model

Add the model for a per-tenant and platform-scope wrapped data key with tenant reference, scope enum, key version, external key generation, wrapped key material, lifecycle status, and timestamps. Exactly one active key per scope is enforced by a partial unique constraint where appropriate; superseded keys are retained as retired so older envelopes keep decrypting.

**Done when** the model imports cleanly, autogenerate sees it, and the constraints express one active key per scope.

### 2.2 — Add the `KeyRotationRun` model

Add the rotation-run model with scope, status, from/to key versions, counts, dry-run flag, resume cursor, last error, trigger actor, and timestamps. Only one running run per scope is allowed.

**Done when** the model imports cleanly, autogenerate sees it, and the status/count/cursor fields cover platform re-wrap and tenant re-encryption runs.

### 2.3 — Register the new models and adjust the MCP secret-bearing model fields

Import both new models in the models package so Alembic detects them. Adjust the MCP server and session models so the confidential OAuth client secret has a dedicated protected column separate from the non-secret discovery blob, and clarify in comments that the stored blob holds only non-secret parameters. Add the tenant-to-data-key and tenant-to-rotation-run relationships.

**Done when** the models package imports both new models, the MCP models expose the protected secret column and the non-secret blob, and autogenerate proposes the expected additive columns and tables.

### 2.4 — Autogenerate and review the additive Alembic migration with downgrade

Generate the migration with autogenerate, review it manually for correct down-revision chaining, additive-only behaviour, correct enum handling, and a working downgrade. The migration adds the two tables and the protected MCP secret columns; it must not read or rewrite existing secret values.

**Done when** the migration applies to a clean database and to a copy of the development database, and its downgrade removes only what it added without touching existing data.

### 2.5 — Make reads tolerate both old and new row shapes during rollout

Update the read paths for MCP servers and sessions so a blob that still contains a plaintext client secret is handled without error and without disclosing it, and a blob that contains only non-secret parameters is handled normally. The code must not assume the protected column is populated.

**Done when** a row with the old blob shape and a row with the new shape both load and serve requests during the rollout window.

### 2.6 — Add an idempotent helper that seeds the platform key and one key per tenant

Add a deterministic helper that creates the platform-scope data key and one active data key per existing tenant, skipping scopes that already have an active key. It must be safe to run repeatedly and must be callable from startup and from the backfill command.

**Done when** running the helper twice leaves exactly one active key per scope and reports the number created versus skipped.

### 2.7 — Test migration upgrade and downgrade against a real database

Add an integration test that applies the migration, verifies the new tables and columns exist with the expected nullability, inserts representative rows, and then exercises the downgrade. Follow the project rule that database-change tests verify real schema effects rather than only service logic.

**Done when** the upgrade and downgrade test passes against a real PostgreSQL database and asserts the new schema objects.

## Phase 3 — Adopt all secret sites

### 3.1 — Route MCP session credentials through the scoped façade

Change MCP session credential write and read paths (API create/update, proxy auth header build, tool sync, OAuth refresh, connection test) to use the scoped façade bound to the session's tenant and record identifier. Ensure no path still calls the legacy unscoped encrypt or decrypt for this location.

**Done when** MCP session credentials round-trip through the façade, the tool-call and sync baseline tests pass, and a grep for legacy vault use in these paths returns none.

### 3.2 — Move MCP session OAuth client secrets out of plaintext metadata

At OAuth callback and re-authentication time, persist the confidential client secret into the protected session column instead of the JSON metadata blob, and keep token endpoint, client identifier, scopes, and expiry hints in the non-secret metadata. On refresh, read the client secret from the protected column. The code must tolerate sessions whose metadata still contains a plaintext secret until they are upgraded.

**Done when** new and re-authenticated sessions store no client secret in metadata, refresh still succeeds, and old-shape sessions still refresh during the rollout window.

### 3.3 — Move MCP server OAuth client secrets out of the plaintext blob

When a server OAuth configuration is saved, extract any client secret from the blob, store it only in the protected server column bound to (tenant, server, field), and keep the non-secret discovery parameters in the blob. The authorize and discovery paths read the protected secret rather than the blob. Saving without a new secret must retain the stored one.

**Done when** no new server row stores a plaintext client secret, the OAuth authorization flow works for a confidential client, and re-saving without a secret keeps the existing secret.

### 3.4 — Route model-provider API keys through the scoped façade

Change model config create, update, model listing, and model binding to use the scoped façade for the existing encrypted API key column, bound to the provider config record. Keep the single existing home; do not add a duplicate credential column.

**Done when** model config create/update/read and model invocation round-trip through the façade and the model config baseline tests pass.

### 3.5 — Route decision-model provider API keys through the scoped façade

Change decision provider create, update, connection test, and active-provider reads to use the scoped façade for the existing encrypted API key column, bound to the provider record. Decryption stays inside the Control Center decision path.

**Done when** decision provider create/update/test and the decision pre-call path round-trip through the façade and the provider baseline tests pass.

### 3.6 — Route identity-provider client secrets through the scoped façade

Change identity provider create/update, registry reload, and token-refresh reads to use the scoped façade for the client secret, bound to the provider config record. The stored value remains ciphertext; no read path returns it to a client.

**Done when** identity provider create/update, OIDC discovery, and token refresh round-trip through the façade and no response includes the secret.

### 3.7 — Route agent identity tokens through the scoped façade

Change OAuth completion, identity-from-OAuth creation, both refresh services, permission resolution, API key identity resolution, and the agent-runtime token retrieval path to use the scoped façade for access, refresh, and secondary refresh token columns, bound to the identity record. Refresh rewrites a fresh envelope on the same row and keeps the existing re-auth flag behaviour.

**Done when** agent identity token completion and refresh round-trip through the façade and the identity refresh baseline tests pass.

### 3.8 — Route notification channel properties through the scoped façade

Change channel property create/update and the delivery-time dispatcher to use the scoped façade bound to the owning channel and property. Non-secret properties remain readable values; secret properties are never returned in clear.

**Done when** channel create/read/update and notification delivery round-trip through the façade and secret property values never appear in a response.

### 3.9 — Reject or strip credentials embedded in base addresses and URLs

Add a shared URL sanitiser used by MCP server base address, model provider base address, and decision provider base address validation. A URL carrying userinfo credentials is rejected with an actionable validation error or stripped before storage, so no unprotected duplicate secret is persisted. The sanitiser must not rewrite ordinary URLs.

**Done when** a base address with embedded credentials is refused or stored credential-free, ordinary URLs are unchanged, and the validation message is actionable.

## Phase 4 — Legacy upgrade & backfill

### 4.1 — Upgrade legacy values on read for every secret site

Implement opportunistic upgrade: when a read encounters a legacy-format value for an envelope-protected location, decrypt it, re-encrypt it as a tenant-bound envelope, persist it in the same transaction when safe, and return plaintext to the caller. When a read encounters a plaintext OAuth secret in a blob, move it to the protected column and clear it. A mixed estate must never error.

**Done when** reading a legacy value converts it on the next safe write and repeated reads are stable, with no consumer-visible failure.

### 4.2 — Add the operator backfill command with a dry-run mode

Add an operator command that enumerates the registry and processes each secret-bearing location in batches. A dry-run mode classifies and counts without writing. The command prints progress and a final summary of converted, skipped, and failed counts only.

**Done when** a dry-run produces the same classification as the audit and writes nothing, and a real run converts eligible rows.

### 4.3 — Implement a resumable, idempotent batch engine with a cursor

Implement batching keyed by record identifier with a persisted resume cursor, so an interrupted run resumes without reprocessing completed rows. Re-running a completed batch is a no-op. Failures are recorded per row and do not abort the whole run.

**Done when** interrupting and restarting a run completes without duplicate work and the processed plus skipped counts equal the eligible total.

### 4.4 — Backfill the plaintext OAuth client secrets for servers and sessions

Process MCP servers and sessions that still hold a plaintext client secret in their OAuth blob: protect the secret for the owning tenant and record, persist it in the protected column, and clear it from the blob only after the protected copy is confirmed. Re-running the step is a no-op.

**Done when** the audit reports zero plaintext-suspect OAuth secret locations for servers and sessions, and OAuth refresh still succeeds for converted rows.

### 4.5 — Re-express legacy ciphertext as tenant-bound envelopes

Process every envelope-protected location that still holds legacy single-key ciphertext, converting each value to a tenant-bound envelope while preserving the plaintext. Platform-scope rows convert under the platform key. The step is idempotent and resumable.

**Done when** the audit reports zero values in the legacy format across all protected locations.

### 4.6 — Produce a verification report that classifies every location

Extend the audit command into a verification report that groups results by location and classification, includes address-field credential findings, and gives a clear pass or fail verdict. The report contains counts and location names only, never a value.

**Done when** the report is repeatable on demand, names every registered location, and returns a non-zero exit code when any plaintext-suspect or legacy value remains.

### 4.7 — Re-protect adopted configuration during tenant creation

Hook tenant creation and data adoption so adopted secret-bearing rows are re-protected under the adopting tenant's key generation and AAD binding instead of carrying the platform or previous tenant binding forward. This runs per tenant and is idempotent.

**Done when** an adopted integration's secret decrypts under the new tenant and no longer decrypts under the platform scope, with the integration still working.

## Phase 5 — API & telemetry hygiene

### 5.1 — Replace MCP server OAuth secret disclosure with a configured indicator

Change the MCP server read schema and handlers so the whole OAuth blob is never returned. Return only non-secret discovery parameters and a boolean indicating whether a client secret is configured. The update handler accepts a write-only secret, never echoes it, and treats an omitted secret as unchanged.

**Done when** server list and detail responses contain no secret or ciphertext and carry the configured indicator, and an update omitting the secret preserves it.

### 5.2 — Replace identity-provider ciphertext disclosure with a configured indicator

Change the identity provider response schema and both the system and platform handlers so the stored ciphertext is never returned. Return a boolean indicating whether a client secret is configured. An update that omits the secret keeps the stored value.

**Done when** identity provider list and detail responses contain no ciphertext and carry the configured indicator, and an update without a secret retains it.

### 5.3 — Confirm model and decision-provider surfaces stay indicator-only

Verify the model config and decision provider read schemas already expose only configured indicators and add regression tests that fail if a key or ciphertext field is introduced. Confirm address fields are the sanitised values, not the raw submitted addresses.

**Done when** both provider surfaces assert indicator-only responses and sanitised addresses in tests.

### 5.4 — Enforce "omit means unchanged" for every secret-bearing write

Audit every create and update handler that accepts a secret and make omission preserve the stored value rather than blanking it. A rotated or newly supplied secret is written but never echoed in the response.

**Done when** a test per secret-bearing write proves that omitting the secret preserves it and that supplying one does not appear in the response.

### 5.5 — Add the shared API masking helper

Implement one helper used by every credential response to produce configured indicators and to strip secret and ciphertext fields before serialisation. The helper is the single place that decides what a credential surface may return.

**Done when** all credential response builders use the helper and a test asserts that a payload containing a secret or ciphertext is reduced to indicators.

### 5.6 — Add the log redaction helper and apply it to decrypt failure paths

Implement a redaction helper and a logging filter that removes secret, key, and ciphertext material from log records. Apply it to every decrypt failure path and to OAuth exchange error paths that currently include provider response text, so a provider error cannot carry a secret into logs.

**Done when** crafted log records containing secrets are emitted redacted, and decrypt failure tests assert no secret material appears in captured logs.

### 5.7 — Redact secrets from audit and telemetry payloads and add leak tests

Review audit-event details, telemetry attributes, and error responses for secret-bearing fields and route them through the redaction helper. Add tests that scan responses, audit detail, and captured telemetry for known secret sentinels.

**Done when** sentinel-secret leak tests pass across responses, audit detail, and telemetry, and no error message contains a stored value.

## Phase 6 — Rotation

### 6.1 — Implement external master-key rotation that re-wraps data keys only

Add a rotation operation that unwraps each data key with the previous master key and re-wraps it with the new active master key, updating the external key generation. It never touches tenant data, is fast, and is safe to interrupt.

**Done when** after rotation every data key unwraps with the new master key, no secret row is rewritten, and an interrupted run resumes to completion.

### 6.2 — Implement per-tenant data-key rotation with batch re-encryption

Add a tenant-scoped operation that creates a new data-key generation, re-encrypts that tenant's envelopes in batches under the new key with fresh AAD, and retires the old key only after all rows are converted. Other tenants are untouched.

**Done when** a tenant rotation completes with all of that tenant's values on the new generation and every other tenant's values unchanged and readable.

### 6.3 — Persist rotation-run progress, resume support, and audit records

Write rotation-run rows with scope, status, counts, cursor, and last error, allow only one running run per scope, and record start, completion, failure, and resume events in the audit trail without any secret material. Reads during rotation continue against whichever generation an envelope carries.

**Done when** a rotation run is visible with accurate counts, an interrupted run resumes from its cursor, and audit records name the operation and scope only.

### 6.4 — Expose rotation through operator CLI commands

Add operator commands for platform master-key rotation and per-tenant data-key rotation, with a dry-run where meaningful and a summary output. No new HTTP API is introduced for rotation.

**Done when** both commands run end to end against a development database and print accurate summaries.

### 6.5 — Test zero-downtime reads and resumable interruption

Add tests that perform reads throughout a rotation, interrupt and resume a tenant rotation mid-batch, and assert that no read fails and no value is left without a valid generation. Add a test that a rotation failure names the tenant and scope.

**Done when** reads succeed during rotation, an interrupted run resumes correctly, and failure attribution is tenant-scoped.

## Phase 7 — Startup validation

### 7.1 — Refuse production startup on a missing, placeholder, or weak key

Implement validation that, in production, aborts startup when the external key is absent, matches a known placeholder, or is shorter than the required strength. The failure must name the configuration variable and explain the required action without printing key material.

**Done when** each unsafe production configuration aborts startup with a distinct actionable message and no key material in output.

### 7.2 — Warn explicitly in non-production environments

In non-production, emit an explicit warning for the same unsafe conditions instead of aborting, so local development remains possible while the risk is visible.

**Done when** each unsafe non-production configuration starts with a clear warning and the message identifies the variable.

### 7.3 — Wire validation into the startup sequence with an actionable message

Call validation early in Control Center startup, before serving traffic and before any key operation. A key load failure is a startup failure, not a degraded mode.

**Done when** the startup sequence invokes validation first, and a forced key-load failure prevents the service from serving requests.

### 7.4 — Test production refusal and development warning paths

Add tests that set the environment and key combinations and assert refusal versus warning, including the placeholder default that currently ships.

**Done when** the refusal and warning matrix is covered by automated tests.

## Phase 8 — Tests & documentation

### 8.1 — Consolidate unit coverage for the registry, envelope, facade, and masking

Consolidate the unit tests from earlier phases into stable suites for the secret registry, envelope cryptography, tenant key store, compatibility façade, URL sanitiser, API masking, and log redaction. Remove duplication and keep each suite focused.

**Done when** the unit suites pass together and cover every new module's public behaviour.

### 8.2 — Add integration tests asserting no plaintext remains in the database

Add integration tests that create representative secrets for every site, then query the underlying columns directly and assert the stored values are envelopes, contain no sentinel plaintext, and contain no legacy format. Include OAuth metadata and server OAuth blob assertions.

**Done when** the direct-database assertions pass for every registered location.

### 8.3 — Add tenant-boundary and cross-record reuse tests

Add tests that copy a stored envelope into another tenant, another record, and another column and assert decryption fails with a binding error and is recorded as a security event. Include a platform-scope value moved to a tenant scope.

**Done when** every cross-boundary reuse attempt fails closed and is observable as a security event.

### 8.4 — Add a structural test that no key or vault reaches Agent Runtime or Communication Hub

Add a structural test that asserts Agent Runtime and Communication Hub packages do not import the vault, key manager, or envelope service, and that no internal response carries a key fragment or data key.

**Done when** the structural test passes and fails if a prohibited import is introduced.

### 8.5 — Write the rollout, rollback, and operations notes

Produce the deployment and operations notes for this change: environment variables, key provisioning pre-flight, ordered rollout, the point of no return, rollback consequences, rotation runbook, audit runbook, and alerting on decrypt failures and remaining legacy values.

**Done when** the deployment and operations documents cover provisioning, rollout order, rotation, audit, rollback, and alerting.

### 8.6 — Run the final zero-plaintext acceptance audit

Run the verification report against a fully migrated environment and confirm zero plaintext-suspect locations and zero legacy-format values, with hashed credentials asserted unchanged.

**Done when** the acceptance audit reports pass for every registered location and the hashed classes are unchanged.

## Completion Checklist

- [x] Every secret-bearing location is registered and the completeness guard passes
- [x] Envelope encrypt/decrypt is tenant-, table-, column-, and record-bound with AAD
- [x] Legacy values are readable during rollout and upgraded to envelopes
- [x] The two plaintext OAuth secret blobs no longer contain a client secret
- [x] No secret-bearing endpoint returns a secret or ciphertext; only configured indicators
- [x] Omitting a secret on create/update preserves the stored value
- [x] Base addresses reject or strip embedded credentials
- [x] Backfill is resumable, idempotent, dry-run capable, and verified
- [x] Tenant adoption re-protects adopted secrets
- [x] Master-key and per-tenant rotation run without downtime and are resumable
- [x] Production refuses an unsafe key; non-production warns
- [x] Logs, errors, audit records, and telemetry contain no secret material
- [x] Passwords and other one-way hashed credentials remain hashed and unchanged
- [x] Agent Runtime and Communication Hub hold no key and perform no decryption
- [x] The final audit reports zero plaintext and zero legacy values
