# Security — Secret Lifecycle (audit, backfill, rotation)

> Part of the [security hub](tech-spec.md) · [technology documentation](../../README.md).

## Overview

Secret lifecycle work is **operator-invoked** and Control Center-only. It converts the estate from plaintext/legacy values to envelope values, proves the result without revealing values, and rotates keys without moving data unnecessarily. No HTTP endpoint is exposed for these operations; they are CLI commands.

## Protection audit

The audit enumerates the registry and classifies every registered location as protected (envelope), legacy (old single-key format), plaintext-suspect, or one-way hashed. It also scans base addresses for embedded credentials. Output is value-free: counts, verdicts, and locations only.

## Backfill

The backfill engine converts plaintext and legacy values to scoped envelopes in resumable, idempotent batches with a dry-run classification. It persists its cursor and counts in platform settings, commits per batch, and tolerates a mixed estate. Adoption re-protection converts platform-scope secret rows to the new tenant's scope without aborting the adoption on a single failure.

## Rotation

Two independent shapes:

- **External master-key rotation** re-wraps only the stored data keys from the previous KEK to the active KEK — fast, no row re-encryption, idempotent, dry-run-capable and resumable.
- **Per-tenant data-key rotation** creates a new scope key generation and re-encrypts that scope's envelopes in resumable batches, retiring the previous version only after every row is confirmed converted.

Reads continue against whichever generation an envelope carries. One running rotation at a time is enforced; a missing previous key or no resumable run is a typed precondition failure. Progress and generations are readable without exposing key material.

## Operator commands

| Command | Purpose |
|---|---|
| `python -m app.cli secrets-audit` | Read-only protection and plaintext audit (counts and locations only) |
| `python -m app.cli secrets-backfill` | Resumable, idempotent, dry-run-capable conversion of plaintext/legacy values |
| `python -m app.cli secrets-rotate-kek` | External master-key rotation (re-wraps data keys only) |
| `python -m app.cli secrets-rotate-tenant` | Per-tenant data-key rotation with batched re-encryption |
| `python -m app.cli secrets-rotation-status` | Read-only key generations and rotation-run progress |

## Rollout order

Additive schema first, then provision the external key, seed platform/tenant data keys, deploy dual-read code, backfill progressively, enable production startup strictness, and finally exercise both rotation shapes. The **point of no return** is the first envelope write: a pre-change build can no longer read newly protected values, so rollback past it requires restoring the pre-change database and external key state.

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `ProtectionAudit` | class | Classifies locations and emits value-free counts and findings | `backend/app/services/security/protection_audit.py` |
| `ProtectionAuditReport` | class | Value-free verification report (`ok`/verdict, per-location counts, address findings) | `backend/app/services/security/protection_audit.py` |
| `classify_value` | function | Classifies one stored value as envelope/legacy/plaintext-suspect/unreadable/empty | `backend/app/services/security/protection_audit.py` |
| `BackfillService` | class | Resumable, idempotent, dry-run-capable plaintext and legacy conversion | `backend/app/services/security/backfill_service.py` |
| `run_backfill` | function | CLI/test entry point for the resumable backfill engine | `backend/app/services/security/backfill_service.py` |
| `reprotect_value` | function | Re-seals a legacy or differently-scoped envelope under a target context | `backend/app/services/security/backfill_service.py` |
| `reprotect_tenant_secrets` | function | Re-protects a tenant's adopted secret rows (idempotent) | `backend/app/services/security/backfill_service.py` |
| `PROGRESS_SETTING_KEY` | constant | Platform-settings key holding the resumable backfill cursor and counts | `backend/app/services/security/backfill_service.py` |
| `RotationService` | class | Master-key re-wrap and per-tenant data-key re-encryption | `backend/app/services/security/rotation_service.py` |
| `rotate_master_key` | method | Re-wraps every wrapped data key from previous to active KEK (idempotent, dry-run, resumable) | `backend/app/services/security/rotation_service.py` |
| `rotate_tenant_data_key` | method | Creates a new scope key generation and re-encrypts its envelopes in resumable batches | `backend/app/services/security/rotation_service.py` |
| `get_rotation_status` | function | Read-only key generations and rotation-run progress (no key material) | `backend/app/services/security/rotation_service.py` |
| `resolve_scope_reference` | function | Resolves a CLI `--tenant` slug/id (or `platform`) to a protection scope | `backend/app/services/security/rotation_service.py` |
| `RotationRunResult` | class | Value-free summary of one run (scope, versions, counts, cursor, status) | `backend/app/services/security/rotation_service.py` |
| `RotationError` / `RotationInProgressError` / `RotationPreconditionError` | exceptions | Typed operator-facing rotation failures (one running run, missing previous key, no resumable run) | `backend/app/services/security/rotation_service.py` |
| `_run_secrets_audit` | function | CLI handler for the read-only protection audit | `backend/app/cli.py` |
| `_run_secrets_backfill` | function | CLI handler for resumable legacy/plaintext conversion | `backend/app/cli.py` |
| `_run_secrets_rotate_kek` | function | CLI handler for external master-key rotation | `backend/app/cli.py` |
| `_run_secrets_rotate_tenant` | function | CLI handler for per-tenant data-key rotation | `backend/app/cli.py` |
| `_run_secrets_rotation_status` | function | Read-only CLI handler for generations and run progress | `backend/app/cli.py` |
| `_build_parser` | function | CLI parser extended with the secret operator sub-commands | `backend/app/cli.py` |
| `main` | function | CLI entry point dispatching the sub-commands | `backend/app/cli.py` |
| `TenantAdoptionService.adopt_system_tenant` | method | Adopts legacy rows and re-protects adopted secrets for the new owner | `backend/app/services/tenancy/tenant_adoption_service.py` |
| Rotation audit migration | migration | Adds the `secret_rotation` tenant audit event type | `backend/alembic/versions/c1d2e3f4a5b6_add_secret_rotation_audit_type.py` |
| `test_secret_rotation` | test module | Master-key re-wrap correctness/idempotency, zero-downtime tenant rotation, cursor resume, one-running-run rejection | `backend/tests/services/test_secret_rotation.py` |
| `test_secret_backfill` | test module | Dry-run, rerun no-op, cursor resume, tenant derivation, OAuth move-and-clear | `backend/tests/services/test_secret_backfill.py` |
| `test_secret_audit` | test module | Audit classification, hashed assertions, OAuth-blob flags, address findings, value-free report | `backend/tests/services/test_secret_audit.py` |
| `test_tenant_secret_reprotection` | test module | Platform→tenant scope conversion, idempotency, adoption integration | `backend/tests/services/test_tenant_secret_reprotection.py` |
| `test_secret_operator_cli` | test module | Operator command dispatch, dry-run and value-free output for audit/backfill/rotation | `backend/tests/integration/test_secret_operator_cli.py` |
