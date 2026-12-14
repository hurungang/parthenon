# Technical Specification: encrypt-tenant-secrets

## Technical Overview

The change introduces AES-256-GCM **envelope encryption** inside Control Center, the only service allowed to touch the database. An operator-held master key (KEK) is loaded from the environment and never persisted. For each tenant — and for a platform scope covering rows with no tenant assignment — the platform stores one wrapped data encryption key (DEK) in a new key table; the KEK unwraps the DEK in memory only when a secret is read or written. Every protected value is stamped with a self-describing envelope carrying format version, scope, data-key generation, external-key generation, nonce, and ciphertext+tag, so a stored value states how it was produced and which generation can open it.

Each ciphertext is bound through additional authenticated data to the owning **tenant (or platform) scope, table, column, and record identifier**. Moving a value to another tenant, record, or field makes AAD verification fail before any plaintext is produced, which turns cross-boundary reuse into a detectable security event rather than a silent read. The existing accessor and call shape are preserved through a compatibility façade, so every current consumer — MCP proxy, tool sync, OAuth refresh, model binding, configuration services, token refresh, permission resolution, notifications, and the certificate authority — keeps working while scope becomes mandatory. Values written under the old single global key are still readable and are upgraded to tenant-bound envelopes opportunistically on read or next write, so a mixed estate is a normal, non-erroring state during rollout.

The two remaining plaintext gaps are closed by moving a confidential OAuth client secret out of the MCP server and session JSON blobs into dedicated protected columns, leaving only non-secret discovery parameters in the blobs. Rotation has two independent shapes: rotating the external master key re-wraps only the stored data keys (fast, no data movement), while rotating one tenant's data key re-encrypts that tenant's envelopes in resumable batches. Startup refuses a missing, placeholder, or weak key in production and warns elsewhere. Passwords, API-key hashes, invitation-token hashes, and agent-client key hashes stay one-way hashed and are explicitly excluded from reversible protection.

## Component Breakdown

| Component | Responsibility | Boundary |
|---|---|---|
| **Secret registry** | Canonical enumeration of every secret-bearing location with protection class, owning model, column, and AAD location key. Single source of truth for audits, backfill, and rotation. | Data only; no crypto and no database access of its own. |
| **Protection key manager** | Loads the external master key and its identifier/generation from configuration, never persists or logs it, and exposes wrap/unwrap for data keys. | Control Center only. Holds key material in memory for the process lifetime. |
| **Tenant key store** | Reads the active wrapped data key for a tenant or platform scope, unwraps it through the key manager, caches it in process memory with an invalidation hook, and permits reads against a superseded generation while rotation completes. | Control Center only; persists wrapped keys only. |
| **Envelope cipher** | Defines the versioned envelope and performs AAD-bound encrypt/decrypt, verifying format version, scope, key generations, and the (tenant, table, column, record) tuple before returning plaintext. | Control Center only; the sole crypto primitive. |
| **Compatibility façade** | Preserves the existing vault accessor and call shape for every consumer while resolving a mandatory tenant or platform scope and delegating to the envelope cipher. Also performs legacy-format detection and upgrade-on-read. | The only interface other Control Center modules may use for secrets. |
| **Secret protection errors** | Typed failures for decryption, binding/AAD mismatch, corruption, and unavailable key, so callers can distinguish a real credential problem from a protection problem. | Shared by Control Center modules; never carries plaintext or key material. |
| **Rotation service** | Runs external master-key re-wrap and per-tenant data-key re-encryption in resumable batches, tracking progress and generations. | Control Center only; operator-invoked. |
| **Backfill service** | Enumerates the registry, converts plaintext and legacy values to envelopes in resumable, idempotent batches, and supports a dry-run classification. | Control Center only; operator-invoked. |
| **Protection audit** | Classifies every registered location as protected, legacy, plaintext-suspect, or hashed, scans addresses for embedded credentials, and emits counts and locations only. | Control Center only; read-only and value-free. |
| **Startup validator** | Inhibits production boot on a missing, placeholder, or weak external key and warns in non-production. | Runs before the service serves traffic. |
| **URL sanitiser** | Rejects or strips credentials embedded in base addresses and API base addresses so no plaintext duplicate secret is stored. | Shared validation helper used by MCP, model, and decision configuration. |
| **API masking helper** | Produces configured indicators and strips secret/ciphertext fields before serialisation. | The single disclosure rule for every credential response. |
| **Log redaction helper** | Removes secret, key, and ciphertext material from log records and error strings, and is attached to decrypt and OAuth failure paths. | Cross-cutting; no dependency on the database. |
| **Key tables** | Persist wrapped per-tenant/platform data keys and rotation-run progress; never hold a readable key or the master key. | Control Center database only. |

## API Changes

All routes are under the existing `/api/v1` prefix. No new HTTP endpoint is added for rotation, backfill, or audit; those are operator CLI commands.

| Method | Route path | Before | After |
|---|---|---|---|
| GET | `/mcp/servers` | Returned the whole `oauth_config` blob, which could include a plaintext `client_secret`, and the raw `base_url`. | Returns non-secret OAuth discovery parameters only plus a client-secret-configured indicator; `base_url` is the sanitised value. |
| GET | `/mcp/servers/{server_id}` | Same whole-blob disclosure, including a possible plaintext secret. | Same as list: non-secret parameters plus the configured indicator; no secret or ciphertext. |
| PUT | `/mcp/servers/{server_id}` | Accepted `oauth_config` including a plaintext `client_secret` and echoed the whole config back. | Accepts a write-only client secret, treats an omitted secret as unchanged, stores only the protected column, and echoes no secret. |
| POST | `/mcp/servers/{server_id}/oauth/authorize` | Accepted a manual `client_secret` that later persisted in plaintext metadata. | Accepts the secret write-only for the authorization exchange; nothing plaintext is persisted; response remains the authorization URL. |
| GET | `/mcp/oauth/callback` | Persisted the confidential client secret inside `oauth_metadata` and the token material in the encrypted blob. | Persists the client secret in the protected session column, keeps only non-secret metadata, and returns the same success/session payload. |
| GET | `/mcp/servers/{server_id}/sessions` | Never returned credentials or OAuth metadata (already indicator-safe). | Unchanged response shape; the session OAuth secret has no read path. |
| PUT | `/mcp/servers/{server_id}/sessions/{session_id}` | Accepted `credentials`; omission was already non-destructive, but the OAuth secret lived in plaintext metadata. | Same request shape; omission still preserves credentials; the OAuth secret is never accepted or returned through this route. |
| GET | `/system/identity-providers` | Returned `encrypted_client_secret` masked to the last characters of the ciphertext. | Returns a boolean client-secret-configured indicator; the ciphertext field is removed. |
| GET | `/system/identity-providers/{scope}` | Returned the raw stored ciphertext in detail responses. | Returns the configured indicator only; no ciphertext. |
| GET | `/platform/identity-providers` | Used the same response helper and exposed masked or raw ciphertext. | Uses the same indicator-only response; no ciphertext. |
| GET | `/agents/model-configs` | Already returned `has_credentials` and no key, but `api_base_url` was stored verbatim. | Keeps the configured indicator and no key; `api_base_url` is sanitised. |
| GET | `/agents/model-configs/{config_id}` | Same indicator-only behaviour with an unsanitised address. | Same indicator-only behaviour with a sanitised address. |
| GET | `/system-one/providers` | Already returned `has_api_key` and no key, but `base_url` was stored verbatim. | Keeps the configured indicator and no key; `base_url` is sanitised. |
| GET | `/notifications/channels` | Secret property values were returned as `null`, which is ambiguous between unset and configured. | Secret properties return a configured indicator and never a value; non-secret values are unchanged. |
| CLI | `python -m app.cli secrets-audit` | No equivalent existed. | New operator command: read-only protection and plaintext audit with counts and locations only. |
| CLI | `python -m app.cli secrets-backfill` | No equivalent existed. | New operator command: resumable, idempotent, dry-run-capable conversion of plaintext and legacy values. |
| CLI | `python -m app.cli secrets-rotate-kek` | No equivalent existed. | New operator command: external master-key rotation that re-wraps data keys only. |
| CLI | `python -m app.cli secrets-rotate-tenant` | No equivalent existed. | New operator command: per-tenant data-key rotation with batched re-encryption. |
| CLI | `python -m app.cli secrets-rotation-status` | No equivalent existed. | New read-only operator command: active/previous key generations, every wrapped data key, and recent rotation runs (no key material). |

**Explicitly unchanged endpoints:** internal MCP tool proxy, internal model-config resolution, internal agent identity token resolution and refresh, internal notification delivery, MCP tool-call paths, model invocation paths, and the MCP session create/delete routes. These continue to receive resolved material from Control Center and never return or accept a stored secret through a client-facing surface.

## Data Access Patterns

**Where encryption and decryption happen.** All cryptography lives in Control Center. The compatibility façade in `backend/app/core/credential_vault.py` is the only entry point used by other Control Center modules; it resolves scope, delegates to the envelope cipher, and never exposes the key manager. Agent Runtime and Communication Hub do not import the vault, key manager, or envelope cipher and receive no key, key fragment, data key, or stored envelope.

**Tenant context derivation.** For request-bound work, scope comes from the resolved request tenant via `scope_for_session`. For internal CH/AR-to-CC calls, the tenant comes from the signed internal tenant header set and is resolved before the vault is used. For rows with no tenant assignment — pre-adoption and tenancy-disabled data — scope resolves explicitly to the platform data key, never to another tenant's key. A missing scope for an envelope-protected location is a hard error, not a default.

**Read-time upgrade versus batch backfill.** Reads detect the legacy single-key format and plaintext OAuth blob fields, return plaintext to the caller, and re-protect on the next safe write or in the same transaction where the code path already persists. The batch backfill command performs the same conversion at scale with a cursor and dry-run classification, so large deployments do not depend on organic traffic to finish conversion. Both paths must tolerate a mixed estate.

**Transaction boundaries.** Writes encrypt before the row is flushed and store only the envelope. Upgrade-on-read persists within the caller's transaction where it is already writing; otherwise it records the row for the backfill. The backfill commits per batch and persists its cursor with the batch, so an interruption resumes without duplicate work. Rotation likewise commits per batch and retires the previous generation only after every row is confirmed converted.

**Why no key reaches Agent Runtime or Communication Hub.** The key manager and key store are Control Center modules that load the external key from Control Center configuration. CH and AR never run this code and never receive a key over an internal API; they receive only short-lived resolved call material or opaque results. A structural test enforces the import boundary.

## Configuration

Only names and defaults are listed; no values are prescribed here.

| Variable | Purpose | Default and precedence |
|---|---|---|
| `ENVIRONMENT` | Selects the production safety rule for key validation. | Existing setting; environment variable takes precedence over defaults. |
| `CREDENTIAL_VAULT_KEY` | The operator-held external master key. | Required in production with no placeholder; development retains a warning path. Environment variable overrides any file or default. |
| `CREDENTIAL_VAULT_KEY_ID` | Identifier of the active master-key generation recorded in envelopes and key rows. | Defaults to a single primary identifier; environment variable wins. |
| `CREDENTIAL_VAULT_KEY_PREVIOUS` | Optional previous master key used only to unwrap and re-wrap data keys during rotation. | Unset by default; environment variable wins. |
| `CREDENTIAL_VAULT_KEY_PREVIOUS_ID` | Identifier of the previous master-key generation; must match `tenant_data_keys.external_key_generation` so stored data keys can be unwrapped during rotation. | Unset by default (falls back to `<key_id>-previous`); environment variable wins. |
| `SECRET_ROTATION_BATCH_SIZE` | Optional batch size for re-encryption and re-wrap work. | Defaults to a conservative fixed number; environment variable wins. |
| `SECRET_BACKFILL_BATCH_SIZE` | Optional batch size for legacy conversion. | Defaults to a conservative fixed number; environment variable wins. |

**Production safety rule.** When `ENVIRONMENT` selects production, startup is refused if `CREDENTIAL_VAULT_KEY` is absent, matches a known placeholder, or is below the required strength. Non-production environments emit an explicit warning for the same conditions. Configuration follows the existing precedence: environment variables override file values, which override built-in defaults.

## Error Handling & Failure Semantics

- **Decrypt failure** (master key unavailable, unknown generation, unreadable wrapped data key) fails closed with a typed protection error. The tenant is named in operational logs, no plaintext is returned, and there is no fallback to an unprotected form.
- **Wrong tenant, location, or record** fails AAD verification before any plaintext is produced. The attempt is a typed binding error, recorded as a security event, and never retried against another tenant's key.
- **Corrupt or truncated ciphertext** raises a typed corruption error. The audit reports the affected location as unreadable; the row is not silently rewritten or blanked.
- **Missing or unsafe key at startup** aborts production boot with an actionable message naming the configuration variable; non-production starts with an explicit warning. Secrets are never served unprotected to compensate.
- **Rotation in progress** reads continue against whichever generation an envelope carries. The previous key and data-key generation are retained until conversion completes, and an interrupted run resumes from its cursor.
- **User-facing behaviour:** a genuine credential failure (revoked, expired, withdrawn authorisation) keeps its existing re-authentication guidance. A protection failure surfaces as a protected-data error, not as a normal credential error and not as a transient retry.
- **Must never happen:** plaintext fallback, fallback to another tenant's key, a blanked credential when a form is saved without re-entering it, or any secret, key, or key fragment in a response, log, error message, audit record, trace, or export.

## Rollout Strategy

1. **Additive schema first.** Apply the migration that adds the key tables and the protected MCP secret columns. Old code ignores them and keeps serving.
2. **Provision the external key.** Set the master key and key identifier in Control Center configuration; validate with a dry-run audit before enabling writes.
3. **Seed keys.** Create the platform-scope data key and one active data key per tenant; the helper is idempotent and safe to rerun.
4. **Deploy dual-read code.** Ship the façade, envelope cipher, and all secret-site adoption. The code reads legacy and envelope values and writes envelopes for new or updated secrets.
5. **Backfill progressively.** Run the dry-run audit, then the resumable backfill in batches during normal operation. Confirm zero plaintext-suspect and zero legacy values before proceeding.
6. **Enforce startup strictness.** Enable the production refusal rule once the key is provisioned and the estate is converted.
7. **Exercise rotation.** Run a master-key re-wrap drill and a single-tenant data-key rotation to prove zero-downtime and resumability before relying on them in an incident.

**Point of no return.** After backfill and first writes under envelopes, a pre-change build can no longer read newly protected values. Record this point with operations before enabling strict startup. Old code and legacy compatibility may be retired one release after the audit reports a fully protected estate; until then, dual-read remains in place. Rolling back past the point of no return requires restoring the pre-change database and external key state, so the rollback cost is agreed in advance.

## Code Reference Map

New files are marked `(new)`; every other path in this table was verified to exist in the workspace.

| Symbol | Type | Description | File |
|---|---|---|---|
| `CredentialVault` | class | Compatibility façade over the envelope cipher; preserves the existing encrypt/decrypt interface, adding optional scope/context (transitional unscoped legacy path until Phase 3). | `backend/app/core/credential_vault.py` |
| `get_vault` | function | Existing singleton accessor retained so every consumer keeps its call site. | `backend/app/core/credential_vault.py` |
| `Settings` | class | Holds configuration including the external key and identifiers. | `backend/app/core/config.py` |
| `validate_vault_key` | method | Existing length-only validator replaced by the startup safety rule. | `backend/app/core/config.py` |
| `log_config_sources` | method | Logs resolved configuration sources without values. | `backend/app/core/config.py` |
| `create_app` | function | Application factory that runs the startup sequence. | `backend/app/main.py` |
| `startup_event` | function | Startup hook where key validation runs before serving traffic. | `backend/app/main.py` |
| `SecretRegistry` | class (new) | Canonical enumeration of every secret-bearing location. | `backend/app/core/secret_registry.py` (new) |
| `SecretLocation` | class (new) | Typed record of table, column, model, protection class, and AAD location key. | `backend/app/core/secret_registry.py` (new) |
| `SECRET_LOCATIONS` | constant (new) | The complete registry consumed by audit, backfill, and rotation. | `backend/app/core/secret_registry.py` (new) |
| `SecretProtectionClass` | enum (new) | Protection class: reversibly envelope-protected or one-way hashed. | `backend/app/core/secret_registry.py` (new) |
| `SecretScopeOwner` | enum (new) | How a location resolves its tenant/platform protection scope (`tenant`, `platform`, `via_parent`). | `backend/app/core/secret_registry.py` (new) |
| `EnvelopeCipher` | class (new) | Defines the versioned envelope and performs AAD-bound encrypt/decrypt. | `backend/app/core/secret_envelope.py` (new) |
| `CiphertextEnvelope` | class (new) | Serialisable envelope carrying version, scope, key generations, nonce, and ciphertext. | `backend/app/core/secret_envelope.py` (new) |
| `SecretContext` | class (new) | AAD tuple: tenant/platform scope, table, column, and record identifier. | `backend/app/core/secret_envelope.py` (new) |
| `ProtectionKeyManager` | class (new) | Loads and holds the external master key; wraps and unwraps data keys. | `backend/app/core/key_management.py` (new) |
| `TenantKeyStore` | class (new) | Reads, unwraps, and caches the active data key per scope. | `backend/app/core/key_management.py` (new) |
| `ensure_active_key` | method (new) | Returns the active data key plus whether this call created it (idempotent, race-safe). | `backend/app/core/key_management.py` |
| `seed_tenant_data_keys` | function (new) | Idempotently ensures the platform-scope key and one active data key per tenant; reports created vs skipped scopes only. | `backend/app/core/key_management.py` |
| `DataKeySeedingResult` | class (new) | Scope-token-only summary of a seeding run (no key material). | `backend/app/core/key_management.py` |
| `SecretEnvelopeService` | class (new) | Scope-aware encrypt/decrypt combining the key store and the envelope cipher. | `backend/app/core/key_management.py` (new) |
| `LoadedDataKey` | class (new) | An unwrapped data key with its scope/version/generation metadata. | `backend/app/core/key_management.py` (new) |
| `UNSCOPED_SECRET_CONTEXT` | constant (new) | Platform-scope context used by the transitional unscoped façade path. | `backend/app/core/credential_vault.py` |
| `SecretProtectionError` | class (new) | Base typed error for protection failures. | `backend/app/core/secret_envelope.py` (new) |
| `SecretBindingError` | class (new) | Raised when AAD binding verification fails. | `backend/app/core/secret_envelope.py` (new) |
| `SecretCorruptionError` | class (new) | Raised when an envelope is corrupt or truncated. | `backend/app/core/secret_envelope.py` (new) |
| `SecretKeyUnavailableError` | class (new) | Raised when the master key or data key cannot be obtained. | `backend/app/core/secret_envelope.py` (new) |
| `SecretLegacyFormatError` | class (new) | Raised when a value is not an envelope (legacy or plaintext). | `backend/app/core/secret_envelope.py` (new) |
| `CredentialVaultKeyStrength` | enum (new) | Safety classification (`missing`/`placeholder`/`weak`/`safe`) of the configured master key. | `backend/app/core/config.py` |
| `credential_vault_key_strength` | property (new) | Classifies the configured master key for Phase 7 startup validation. | `backend/app/core/config.py` |
| `classify_credential_vault_key` | function (new) | Pure, value-free classifier used by the property and the startup validator. | `backend/app/core/config.py` |
| `validate_secret_protection_config` | function (new) | Enforces production refusal and non-production warning; never exits the process. | `backend/app/core/startup_validation.py` (new) |
| `SecretProtectionConfigError` | class (new) | Typed production-refusal error carrying the variable, classification, and environment (never the key). | `backend/app/core/startup_validation.py` (new) |
| `_validate_secret_protection_config_once` | function (new) | Idempotent startup hook called first by `create_app()` and `startup_event`. | `backend/app/main.py` |
| `sanitize_base_url` | function (new) | Rejects or strips credentials embedded in a base address (default reject). | `backend/app/core/url_sanitizer.py` (new) |
| `reject_or_strip_embedded_credentials` | function (new) | Detects userinfo and credential-bearing query params; reject or strip with warnings. | `backend/app/core/url_sanitizer.py` (new) |
| `strip_embedded_credentials` | function (new) | Strip-mode helper for migration/backfill. | `backend/app/core/url_sanitizer.py` (new) |
| `UnsafeURLError` | class (new) | Structured validation error for a credential-bearing base address. | `backend/app/core/url_sanitizer.py` (new) |
| `SanitizedURL` | class (new) | Result of a strip-mode sanitisation (URL + warnings, never the credential). | `backend/app/core/url_sanitizer.py` (new) |
| `build_secret_context` | function (new) | Builds the AAD `SecretContext` for a registered `table.column` bound to `(tenant/platform, record id)`. | `backend/app/core/secret_registry.py` |
| `configured_indicator` | function (new) | Produces the configured/not-configured indicator used by credential responses. | `backend/app/core/api_masking.py` (new) |
| `strip_secret_keys` | function (new) | Deep-copies a mapping/list without secret, credential, or ciphertext keys before serialisation. | `backend/app/core/api_masking.py` (new) |
| `is_secret_key` | function (new) | Classifies a dict key as credential-shaped (used by masking and redaction). | `backend/app/core/api_masking.py` (new) |
| `redact_text` | function (new) | Removes envelopes, wrapped keys, credential key/value pairs, and bearer tokens from a string while keeping operational context. | `backend/app/core/log_redaction.py` (new) |
| `redact_secrets` | function (new) | Removes secret, key, and ciphertext material from text and structures. | `backend/app/core/log_redaction.py` (new) |
| `SecretRedactionFilter` | class (new) | Logging filter that applies redaction to every record. | `backend/app/core/log_redaction.py` (new) |
| `attach_redaction_filter` | function (new) | Attaches the redaction filter to a logger/handlers (idempotent). | `backend/app/core/log_redaction.py` (new) |
| `ProtectionAudit` | class (new) | Classifies locations and emits value-free counts and findings. | `backend/app/services/security/protection_audit.py` (new) |
| `ProtectionAuditReport` | class (new) | Value-free verification report (`ok`/`verdict`, per-location counts, address findings, JSON summary). | `backend/app/services/security/protection_audit.py` (new) |
| `classify_value` | function (new) | Classifies one stored value as envelope/legacy/plaintext_suspect/unreadable/empty. | `backend/app/services/security/protection_audit.py` (new) |
| `BackfillService` | class (new) | Resumable, idempotent, dry-run-capable plaintext and legacy conversion. | `backend/app/services/security/backfill_service.py` (new) |
| `run_backfill` | function (new) | CLI/test entry point for the resumable backfill engine. | `backend/app/services/security/backfill_service.py` (new) |
| `reprotect_value` | function (new) | Re-seals a legacy or differently-scoped envelope value under a target context. | `backend/app/services/security/backfill_service.py` (new) |
| `reprotect_tenant_secrets` | function (new) | Re-protects a tenant's adopted secret rows (idempotent; never aborts adoption on a single failure). | `backend/app/services/security/backfill_service.py` (new) |
| `PROGRESS_SETTING_KEY` | constant (new) | `platform_settings` key holding the resumable backfill cursor/counts. | `backend/app/services/security/backfill_service.py` (new) |
| `RotationService` | class (new) | Master-key re-wrap and per-tenant data-key re-encryption. | `backend/app/services/security/rotation_service.py` (new) |
| `rotate_master_key` | method (new) | Re-wraps every wrapped data key from the previous to the active master key; idempotent, dry-run capable, resumable. | `backend/app/services/security/rotation_service.py` (new) |
| `rotate_tenant_data_key` | method (new) | Creates a new scope data-key generation and re-encrypts its envelopes in resumable batches; retires the previous version last. | `backend/app/services/security/rotation_service.py` (new) |
| `get_rotation_status` | function (new) | Read-only key generations and rotation-run progress (no key material). | `backend/app/services/security/rotation_service.py` (new) |
| `resolve_scope_reference` | function (new) | Resolves a CLI `--tenant` slug/id (or `platform`) to a protection scope. | `backend/app/services/security/rotation_service.py` (new) |
| `RotationRunResult` | class (new) | Value-free summary of one rotation run (scope, versions, counts, cursor, status). | `backend/app/services/security/rotation_service.py` (new) |
| `RotationError` / `RotationInProgressError` / `RotationPreconditionError` | classes (new) | Typed operator-facing rotation failures (one-running-run rule, missing previous key, no resumable run). | `backend/app/services/security/rotation_service.py` (new) |
| `begin_rotation` | method (new) | Key-store hook: create the next active data-key version and mark the previous one `rotating`. | `backend/app/core/key_management.py` |
| `retire_version` | method (new) | Key-store hook: mark a superseded data-key version `retired` after conversion completes. | `backend/app/core/key_management.py` |
| `secret_rotation` | enum value (new) | `TenantAuditEventType` value recording rotation runs (tenant-scoped or platform-level, counts only). | `backend/app/db/models/tenant_audit_event.py` |
| `TenantDataKey` | class (new) | Per-tenant and platform-scope wrapped data key with lifecycle and generations. | `backend/app/db/models/tenant_data_key.py` (new) |
| `KeyRotationRun` | class (new) | Rotation-run progress, counts, cursor, and status. | `backend/app/db/models/key_rotation_run.py` (new) |
| `_run_secrets_audit` | function (new) | CLI handler for the read-only protection audit. | `backend/app/cli.py` |
| `_run_secrets_backfill` | function (new) | CLI handler for resumable legacy and plaintext conversion. | `backend/app/cli.py` |
| `_run_secrets_rotate_kek` | function (new) | CLI handler for external master-key rotation. | `backend/app/cli.py` |
| `_run_secrets_rotate_tenant` | function (new) | CLI handler for per-tenant data-key rotation. | `backend/app/cli.py` |
| `_run_secrets_rotation_status` | function (new) | Read-only CLI handler for key generations and rotation-run progress. | `backend/app/cli.py` |
| `_build_parser` | function | CLI parser extended with the new operator sub-commands. | `backend/app/cli.py` |
| `main` | function | CLI entry point dispatching the new sub-commands. | `backend/app/cli.py` |
| `McpServer` | class | MCP server model; OAuth blob loses the plaintext secret and gains a protected secret column. | `backend/app/db/models/mcp_hub.py` |
| `McpSession` | class | MCP session model; OAuth metadata loses the secret and gains a protected secret column. | `backend/app/db/models/mcp_hub.py` |
| `ModelConfig` | class | Model provider model; encrypted API key becomes an envelope. | `backend/app/db/models/agents.py` |
| `AgentIdentity` | class | Agent identity model; token columns become envelopes in place. | `backend/app/db/models/agents.py` |
| `SystemOneProviderConfig` | class | Decision provider model; encrypted API key becomes an envelope. | `backend/app/db/models/system_one_provider_config.py` |
| `IdentityProviderConfig` | class | Identity provider model; client secret becomes an envelope. | `backend/app/db/models/identity_provider_config.py` |
| `ChannelProperty` | class | Notification channel property model; value becomes an envelope. | `backend/app/db/models/notifications.py` |
| `Tenant` | class | Tenant model; gains data-key and rotation-run relationships. | `backend/app/db/models/tenant.py` |
| `PlatformUser` | class | Password credential remains one-way hashed and unchanged. | `backend/app/db/models/platform_user.py` |
| `AgentApiKey` | class | Key hash remains one-way and unchanged. | `backend/app/db/models/agent_api_key.py` |
| `AgentClient` | class | Client key hash remains one-way and unchanged. | `backend/app/db/models/agent_client.py` |
| `TenantInvitation` | class | Invitation token hash remains one-way and unchanged. | `backend/app/db/models/tenant_invitation.py` |
| `scope_for_session` | function | Resolves the tenant scope for a database session used by the façade. | `backend/app/db/tenant_scoping.py` |
| `McpProxyEngine` | class | MCP proxy engine that decrypts session credentials at call time. | `backend/app/services/mcp/proxy.py` |
| `_build_auth_headers` | method | Async; builds outbound auth headers from session credentials decrypted through the tenant-bound façade (legacy values still readable). | `backend/app/services/mcp/proxy.py` |
| `ToolSyncService` | class | Tool sync that decrypts session credentials to list tools. | `backend/app/services/mcp/tool_sync.py` |
| `OAuthRefreshService` | class | Refreshes MCP session OAuth tokens. | `backend/app/services/mcp/oauth_refresh.py` |
| `refresh_access_token` | method | Decrypts token material and the protected client secret (upgrading a legacy metadata value in the same transaction), then refreshes. | `backend/app/services/mcp/oauth_refresh.py` |
| `test_mcp_session_connection` | function | Connection test that decrypts session credentials. | `backend/app/services/mcp_session_test.py` |
| `handle_oauth_callback` | function | OAuth callback that stores the client secret in the protected session column and only non-secret metadata in the blob (in-place re-auth). | `backend/app/services/mcp_oauth_service.py` |
| `initiate_oauth_flow` | function | Builds the authorization URL and reads server OAuth configuration. | `backend/app/services/mcp_oauth_service.py` |
| `fetch_oauth_metadata` | function | Fetches OAuth discovery metadata. | `backend/app/services/mcp_oauth_service.py` |
| `discover_oauth_config` | function | Auto-discovers OAuth configuration from the base address. | `backend/app/services/mcp_oauth_service.py` |
| `ModelConfigService` | class | Model provider configuration CRUD with credential encryption. | `backend/app/services/agents/model_config_service.py` |
| `create_model_config` | method | Encrypts the provider API key on create. | `backend/app/services/agents/model_config_service.py` |
| `update_model_config` | method | Re-encrypts the provider API key on update. | `backend/app/services/agents/model_config_service.py` |
| `list_models_for_config` | method | Decrypts the provider API key to list models. | `backend/app/services/agents/model_config_service.py` |
| `AgentIdentityService` | class | Agent identity OAuth and token lifecycle. | `backend/app/services/agents/identity_service.py` |
| `complete_oauth_flow` | method | Encrypts access and refresh tokens after OAuth completion. | `backend/app/services/agents/identity_service.py` |
| `create_identity_from_oauth` | method | Creates an identity and encrypts its token pair. | `backend/app/services/agents/identity_service.py` |
| `refresh_token` | method | Decrypts the refresh token and writes a fresh encrypted pair. | `backend/app/services/agents/identity_service.py` |
| `TokenRefreshService` | class | Background agent identity token refresh. | `backend/app/services/agents/token_refresh_service.py` |
| `_resolve_agent_refresh_config` | function | Resolves the agent provider config and decrypts its client secret. | `backend/app/services/agents/token_refresh_service.py` |
| `ModelBindingLayer` | class | Resolves model configs and decrypts provider API keys at call time. | `backend/app/services/agents/model_binding.py` |
| `_resolve_api_key` | method | Async; decrypts the provider API key through the scoped façade using the caller's DB session (Control Center only). | `backend/app/services/agents/model_binding.py` |
| `build_completion_context` | method | Async; builds the `{provider_type, api_base_url, api_key}` dispatch dict with the key decrypted through the scoped façade. | `backend/app/services/agents/model_binding.py` |
| `_get_agent_identity_jwt` | method | Retrieves and decrypts an agent identity JWT in the runtime executor (Control Center only; Agent Runtime never decrypts). | `backend/app/services/agents/runtime_executor.py` |
| `_reason` | method | Runtime reasoning path that decrypts the model provider API key. | `backend/app/services/agents/runtime_executor.py` |
| `SystemOneProviderConfigService` | class | Decision provider configuration CRUD and connection tests. | `backend/app/services/system_one/provider_config_service.py` |
| `create` | method | Encrypts the decision provider API key on create. | `backend/app/services/system_one/provider_config_service.py` |
| `update` | method | Re-encrypts the decision provider API key on update. | `backend/app/services/system_one/provider_config_service.py` |
| `get_active_provider` | method | Resolves the active provider and decrypts its key. | `backend/app/services/system_one/provider_config_service.py` |
| `get_active_provider_by_config` | method | Decrypts the stored key (via the scoped façade) for an already-resolved decision provider config at call time. | `backend/app/services/system_one/provider_config_service.py` |
| `to_read` | method | Builds the key-free decision provider response. | `backend/app/services/system_one/provider_config_service.py` |
| `OIDCConfigService` | class | Identity provider configuration and encryption helpers. | `backend/app/services/oidc_config_service.py` |
| `create_provider` | method | Encrypts the identity provider client secret on create. | `backend/app/services/oidc_config_service.py` |
| `update_provider` | method | Re-encrypts the identity provider client secret on update. | `backend/app/services/oidc_config_service.py` |
| `decrypt_secret` | method | Async; decrypts a stored identity provider client secret through the scoped façade bound to its record. | `backend/app/services/oidc_config_service.py` |
| `mask_secret` | method | Existing masking helper replaced by the configured indicator. | `backend/app/services/oidc_config_service.py` |
| `_decrypt_if_present` | function | Async; decrypts provider secrets for the registry through the scoped façade bound to each row. | `backend/app/services/oidc_provider_registry.py` |
| `refresh_oauth_token` | function | Decrypts an agent refresh token and refreshes it. | `backend/app/services/token_refresh.py` |
| `store_refreshed_token` | function | Encrypts and stores a refreshed token pair. | `backend/app/services/token_refresh.py` |
| `_resolve_agent_refresh_config` | function | Resolves the agent provider config and decrypts its client secret during refresh. | `backend/app/services/token_refresh.py` |
| `NotificationService` | class | Notification send path that uses the vault. | `backend/app/services/notifications/notification_service.py` |
| `NotificationDispatcher` | class | Delivery path that decrypts channel properties. | `backend/app/services/notifications/dispatcher.py` |
| `NotificationRepository` | class | Persists channel properties with encryption. | `backend/app/services/notifications/repository.py` |
| `set_channel_property` | method | Stores an encrypted channel property value (caller may pre-assign the row id for AAD binding). | `backend/app/services/notifications/repository.py` |
| `_load_decrypted_properties` | method (new) | Async; decrypts a channel's property values at delivery time through the scoped façade. | `backend/app/services/notifications/notification_service.py` |
| `resolve_permissions` | function | Resolves permissions and decrypts the agent access token. | `backend/app/services/permission_resolution.py` |
| `resolve_permissions_from_api_key` | function | Resolves permissions from an API key and decrypts the access token. | `backend/app/services/permission_resolution.py` |
| `resolve_identity_token` | function | Resolves and decrypts an identity access token for an API key. | `backend/app/services/api_key_service.py` |
| `get_ca_certificate` | function | Loads the CA, including a vault-encrypted key from configuration. | `backend/app/services/certificate_authority.py` |
| `list_mcp_servers` | function | Lists MCP servers; currently returns the whole OAuth blob. | `backend/app/api/v1/mcp_hub.py` |
| `get_mcp_server` | function | Reads one MCP server; currently returns the whole OAuth blob. | `backend/app/api/v1/mcp_hub.py` |
| `update_mcp_server` | function | Updates an MCP server and currently accepts/echoes the OAuth blob. | `backend/app/api/v1/mcp_hub.py` |
| `create_mcp_session` | function | Encrypts session credentials on create. | `backend/app/api/v1/mcp_hub.py` |
| `update_mcp_session` | function | Re-encrypts session credentials on update. | `backend/app/api/v1/mcp_hub.py` |
| `get_oauth_authorization_url` | function | Starts the MCP OAuth flow with optional manual credentials. | `backend/app/api/v1/mcp_hub.py` |
| `test_mcp_tool` | function | Tests a tool call and decrypts the passthrough agent token. | `backend/app/api/v1/mcp_hub.py` |
| `_enrich_channel_with_values` | function (new) | Async; builds channel responses, decrypting non-secret property values through the scoped façade. | `backend/app/api/v1/notifications.py` |
| `create_channel` | function | Encrypts channel property values through the scoped façade bound to the property row. | `backend/app/api/v1/notifications.py` |
| `update_channel` | function | Re-encrypts channel property values through the scoped façade. | `backend/app/api/v1/notifications.py` |
| `proxy_mcp_tool` | function | Internal proxy that decrypts a passthrough agent token. | `backend/app/api/v1/internal/mcp_proxy.py` |
| `_build_create` | function | Internal management tool that encrypts a provider API key. | `backend/app/api/v1/internal/management_tools.py` |
| `_apply_update` | function | Internal management tool that re-encrypts a provider API key. | `backend/app/api/v1/internal/management_tools.py` |
| `get_model_config` | function | Internal model config resolution that decrypts the API key. | `backend/app/api/v1/internal/agent_data.py` |
| `get_mcp_session_for_tool_routing` | function | Internal routing that decrypts session credentials. | `backend/app/api/v1/internal/agent_data.py` |
| `_get_agent_identity_jwt` | function | Internal helper that decrypts an agent identity JWT. | `backend/app/api/v1/internal/agent_data.py` |
| `_config_to_response` | function | Builds the identity provider response; currently emits masked or raw ciphertext. | `backend/app/api/v1/system_config.py` |
| `list_identity_providers` | function | Lists identity providers with masked ciphertext. | `backend/app/api/v1/system_config.py` |
| `get_identity_provider` | function | Reads one identity provider and currently returns raw ciphertext. | `backend/app/api/v1/system_config.py` |
| `list_platform_identity_providers` | function | Platform identity provider list reusing the shared response helper. | `backend/app/api/v1/platform/identity_providers.py` |
| `get_platform_identity_provider` | function | Platform identity provider detail reusing the shared response helper. | `backend/app/api/v1/platform/identity_providers.py` |
| `TenantAdoptionService` | class | Tenant creation and legacy row adoption. | `backend/app/services/tenancy/tenant_adoption_service.py` |
| `adopt_system_tenant` | method | Adopts legacy rows; must re-protect adopted secrets for the new owner. | `backend/app/services/tenancy/tenant_adoption_service.py` |
| `McpServerRead` | class | MCP server response schema; must expose non-secret OAuth parameters and an indicator. | `backend/app/schemas/mcp_hub.py` |
| `McpServerRead.from_model` | classmethod (new) | Builds the response-safe server model: strips a legacy blob secret, derives `has_oauth_client_secret`. | `backend/app/schemas/mcp_hub.py` |
| `McpServerUpdate` | class | MCP server update schema; accepts a write-only OAuth secret (`oauth_client_secret`). | `backend/app/schemas/mcp_hub.py` |
| `encrypt_session_credentials` | function (new) | Encrypts a session credential payload bound to `(server tenant, mcp_sessions.encrypted_credentials, session id)`. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `decrypt_session_credentials` | function (new) | Decrypts an envelope or a legacy single-key session credential payload. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `protect_session_oauth_client_secret` | function (new) | Encrypts a session's confidential OAuth client secret into its protected column. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `resolve_session_oauth_client_secret` | function (new) | Reads the protected session secret, falling back to (and optionally upgrading/stripping) a legacy metadata value. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `protect_server_oauth_client_secret` | function (new) | Encrypts a server's confidential OAuth client secret bound to the server row/tenant. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `resolve_server_oauth_client_secret` | function (new) | Reads the protected server secret with a read-only legacy `oauth_config` fallback. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `strip_client_secret` | function (new) | Returns an OAuth blob copy without the confidential secret key. | `backend/app/services/mcp/oauth_secret.py` (new) |
| `McpSessionRead` | class | MCP session response schema; already excludes credentials and metadata. | `backend/app/schemas/mcp_hub.py` |
| `McpSessionUpdate` | class | MCP session update schema; omission preserves credentials. | `backend/app/schemas/mcp_hub.py` |
| `IdentityProviderConfigResponse` | class | Identity provider response schema; replaces ciphertext with a configured indicator. | `backend/app/schemas/system_config.py` |
| `ModelConfigRead` | class | Model provider response schema; already indicator-only. | `backend/app/schemas/agents.py` |
| `SystemOneProviderRead` | class | Decision provider response schema; already indicator-only. | `backend/app/schemas/system_one.py` |
| `_validate_base_url` | function | Decision provider base-address validator extended to reject embedded credentials. | `backend/app/schemas/system_one.py` |
| `_validate_optional_base_url` | function (new) | Model provider base-address validator that rejects embedded credentials. | `backend/app/schemas/agents.py` |
| `_validate_server_base_url` | function (new) | MCP server base-address validator that rejects embedded credentials. | `backend/app/schemas/mcp_hub.py` |
| `ChannelPropertyRead` | class | Channel property response schema; secret values become indicators. | `backend/app/schemas/notifications.py` |
| `OAuthInitiateRequest` | class | OAuth initiation request schema with the write-only client secret. | `backend/app/schemas/mcp_oauth.py` |
| `test_secret_registry.py` | test module (new) | Registry completeness, schema consistency, and unregistered-secret guard tests. | `backend/tests/core/test_secret_registry.py` (new) |
| `test_secret_envelope.py` | test module (new) | Envelope round-trip, tamper, binding failures, key store/service, legacy read, and façade tests. | `backend/tests/core/test_secret_envelope.py` (new) |
| `test_startup_key_validation.py` | test module (new) | Production refusal and development warning tests (missing/placeholder/weak/valid, value-free messages). | `backend/tests/unit/test_startup_key_validation.py` (new) |
| `test_secret_rotation.py` | test module (new) | Master-key re-wrap correctness/idempotency, tenant rotation with zero-downtime reads, cursor resume, one-running-run rejection, failure attribution. | `backend/tests/services/test_secret_rotation.py` (new) |
| `test_secret_backfill.py` | test module (new) | Resumable, idempotent, dry-run backfill tests (dry-run, rerun no-op, cursor resume, tenant derivation, OAuth move-and-clear). | `backend/tests/services/test_secret_backfill.py` (new) |
| `test_secret_audit.py` | test module (new) | Audit classification, hashed assertions, OAuth-blob flags, address findings, value-free report. | `backend/tests/services/test_secret_audit.py` (new) |
| `test_api_masking.py` | test module (new) | Configured indicator, secret-key classification, nested strip, combined indicator helper. | `backend/tests/core/test_api_masking.py` (new) |
| `test_log_redaction.py` | test module (new) | Redaction of envelopes/key-values/bearer text, filter behaviour, and decrypt-failure/audit leak tests. | `backend/tests/core/test_log_redaction.py` (new) |
| `test_tenant_secret_reprotection.py` | test module (new) | Adoption re-protection: platform→tenant scope conversion, idempotency, adoption integration. | `backend/tests/services/test_tenant_secret_reprotection.py` (new) |
| `test_credential_response_indicators.py` | test module (new) | Indicator-only responses for MCP server, identity provider, model config, decision provider, notification property. | `backend/tests/services/test_credential_response_indicators.py` (new) |
| `test_tenant_secret_boundary.py` | test module (new) | Cross-tenant, cross-record, and cross-field reuse tests. | `backend/tests/security/test_tenant_secret_boundary.py` (new) |
| `test_credential_vault.py` | test module | Existing vault tests extended for the façade and legacy read. | `backend/tests/unit/test_credential_vault.py` |
| `test_mcp_oauth_secret.py` | test module (new) | Session/server OAuth secret move-and-clear, legacy blob fallback, and legacy-ciphertext read tests. | `backend/tests/services/test_mcp_oauth_secret.py` (new) |
| `test_tenant_data_key_seeding.py` | test module (new) | Idempotent platform/tenant data-key seeding (created vs skipped, wrapped-only). | `backend/tests/core/test_tenant_data_key_seeding.py` (new) |
| `test_tenant_secret_encryption_schema.py` | test module (new) | Real-Postgres schema invariants for migration `ee6af96ab191` (tables, partial unique indexes, FKs, protected columns, one-active-key). | `backend/tests/db/test_tenant_secret_encryption_schema.py` (new) |
| `test_url_sanitizer.py` | test module (new) | URL sanitiser reject/strip, userinfo and query-credential detection, ordinary URL preservation. | `backend/tests/core/test_url_sanitizer.py` (new) |
| `test_secret_site_adoption.py` | test module (new) | Legacy-read + envelope-upgrade coverage for model, decision, notification, and agent-identity sites. | `backend/tests/core/test_secret_site_adoption.py` (new) |
| `test_secret_no_plaintext_db.py` | test module (new) | Real-PostgreSQL direct-column sentinel proof for every adopted write path (model, decision, IdP, agent identity, MCP session/OAuth, notification property). | `backend/tests/db/test_secret_no_plaintext_db.py` (new) |
| `test_tenant_secret_boundary.py` | test module (new) | Cross-tenant, cross-record, cross-column/table reuse, platform-scope separation, and adoption re-protection on persisted rows. | `backend/tests/security/test_tenant_secret_boundary.py` (new) |
| `test_service_segregation_structure.py` | test module | Structural AST scan proving Agent Runtime and Communication Hub import no vault/key manager/envelope cipher/secret registry/rotation/backfill module and never read `CREDENTIAL_VAULT_KEY`. | `backend/tests/test_service_segregation_structure.py` |
