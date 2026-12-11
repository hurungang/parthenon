# Security — Secret Protection (core)

> Part of the [security hub](tech-spec.md) · [technology documentation](../../README.md).

## Overview

Secret protection is a Control Center-only stack: a **secret registry** enumerates every secret-bearing location, a **protection key manager** holds the external master key, a **tenant key store** caches unwrapped data keys per scope, and an **envelope cipher** produces and verifies the versioned, AAD-bound envelope. A **compatibility façade** (`CredentialVault`) is the only entry point other CC modules use.

## Secret registry

The registry is data, not behaviour: one entry per secret-bearing location with its protection class (reversibly envelope-protected or one-way hashed), owning model, column, and how the location resolves its scope (`tenant`, `platform`, or `via_parent`). It is the single source of truth for audits, backfill, rotation and the unregistered-secret guard.

## Protection key manager and tenant key store

- The key manager loads the external master key and its identifier/generation from configuration, holds it in memory for the process lifetime, and exposes wrap/unwrap for data keys only.
- The key store reads the active wrapped data key for a tenant or platform scope, unwraps it through the key manager, and caches it in process memory with an invalidation hook. During rotation it permits reads against a superseded generation until conversion completes.
- `ensure_active_key` is idempotent and race-safe and reports whether it created the key; `seed_tenant_data_keys` ensures the platform-scope key and one active key per tenant and returns scope tokens only.
- Only wrapped keys are persisted. A readable key, a key fragment, or the master key never reaches a table, log, trace, or response.

## Envelope and binding

Every protected value is a self-describing envelope carrying format version, scope, data-key generation, external-key generation, nonce, and ciphertext+tag. Decryption verifies all of these plus the AAD tuple `(scope, table, column, record id)` before returning plaintext. The sharing is therefore structural: a value copied to another tenant, record, or column fails binding verification instead of decrypting.

## Compatibility and legacy values

The façade preserves the existing accessor and call shape while making scope mandatory. It also detects the legacy single-key format and plaintext OAuth blob fields, returns the legacy plaintext to the caller, and upgrades the value on the next safe write (or records it for batch backfill). A missing scope for an envelope-protected location is a hard error.

## Key tables

- **Tenant data keys** — one or more wrapped keys per tenant/platform scope with lifecycle (`active`, `rotating`, `retired`), version, and recorded external-key generation.
- **Key rotation runs** — operator-invoked run progress: scope, versions, counts, cursor, status.
- Neither table holds a readable key or the master key.

## API masking and log redaction

- **API masking** produces the configured/not-configured indicator used by every credential response and strips secret/credential/ciphertext keys before serialisation; a single key classifier is shared with log redaction.
- **Log redaction** removes envelopes, wrapped keys, credential key/value pairs, and bearer tokens from strings and structures, and is attached as a logging filter and to decrypt/OAuth failure paths.
- **URL sanitisation** rejects (or, in strip mode, removes) credentials embedded in base addresses and API base addresses so no plaintext duplicate secret is stored by MCP, model, or decision configuration.

## Configuration

| Variable | Purpose | Default and precedence |
|---|---|---|
| `ENVIRONMENT` | Selects the production safety rule | Existing setting; env var wins |
| `CREDENTIAL_VAULT_KEY` | Operator-held external master key | Required in production with no placeholder; development warns; env var wins |
| `CREDENTIAL_VAULT_KEY_ID` | Active master-key generation identifier recorded in envelopes and key rows | Primary identifier default; env var wins |
| `CREDENTIAL_VAULT_KEY_PREVIOUS` | Previous master key used only during rotation to unwrap/re-wrap data keys | Unset by default; env var wins |
| `CREDENTIAL_VAULT_KEY_PREVIOUS_ID` | Previous generation identifier; must match `tenant_data_keys.external_key_generation` | Unset (falls back to `<key_id>-previous`); env var wins |
| `SECRET_ROTATION_BATCH_SIZE` | Batch size for re-encrypt/re-wrap work | Conservative fixed default; env var wins |
| `SECRET_BACKFILL_BATCH_SIZE` | Batch size for legacy conversion | Conservative fixed default; env var wins |

**Production safety rule.** In production, startup is refused when the master key is absent, a known placeholder, or below required strength; non-production emits an explicit warning for the same conditions. Configuration follows the normal env → file → default precedence.

## Error Handling & Failure Semantics

| Condition | Behaviour |
|---|---|
| Master key unavailable, unknown generation, unreadable wrapped data key | Fail closed with a typed protection error; tenant named in operational logs; no plaintext, no unprotected fallback |
| Wrong tenant, location, or record | AAD verification fails before plaintext; typed binding error recorded as a security event; never retried against another tenant's key |
| Corrupt or truncated ciphertext | Typed corruption error; audit reports the location unreadable; row is not silently rewritten or blanked |
| Missing/unsafe key at startup | Production boot aborts with an actionable message naming the variable; non-production starts with a warning |
| Rotation in progress | Reads continue against the envelope's own generation; previous key/version retained until conversion completes |
| Genuine credential failure | Existing re-authentication guidance is preserved; a protection failure is surfaced separately and not retried as transient |

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `SecretRegistry` | class | Canonical enumeration of every secret-bearing location | `backend/app/core/secret_registry.py` |
| `SecretLocation` | class | Typed record of table, column, model, protection class, and AAD location key | `backend/app/core/secret_registry.py` |
| `SECRET_LOCATIONS` | constant | Complete registry consumed by audit, backfill, rotation, and the unregistered-secret guard | `backend/app/core/secret_registry.py` |
| `SecretProtectionClass` | enum | Reversibly envelope-protected or one-way hashed | `backend/app/core/secret_registry.py` |
| `SecretScopeOwner` | enum | Scope resolution: `tenant`, `platform`, `via_parent`; the `platform` scope carries the platform email integration properties | `backend/app/core/secret_registry.py` |
| `build_secret_context` | function | Builds the AAD context for a registered `table.column` bound to a scope and record id | `backend/app/core/secret_registry.py` |
| `EnvelopeCipher` | class | Versioned envelope definition and AAD-bound encrypt/decrypt; the sole crypto primitive | `backend/app/core/secret_envelope.py` |
| `CiphertextEnvelope` | class | Serialisable envelope: version, scope, key generations, nonce, ciphertext | `backend/app/core/secret_envelope.py` |
| `SecretContext` | class | AAD tuple: scope, table, column, record identifier | `backend/app/core/secret_envelope.py` |
| `SecretProtectionError` | exception | Base typed protection failure | `backend/app/core/secret_envelope.py` |
| `SecretBindingError` | exception | AAD binding verification failure | `backend/app/core/secret_envelope.py` |
| `SecretCorruptionError` | exception | Corrupt or truncated envelope | `backend/app/core/secret_envelope.py` |
| `SecretKeyUnavailableError` | exception | Master key or data key cannot be obtained | `backend/app/core/secret_envelope.py` |
| `SecretLegacyFormatError` | exception | Value is not an envelope (legacy or plaintext) | `backend/app/core/secret_envelope.py` |
| `ProtectionKeyManager` | class | Loads/holds the external master key; wraps and unwraps data keys | `backend/app/core/key_management.py` |
| `TenantKeyStore` | class | Reads, unwraps, and caches the active data key per scope | `backend/app/core/key_management.py` |
| `LoadedDataKey` | class | Unwrapped data key with scope/version/generation metadata | `backend/app/core/key_management.py` |
| `SecretEnvelopeService` | class | Scope-aware encrypt/decrypt combining the key store and envelope cipher | `backend/app/core/key_management.py` |
| `ensure_active_key` | method | Returns the active data key plus whether this call created it (idempotent, race-safe) | `backend/app/core/key_management.py` |
| `seed_tenant_data_keys` | function | Idempotently ensures the platform key and one active data key per tenant | `backend/app/core/key_management.py` |
| `DataKeySeedingResult` | class | Scope-token-only summary of a seeding run | `backend/app/core/key_management.py` |
| `begin_rotation` | method | Key-store hook: create the next active data-key version and mark the previous one `rotating` | `backend/app/core/key_management.py` |
| `retire_version` | method | Key-store hook: mark a superseded version `retired` after conversion completes | `backend/app/core/key_management.py` |
| `CredentialVault` | class | Compatibility façade over the envelope cipher; optional scope/context with a transitional unscoped legacy path | `backend/app/core/credential_vault.py` |
| `get_vault` | function | Existing singleton accessor retained for every consumer | `backend/app/core/credential_vault.py` |
| `UNSCOPED_SECRET_CONTEXT` | constant | Platform-scope context used by the transitional unscoped façade path | `backend/app/core/credential_vault.py` |
| `Settings` | class | Holds the external master key and generation identifiers | `backend/app/core/config.py` |
| `validate_vault_key` | method | Length-only validator replaced by the startup safety rule | `backend/app/core/config.py` |
| `CredentialVaultKeyStrength` | enum | `missing` / `placeholder` / `weak` / `safe` classification | `backend/app/core/config.py` |
| `credential_vault_key_strength` | property | Classifies the configured master key for startup validation | `backend/app/core/config.py` |
| `classify_credential_vault_key` | function | Pure, value-free classifier shared by the property and the validator | `backend/app/core/config.py` |
| `log_config_sources` | method | Logs resolved configuration sources without values | `backend/app/core/config.py` |
| `validate_secret_protection_config` | function | Enforces production refusal and non-production warning; never exits the process | `backend/app/core/startup_validation.py` |
| `SecretProtectionConfigError` | exception | Typed production-refusal error carrying variable, classification, environment (never the key) | `backend/app/core/startup_validation.py` |
| `sanitize_base_url` | function | Rejects or strips credentials embedded in a base address (default reject) | `backend/app/core/url_sanitizer.py` |
| `reject_or_strip_embedded_credentials` | function | Detects userinfo and credential-bearing query params; reject or strip with warnings | `backend/app/core/url_sanitizer.py` |
| `strip_embedded_credentials` | function | Strip-mode helper for migration/backfill | `backend/app/core/url_sanitizer.py` |
| `UnsafeURLError` | exception | Structured validation error for a credential-bearing base address | `backend/app/core/url_sanitizer.py` |
| `SanitizedURL` | class | Strip-mode result (URL + warnings, never the credential) | `backend/app/core/url_sanitizer.py` |
| `configured_indicator` | function | Configured/not-configured indicator used by credential responses | `backend/app/core/api_masking.py` |
| `strip_secret_keys` | function | Deep-copies a mapping/list without secret, credential, or ciphertext keys | `backend/app/core/api_masking.py` |
| `is_secret_key` | function | Classifies a dict key as credential-shaped (shared with redaction) | `backend/app/core/api_masking.py` |
| `redact_text` | function | Removes envelopes, wrapped keys, credential pairs, and bearer tokens while keeping operational context | `backend/app/core/log_redaction.py` |
| `redact_secrets` | function | Removes secret, key, and ciphertext material from text and structures | `backend/app/core/log_redaction.py` |
| `SecretRedactionFilter` | class | Logging filter applying redaction to every record | `backend/app/core/log_redaction.py` |
| `attach_redaction_filter` | function | Attaches the redaction filter to a logger/handlers (idempotent) | `backend/app/core/log_redaction.py` |
| `TenantDataKey` | model | Per-tenant and platform-scope wrapped data key with lifecycle and generations | `backend/app/db/models/tenant_data_key.py` |
| `KeyRotationRun` | model | Rotation-run progress, counts, cursor, and status | `backend/app/db/models/key_rotation_run.py` |
| Tenant secret encryption migration | migration | Creates the key tables and the protected MCP secret columns | `backend/alembic/versions/ee6af96ab191_tenant_secret_encryption_keys.py` |
| `test_secret_registry` | test module | Registry completeness, schema consistency, unregistered-secret guard | `backend/tests/core/test_secret_registry.py` |
| `test_secret_envelope` | test module | Envelope round-trip, tamper, binding failures, key store/service, legacy read, façade | `backend/tests/core/test_secret_envelope.py` |
| `test_startup_key_validation` | test module | Production refusal and development warning for missing/placeholder/weak/valid keys (value-free messages) | `backend/tests/unit/test_startup_key_validation.py` |
| `test_api_masking` | test module | Configured indicator, secret-key classification, nested strip | `backend/tests/core/test_api_masking.py` |
| `test_log_redaction` | test module | Envelope/key/bearer redaction, filter behaviour, decrypt-failure leak checks | `backend/tests/core/test_log_redaction.py` |
| `test_url_sanitizer` | test module | Reject/strip, userinfo and query-credential detection, ordinary URL preservation | `backend/tests/core/test_url_sanitizer.py` |
| `test_tenant_data_key_seeding` | test module | Idempotent platform/tenant seeding (created vs skipped, wrapped-only) | `backend/tests/core/test_tenant_data_key_seeding.py` |
| `test_tenant_secret_encryption_schema` | test module | Real-Postgres schema invariants for the key tables and protected columns | `backend/tests/db/test_tenant_secret_encryption_schema.py` |
