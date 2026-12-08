# Module: security — Secret Protection

> Part of the [technology documentation](../../README.md).

## Overview

The security module owns **secret protection at rest** inside Control Center. Every reversible secret the platform stores — MCP server/session OAuth client secrets and credentials, model-provider API keys, decision-provider API keys, identity-provider client secrets, agent identity tokens, notification channel properties, and the CA private key — is protected with AES-256-GCM **envelope encryption** bound to its owning tenant (or the platform scope) and to the exact table/column/record that holds it.

Control Center is the only service that runs this code and the only service that opens the database. Agent Runtime and Communication Hub are structural non-participants: they import no vault, key manager, envelope cipher, registry, rotation, or backfill module and never read the master key. They receive only short-lived resolved call material.

The module is split into three focused pages:

| Page | Covers |
|------|--------|
| **[secret-protection.md](secret-protection.md)** | Secret registry, protection key manager, tenant key store, versioned envelope, AAD binding, compatibility façade, typed protection errors, startup key validation, URL sanitiser, API masking, log redaction, key tables, configuration, failure semantics |
| **[secret-lifecycle.md](secret-lifecycle.md)** | Protection audit, resumable backfill, external master-key re-wrap, per-tenant data-key rotation, operator CLI commands, rotation audit event, lifecycle models |
| **[secret-site-adoption.md](secret-site-adoption.md)** | Per-site adoption map: MCP proxy/session OAuth secrets, model binding, decision providers, identity providers, agent identity tokens, notifications, permission resolution, certificate authority, credential-response masking, schemas, adoption/boundary tests |

---

## Invariants

- **Control Center only.** Cryptography and key access exist only in CC. CH/AR receive no key, key fragment, data key, or stored envelope; a structural test enforces the import boundary.
- **Scope is mandatory.** Every protected value is bound through additional authenticated data (AAD) to `(tenant or platform scope, table, column, record id)`. Moving a value to another tenant, record, or field fails verification before any plaintext is produced. A missing scope is a hard error, never a default.
- **The master key is external.** The operator-held KEK comes from configuration and is never persisted, logged, or returned. Production startup refuses a missing, placeholder, or weak key.
- **Data keys are wrapped, never readable.** Per-tenant and platform-scope data keys are stored only wrapped by the KEK; the unwrapped key lives in process memory with a cache/invalidation hook.
- **One-way inputs stay one-way.** Passwords, API-key hashes, invitation-token hashes, and agent-client key hashes remain one-way hashed and are explicitly outside reversible protection.
- **No plaintext fallback, ever.** A protection failure surfaces as a protected-data error — never as a normal credential error, a transient retry, or an unprotected read.
- **Mixed estate is a normal state.** Values written under the legacy single global key remain readable and are upgraded to tenant-bound envelopes opportunistically on read or next write; batch backfill completes the conversion at scale.

---

## Cross-cutting Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `create_app` / `startup_event` | factory / coroutine | Application composition and startup hook where secret-protection validation runs before traffic is served | `backend/app/main.py` |
| `_validate_secret_protection_config_once` | function | Idempotent startup hook called first by the app factory and the startup event | `backend/app/main.py` |
| `scope_for_session` | function | Resolves the tenant scope for a database session used by the façade | `backend/app/db/tenant_scoping.py` |
| `secret_rotation` | audit enum value | `TenantAuditEventType` value recording rotation runs (counts only, tenant-scoped or platform-level) | `backend/app/db/models/tenant_audit_event.py` |
| `test_service_segregation_structure` | test module | AST scan proving AR/CH import no vault/key-manager/envelope/registry/rotation/backfill module and never read the master-key setting | `backend/tests/test_service_segregation_structure.py` |
