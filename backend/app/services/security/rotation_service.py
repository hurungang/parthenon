"""Secret-key rotation for Control Center (Phase 6).

Two independent operations, both operator-invoked and safe to interrupt:

``rotate_master_key`` — external master-key (KEK) rotation
    Unwraps every stored wrapped data key with ``CREDENTIAL_VAULT_KEY_PREVIOUS``
    and re-wraps it with the active ``CREDENTIAL_VAULT_KEY``, updating
    ``external_key_generation``. **No tenant data is rewritten.** Rows already
    on the active generation are skipped, so re-running is a no-op.

``rotate_tenant_data_key`` — per-tenant (or platform-scope) data-key rotation
    Creates a new data-key version for the scope (previous marked ``rotating``),
    re-encrypts every envelope-class value owned by that scope in resumable
    batches with fresh AAD, and retires the previous version only after every
    row is confirmed converted. Reads keep working throughout because an
    envelope carries the data-key version that produced it.

Progress is persisted in ``key_rotation_runs`` (scope, status, from/to version,
counts, cursor, last error, timestamps). At most one ``running`` run exists per
scope: starting a second run returns a clear error. Audit events are recorded
through the existing ``TenantAuditEvent`` table (tenant rotation → tenant
scoped; platform/KEK rotation → platform-level, ``tenant_id`` NULL). No secret
material, key bytes, nonce, or ciphertext is ever written to a run row, an
audit detail, or command output.
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, null, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.credential_vault import get_vault
from app.core.key_management import (
    ProtectionKeyManager,
    SecretEnvelopeService,
    TenantKeyStore,
)
from app.core.log_redaction import redact_secrets
from app.core.secret_envelope import (
    EnvelopeCipher,
    SecretContext,
    SecretProtectionError,
    scope_token_for_tenant,
)
from app.core.secret_registry import (
    SECRET_LOCATIONS,
    SecretLocation,
    SecretProtectionClass,
    SecretScopeOwner,
)
import app.db.models  # noqa: F401  (populate Base.metadata for registry tables)
from app.db.models.key_rotation_run import (
    KeyRotationRun,
    KeyRotationScope,
    KeyRotationStatus,
)
from app.db.models.tenant import Tenant
from app.db.models.tenant_audit_event import TenantAuditActorType, TenantAuditEventType
from app.db.models.tenant_data_key import TenantDataKey
from app.db.session import Base
from app.db.tenant_scoping import execute_unscoped
from app.services.tenancy.tenant_audit_service import TenantAuditService

logger = logging.getLogger(__name__)

#: Default batch size when neither the CLI nor settings supplies one.
DEFAULT_BATCH_SIZE = 200

#: Audit operation labels (value-free).
OPERATION_KEK = "kek_rotation"
OPERATION_TENANT = "tenant_data_key_rotation"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class RotationError(RuntimeError):
    """Base class for rotation failures (operator-facing, value-free)."""


class RotationInProgressError(RotationError):
    """A rotation run is already active for the requested scope."""


class RotationPreconditionError(RotationError):
    """A prerequisite for the requested rotation is not satisfied."""


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass
class RotationRunResult:
    """Value-free summary of one rotation run."""

    operation: str
    scope: str
    tenant_id: uuid.UUID | None
    dry_run: bool
    status: str
    run_id: uuid.UUID | None = None
    from_key_version: int | None = None
    to_key_version: int | None = None
    from_generation: str | None = None
    to_generation: str | None = None
    total_records: int = 0
    processed_records: int = 0
    reencrypted_records: int = 0
    skipped_records: int = 0
    failed_records: int = 0
    retired_previous: bool = False
    complete: bool = False
    resume_cursor: str | None = None
    last_error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in {KeyRotationStatus.completed.value} and not self.failed_records

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "scope": self.scope,
            "tenant_id": str(self.tenant_id) if self.tenant_id else None,
            "dry_run": self.dry_run,
            "status": self.status,
            "run_id": str(self.run_id) if self.run_id else None,
            "from_key_version": self.from_key_version,
            "to_key_version": self.to_key_version,
            "from_generation": self.from_generation,
            "to_generation": self.to_generation,
            "total_records": self.total_records,
            "processed_records": self.processed_records,
            "reencrypted_records": self.reencrypted_records,
            "skipped_records": self.skipped_records,
            "failed_records": self.failed_records,
            "retired_previous": self.retired_previous,
            "complete": self.complete,
            "resume_cursor": self.resume_cursor,
            "last_error": self.last_error,
        }

    def __str__(self) -> str:
        scope_label = self.scope
        return (
            f"{self.operation} scope={scope_label} status={self.status} "
            f"processed={self.processed_records} reencrypted={self.reencrypted_records} "
            f"skipped={self.skipped_records} failed={self.failed_records}"
        )


# ---------------------------------------------------------------------------
# Table helpers (mirror the backfill engine's parent-scope resolution)
# ---------------------------------------------------------------------------


def _table(name: str):
    return Base.metadata.tables[name]


def _envelope_locations() -> list[SecretLocation]:
    return [
        location
        for location in SECRET_LOCATIONS
        if location.protection is SecretProtectionClass.envelope
    ]


def _tenant_expression(location: SecretLocation):
    """The tenant-id expression for a location (parent-resolved when needed).

    Platform-scope locations without a ``tenant_id`` column (platform-only
    configuration tables) yield SQL ``NULL``: ``NULL IS NULL`` matches on a
    platform rotation and ``NULL = :tenant_id`` matches nothing, so a
    tenant-scoped rotation never touches platform-only rows.
    """
    if location.scope_owner in (
        SecretScopeOwner.tenant,
        SecretScopeOwner.platform,
    ):
        tenant_col = _table(location.table).c.get("tenant_id")
        return tenant_col if tenant_col is not None else null()
    if location.table == "mcp_sessions":
        return _table("mcp_servers").c.tenant_id
    if location.table == "channel_properties":
        return _table("notification_channels").c.tenant_id
    raise RotationPreconditionError(
        f"unsupported location {location.table}.{location.column}"
    )


def _scope_select(location: SecretLocation):
    """Select ``(id, value)`` for a location with the owning tenant joined."""
    table = _table(location.table)
    value_col = table.c[location.column]
    tenant_col = _tenant_expression(location)
    if location.scope_owner in (
        SecretScopeOwner.tenant,
        SecretScopeOwner.platform,
    ):
        return select(table.c.id, value_col, tenant_col).select_from(table)
    parent_table = (
        _table("mcp_servers")
        if location.table == "mcp_sessions"
        else _table("notification_channels")
    )
    parent_pk = parent_table.c.id
    join_col = (
        table.c.server_id if location.table == "mcp_sessions" else table.c.channel_id
    )
    return (
        select(table.c.id, value_col, tenant_col)
        .select_from(table.join(parent_table, parent_pk == join_col))
    )


def _tenant_filter(tenant_col, tenant_id: uuid.UUID | None):
    return tenant_col.is_(None) if tenant_id is None else tenant_col == tenant_id


def _cursor_payload(location: SecretLocation, last_id: uuid.UUID) -> str:
    return json.dumps(
        {"location": f"{location.table}.{location.column}", "last_id": str(last_id)}
    )


def _parse_cursor(value: str | None) -> tuple[str | None, uuid.UUID | None]:
    if not value:
        return None, None
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError):
        return None, None
    if not isinstance(parsed, dict):
        return None, None
    location = parsed.get("location")
    last_id = parsed.get("last_id")
    if not isinstance(location, str) or not isinstance(last_id, str):
        return None, None
    try:
        return location, uuid.UUID(last_id)
    except ValueError:
        return None, None


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class RotationService:
    """Runs master-key re-wrap and per-scope data-key re-encryption."""

    def __init__(
        self,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        commit: bool = True,
        key_manager: ProtectionKeyManager | None = None,
        key_store: TenantKeyStore | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        self._batch_size = batch_size
        self._commit = commit
        if key_manager is None:
            root = get_vault()
            key_manager = root._key_manager  # noqa: SLF001 - same package service
            if key_store is None:
                key_store = root._key_store  # noqa: SLF001
        self._key_manager = key_manager
        self._key_store = key_store or TenantKeyStore(key_manager)
        # Own cipher/service instance so rotation is testable with an injected
        # key manager and never depends on a process-global singleton.
        self._cipher = EnvelopeCipher.from_settings()
        self._service = SecretEnvelopeService(
            self._cipher, self._key_store, self._key_manager
        )

    # -- shared helpers -----------------------------------------------------

    async def _assert_no_running_run(
        self,
        db: AsyncSession,
        scope: KeyRotationScope,
        *,
        allow_run_id: uuid.UUID | None = None,
    ) -> None:
        stmt = select(KeyRotationRun).where(
            KeyRotationRun.scope == scope,
            KeyRotationRun.status == KeyRotationStatus.running,
        )
        running = (await execute_unscoped(db, stmt)).scalars().all()
        for run in running:
            if allow_run_id is not None and run.id == allow_run_id:
                continue
            scope_label = (
                scope_token_for_tenant(run.tenant_id)
            )
            raise RotationInProgressError(
                f"a rotation run is already in progress for scope {scope_label!r} "
                f"(run {run.id}); resume it with --resume or wait for it to finish"
            )

    async def _create_run(
        self,
        db: AsyncSession,
        *,
        scope: KeyRotationScope,
        tenant_id: uuid.UUID | None,
        data_key_id: uuid.UUID | None,
        from_key_version: int | None,
        to_key_version: int | None,
        total_records: int,
        triggered_by: uuid.UUID | None,
        resume_cursor: str | None = None,
    ) -> KeyRotationRun:
        run = KeyRotationRun(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            data_key_id=data_key_id,
            scope=scope,
            status=KeyRotationStatus.running,
            from_key_version=from_key_version,
            to_key_version=to_key_version,
            total_records=total_records,
            processed_records=0,
            failed_records=0,
            is_dry_run=False,
            resume_cursor=resume_cursor,
            triggered_by=triggered_by,
            started_at=datetime.now(timezone.utc),
        )
        db.add(run)
        await db.flush()
        return run

    async def _record_audit(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID | None,
        result: RotationRunResult,
        triggered_by: uuid.UUID | None,
        failed: bool,
    ) -> None:
        """Record the rotation event through the existing audit table.

        Tenant rotation writes a tenant-scoped ``TenantAuditEvent``; platform /
        KEK rotation writes a platform-level event (``tenant_id`` NULL though
        the event still carries the platform scope in ``target_resource`` and
        ``detail``). Detail is counts/identifiers only, never secret material.
        """
        target = f"secret-rotation:{result.scope}"
        detail: dict[str, Any] = {
            "operation": result.operation,
            "scope": result.scope,
            "from_generation": result.from_generation,
            "to_generation": result.to_generation,
            "from_key_version": result.from_key_version,
            "to_key_version": result.to_key_version,
            "processed": result.processed_records,
            "failed": result.failed_records,
            "retired_previous": result.retired_previous,
            "outcome": result.status,
        }
        if result.last_error:
            detail["last_error"] = redact_secrets(result.last_error)
        try:
            await TenantAuditService().record(
                db,
                TenantAuditEventType.secret_rotation,
                tenant_id=tenant_id,
                actor_type=TenantAuditActorType.system,
                actor_id=triggered_by,
                target_resource=target,
                detail=detail,
                is_security_relevant=failed,
            )
        except Exception:  # noqa: BLE001 — audit must not abort the run report
            logger.exception("Failed to write secret_rotation audit event %s", target)

    async def _finish(
        self,
        db: AsyncSession,
        run: KeyRotationRun | None,
        result: RotationRunResult,
        *,
        tenant_id: uuid.UUID | None,
        triggered_by: uuid.UUID | None,
    ) -> RotationRunResult:
        failed = result.failed_records > 0
        result.status = (
            KeyRotationStatus.failed.value
            if failed
            else KeyRotationStatus.completed.value
        )
        result.complete = not failed
        if run is not None:
            run.status = (
                KeyRotationStatus.failed if failed else KeyRotationStatus.completed
            )
            run.processed_records = result.processed_records
            run.failed_records = result.failed_records
            run.completed_at = datetime.now(timezone.utc)
            run.resume_cursor = None if not failed else result.resume_cursor
            result.resume_cursor = run.resume_cursor
            if failed and result.last_error:
                run.last_error = redact_secrets(result.last_error)
        await self._record_audit(
            db,
            tenant_id=tenant_id,
            result=result,
            triggered_by=triggered_by,
            failed=failed,
        )
        await db.flush()
        if self._commit:
            await db.commit()
        return result

    # ------------------------------------------------------------------
    # 6.1 — external master-key rotation (re-wrap data keys only)
    # ------------------------------------------------------------------

    async def rotate_master_key(
        self,
        db: AsyncSession,
        *,
        dry_run: bool = False,
        resume: bool = False,
        triggered_by: uuid.UUID | None = None,
    ) -> RotationRunResult:
        """Re-wrap every stored data key with the active master key."""
        manager = self._key_manager
        target_generation = manager.active_key_id
        previous_generation = manager.previous_key_id

        result = RotationRunResult(
            operation=OPERATION_KEK,
            scope="platform",
            tenant_id=None,
            dry_run=dry_run,
            status=KeyRotationStatus.running.value,
            from_generation=previous_generation,
            to_generation=target_generation,
        )

        if not dry_run and not manager.has_previous_key:
            raise RotationPreconditionError(
                "CREDENTIAL_VAULT_KEY_PREVIOUS is not configured. Master-key "
                "rotation re-wraps data keys from the previous key to the "
                "active key; stage the current key in "
                "CREDENTIAL_VAULT_KEY_PREVIOUS on every Control Plane replica "
                "and restart before rotating."
            )

        pending_stmt = select(func.count(TenantDataKey.id)).where(
            TenantDataKey.external_key_generation != target_generation
        )
        result.total_records = int(
            (await execute_unscoped(db, pending_stmt)).scalar() or 0
        )

        if dry_run:
            # Classify only: total_records is the number of data keys that
            # would be re-wrapped; nothing is written and no run is recorded.
            result.status = KeyRotationStatus.completed.value
            result.complete = True
            return result

        run: KeyRotationRun | None = None
        cursor: uuid.UUID | None = None
        if resume:
            run = await self._find_resumable_kek_run(db)
            if run is None:
                raise RotationPreconditionError(
                    "no resumable master-key rotation run exists; start a new "
                    "rotation without --resume"
                )
            run.status = KeyRotationStatus.running
            run.last_error = None
            if run.started_at is None:
                run.started_at = datetime.now(timezone.utc)
            try:
                cursor = uuid.UUID(run.resume_cursor) if run.resume_cursor else None
            except ValueError:
                cursor = None
            result.run_id = run.id
            result.processed_records = run.processed_records
            result.failed_records = run.failed_records
            await db.flush()
        else:
            await self._assert_no_running_run(db, KeyRotationScope.platform_key)
            run = await self._create_run(
                db,
                scope=KeyRotationScope.platform_key,
                tenant_id=None,
                data_key_id=None,
                from_key_version=None,
                to_key_version=None,
                total_records=result.total_records,
                triggered_by=triggered_by,
            )
            result.run_id = run.id

        try:
            while True:
                stmt = (
                    select(TenantDataKey)
                    .where(TenantDataKey.external_key_generation != target_generation)
                    .order_by(TenantDataKey.id)
                    .limit(self._batch_size)
                )
                if cursor is not None:
                    stmt = stmt.where(TenantDataKey.id > cursor)
                rows = (await execute_unscoped(db, stmt)).scalars().all()
                if not rows:
                    break

                for row in rows:
                    result.processed_records += 1
                    cursor = row.id
                    if row.external_key_generation == target_generation:
                        result.skipped_records += 1
                        continue
                    scope_token = scope_token_for_tenant(row.tenant_id)
                    try:
                        data_key = manager.unwrap_data_key(
                            row.wrapped_key_material,
                            scope=scope_token,
                            key_version=row.key_version,
                            kek_generation=row.external_key_generation,
                        )
                        row.wrapped_key_material = manager.wrap_data_key(
                            data_key,
                            scope=scope_token,
                            key_version=row.key_version,
                        )
                        row.external_key_generation = target_generation
                        row.last_rotated_at = datetime.now(timezone.utc)
                    except SecretProtectionError as exc:
                        result.failed_records += 1
                        result.last_error = (
                            f"could not re-wrap data key version {row.key_version} "
                            f"for scope {scope_token}: {type(exc).__name__}"
                        )
                        logger.warning(
                            "Master-key rotation could not re-wrap %s: %s",
                            scope_token,
                            redact_secrets(str(exc)),
                        )
                    else:
                        result.reencrypted_records += 1
                        # Invalidate only this scope's cached key so a rotated
                        # row is re-read rather than served stale.
                        self._key_store.invalidate(row.tenant_id)

                run.processed_records = result.processed_records
                run.failed_records = result.failed_records
                run.resume_cursor = str(cursor)
                if result.last_error:
                    run.last_error = redact_secrets(result.last_error)
                await db.flush()
                if self._commit:
                    await db.commit()

                if len(rows) < self._batch_size:
                    break
        except Exception as exc:  # noqa: BLE001 — persist failure then re-raise
            if not result.last_error:
                result.last_error = f"{type(exc).__name__}: {exc}"
            run.status = KeyRotationStatus.failed
            run.last_error = redact_secrets(result.last_error)
            run.completed_at = datetime.now(timezone.utc)
            await db.flush()
            if self._commit:
                await db.commit()
            result.status = KeyRotationStatus.failed.value
            await self._record_audit(
                db,
                tenant_id=None,
                result=result,
                triggered_by=triggered_by,
                failed=True,
            )
            if self._commit:
                await db.commit()
            raise

        result.run_id = run.id
        result.resume_cursor = run.resume_cursor
        return await self._finish(
            db, run, result, tenant_id=None, triggered_by=triggered_by
        )

    # ------------------------------------------------------------------
    # 6.2 — per-tenant / platform-scope data-key rotation
    # ------------------------------------------------------------------

    async def rotate_tenant_data_key(
        self,
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID | None,
        dry_run: bool = False,
        resume: bool = False,
        triggered_by: uuid.UUID | None = None,
    ) -> RotationRunResult:
        """Create a new data-key generation and re-encrypt a scope's envelopes.

        ``tenant_id=None`` rotates the platform scope (pre-adoption data).
        """
        scope_token = scope_token_for_tenant(tenant_id)
        result = RotationRunResult(
            operation=OPERATION_TENANT,
            scope=scope_token,
            tenant_id=tenant_id,
            dry_run=dry_run,
            status=KeyRotationStatus.running.value,
        )

        active_key = (
            await self._key_store.find_active_key(tenant_id, db) if dry_run else None
        )
        if dry_run:
            if active_key is None:
                # Nothing has been written for this scope yet; a dry run must
                # not create a key (it is read-only).
                result.status = KeyRotationStatus.completed.value
                result.complete = True
                return result
            result.from_key_version = active_key.key_version
            result.from_generation = active_key.key_generation
            pending = await self._count_pending_envelopes(
                db, tenant_id, exclude_version=active_key.key_version
            )
            result.total_records = pending
            result.status = KeyRotationStatus.completed.value
            result.complete = True
            return result

        active_key = await self._key_store.get_active_key(tenant_id, db)
        result.from_generation = active_key.key_generation

        run: KeyRotationRun | None = None
        if resume:
            run = await self._find_resumable_run(db, tenant_id)
            if run is None:
                raise RotationPreconditionError(
                    f"no resumable rotation run exists for scope {scope_token!r}; "
                    "start a new rotation without --resume"
                )
            if run.to_key_version is None:
                raise RotationPreconditionError(
                    f"rotation run {run.id} has no target key version"
                )
            await self._assert_no_running_run(
                db,
                KeyRotationScope.tenant_data_key,
                allow_run_id=run.id,
            )
            new_key = await self._key_store.get_key(
                tenant_id, run.to_key_version, db
            )
            if run.from_key_version is not None:
                previous_key = await self._key_store.get_key(
                    tenant_id, run.from_key_version, db
                )
                result.from_generation = previous_key.key_generation
            run.status = KeyRotationStatus.running
            if run.started_at is None:
                run.started_at = datetime.now(timezone.utc)
            run.last_error = None
            await db.flush()
        else:
            await self._assert_no_running_run(
                db, KeyRotationScope.tenant_data_key
            )
            total = await self._count_envelope_rows(db, tenant_id)
            new_key, previous_version = await self._key_store.begin_rotation(
                tenant_id, db
            )
            if previous_version is None:
                # Nothing existed under an old generation; a single active key
                # is the correct end state.
                result.from_key_version = new_key.key_version
                result.to_key_version = new_key.key_version
                result.to_generation = new_key.key_generation
                result.total_records = 0
                result.run_id = None
                result.status = KeyRotationStatus.completed.value
                result.complete = True
                return result
            run = await self._create_run(
                db,
                scope=KeyRotationScope.tenant_data_key,
                tenant_id=tenant_id,
                data_key_id=new_key.key_row_id,
                from_key_version=previous_version,
                to_key_version=new_key.key_version,
                total_records=total,
                triggered_by=triggered_by,
            )

        assert run is not None
        previous_version = run.from_key_version
        result.run_id = run.id
        result.from_key_version = previous_version
        result.to_key_version = new_key.key_version
        result.to_generation = new_key.key_generation
        result.total_records = max(run.total_records, 0)
        result.processed_records = run.processed_records
        result.failed_records = run.failed_records

        start_location, start_after = _parse_cursor(run.resume_cursor)
        cipher = self._cipher
        vault = self._service

        try:
            async for location, rows in self._iter_scope_batches(
                db, tenant_id, start_location=start_location, start_after=start_after
            ):
                for record_id, value in rows:
                    result.processed_records += 1
                    if not isinstance(value, str) or not value.strip():
                        result.skipped_records += 1
                    elif not EnvelopeCipher.is_envelope(value):
                        # Legacy/plaintext values are converted by the backfill
                        # engine; rotation never invents a binding for them.
                        result.skipped_records += 1
                    else:
                        envelope = EnvelopeCipher.parse(value)
                        if envelope.data_key_version == new_key.key_version:
                            result.skipped_records += 1
                        else:
                            context = SecretContext(
                                tenant_id=tenant_id,
                                table=location.table,
                                column=location.column,
                                record_id=str(record_id),
                            )
                            try:
                                plaintext = await vault.decrypt(
                                    value, context, db
                                )
                                new_value = cipher.seal(
                                    plaintext,
                                    context,
                                    data_key=new_key.data_key,
                                    data_key_version=new_key.key_version,
                                    key_generation=new_key.key_generation,
                                )
                                await db.execute(
                                    _table(location.table)
                                    .update()
                                    .where(_table(location.table).c.id == record_id)
                                    .values({location.column: new_value})
                                )
                            except SecretProtectionError as exc:
                                result.failed_records += 1
                                result.last_error = (
                                    f"{location.table}.{location.column} record "
                                    f"{record_id} scope {scope_token}: "
                                    f"{type(exc).__name__}"
                                )
                                logger.warning(
                                    "Tenant rotation failed for %s.%s record=%s "
                                    "tenant=%s: %s",
                                    location.table,
                                    location.column,
                                    record_id,
                                    scope_token,
                                    redact_secrets(str(exc)),
                                )
                            else:
                                result.reencrypted_records += 1

                run.processed_records = result.processed_records
                run.failed_records = result.failed_records
                run.resume_cursor = _cursor_payload(location, rows[-1][0])
                result.resume_cursor = run.resume_cursor
                if result.last_error:
                    run.last_error = redact_secrets(result.last_error)
                await db.flush()
                if self._commit:
                    await db.commit()
        except Exception as exc:  # noqa: BLE001 — persist failure then re-raise
            if not result.last_error:
                result.last_error = f"{type(exc).__name__}: {exc}"
            run.status = KeyRotationStatus.failed
            run.last_error = redact_secrets(result.last_error)
            run.completed_at = datetime.now(timezone.utc)
            await db.flush()
            if self._commit:
                await db.commit()
            result.status = KeyRotationStatus.failed.value
            await self._record_audit(
                db,
                tenant_id=tenant_id,
                result=result,
                triggered_by=triggered_by,
                failed=True,
            )
            if self._commit:
                await db.commit()
            raise

        # Retire the previous generation only when every row converted. Older
        # leftover generations (from a prior failed run) are retired in the
        # same pass; they can no longer be referenced because every envelope is
        # confirmed on the new version.
        if result.failed_records == 0 and previous_version is not None:
            for version in range(1, new_key.key_version):
                retired = await self._key_store.retire_version(
                    tenant_id, version, db
                )
                if version == previous_version:
                    result.retired_previous = retired

        result.resume_cursor = run.resume_cursor
        return await self._finish(
            db, run, result, tenant_id=tenant_id, triggered_by=triggered_by
        )

    # -- enumeration helpers ------------------------------------------------

    async def _find_resumable_kek_run(
        self, db: AsyncSession
    ) -> KeyRotationRun | None:
        stmt = (
            select(KeyRotationRun)
            .where(
                KeyRotationRun.scope == KeyRotationScope.platform_key,
                KeyRotationRun.status.in_(
                    [KeyRotationStatus.running, KeyRotationStatus.failed]
                ),
            )
            .order_by(KeyRotationRun.created_at.desc())
            .limit(1)
        )
        return (await execute_unscoped(db, stmt)).scalars().first()

    async def _find_resumable_run(
        self, db: AsyncSession, tenant_id: uuid.UUID | None
    ) -> KeyRotationRun | None:
        tenant_filter = (
            KeyRotationRun.tenant_id.is_(None)
            if tenant_id is None
            else KeyRotationRun.tenant_id == tenant_id
        )
        stmt = (
            select(KeyRotationRun)
            .where(
                KeyRotationRun.scope == KeyRotationScope.tenant_data_key,
                tenant_filter,
                KeyRotationRun.status.in_(
                    [KeyRotationStatus.running, KeyRotationStatus.failed]
                ),
            )
            .order_by(KeyRotationRun.created_at.desc())
            .limit(1)
        )
        return (await execute_unscoped(db, stmt)).scalars().first()

    async def _count_envelope_rows(
        self, db: AsyncSession, tenant_id: uuid.UUID | None
    ) -> int:
        total = 0
        for location in _envelope_locations():
            table = _table(location.table)
            tenant_col = _tenant_expression(location)
            stmt = select(func.count(table.c.id)).where(
                _tenant_filter(tenant_col, tenant_id),
                table.c[location.column].isnot(None),
            )
            if location.scope_owner in (
                SecretScopeOwner.tenant,
                SecretScopeOwner.platform,
            ):
                stmt = stmt.select_from(table)
            else:
                parent_table = (
                    _table("mcp_servers")
                    if location.table == "mcp_sessions"
                    else _table("notification_channels")
                )
                join_col = (
                    table.c.server_id
                    if location.table == "mcp_sessions"
                    else table.c.channel_id
                )
                stmt = stmt.select_from(
                    table.join(parent_table, parent_table.c.id == join_col)
                )
            total += int((await execute_unscoped(db, stmt)).scalar() or 0)
        return total

    async def _count_pending_envelopes(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        *,
        exclude_version: int,
    ) -> int:
        pending = 0
        async for _location, rows in self._iter_scope_batches(db, tenant_id):
            for _record_id, value in rows:
                if not isinstance(value, str) or not value.strip():
                    continue
                if not EnvelopeCipher.is_envelope(value):
                    continue
                if EnvelopeCipher.parse(value).data_key_version != exclude_version:
                    pending += 1
        return pending

    async def _iter_scope_batches(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        *,
        start_location: str | None = None,
        start_after: uuid.UUID | None = None,
    ):
        """Yield ``(location, rows)`` batches for every envelope location.

        ``rows`` is a list of ``(record_id, value)`` pairs. ``start_location``
        / ``start_after`` resume from a persisted cursor: earlier locations are
        skipped, and the named location begins after the recorded primary key.
        """
        locations = _envelope_locations()
        resuming = start_location is not None
        for location in locations:
            location_key = f"{location.table}.{location.column}"
            if resuming:
                if location_key != start_location:
                    continue
                resuming = False  # only the cursor location uses start_after
            table = _table(location.table)
            tenant_col = _tenant_expression(location)
            cursor = (
                start_after
                if start_location == location_key and start_after is not None
                else None
            )
            while True:
                stmt = _scope_select(location).where(
                    _tenant_filter(tenant_col, tenant_id),
                    table.c[location.column].isnot(None),
                )
                if cursor is not None:
                    stmt = stmt.where(table.c.id > cursor)
                rows = (
                    await execute_unscoped(
                        db, stmt.order_by(table.c.id).limit(self._batch_size)
                    )
                ).all()
                if not rows:
                    break
                yield location, [(row[0], row[1]) for row in rows]
                cursor = rows[-1][0]
                if len(rows) < self._batch_size:
                    break


# ---------------------------------------------------------------------------
# Read-only status
# ---------------------------------------------------------------------------


@dataclass
class RotationStatusReport:
    """Read-only rotation state (counts and identifiers only)."""

    keys: list[dict[str, Any]] = field(default_factory=list)
    runs: list[dict[str, Any]] = field(default_factory=list)
    active_generation: str | None = None
    previous_generation: str | None = None
    previous_key_configured: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_generation": self.active_generation,
            "previous_generation": self.previous_generation,
            "previous_key_configured": self.previous_key_configured,
            "keys": self.keys,
            "runs": self.runs,
        }


async def get_rotation_status(db: AsyncSession) -> RotationStatusReport:
    """Return current key generations and rotation-run progress (read-only)."""
    report = RotationStatusReport()
    try:
        manager = ProtectionKeyManager.from_settings()
        report.active_generation = manager.active_key_id
        report.previous_generation = manager.previous_key_id
        report.previous_key_configured = manager.has_previous_key
    except SecretProtectionError:
        # An unsafe/missing key must not crash a status read.
        report.active_generation = None

    key_rows = (
        await execute_unscoped(
            db, select(TenantDataKey).order_by(TenantDataKey.tenant_id, TenantDataKey.key_version)
        )
    ).scalars().all()
    for row in key_rows:
        report.keys.append(
            {
                "scope": scope_token_for_tenant(row.tenant_id),
                "tenant_id": str(row.tenant_id) if row.tenant_id else None,
                "key_version": row.key_version,
                "status": row.status.value if hasattr(row.status, "value") else str(row.status),
                "external_key_generation": row.external_key_generation,
                "last_rotated_at": (
                    row.last_rotated_at.isoformat() if row.last_rotated_at else None
                ),
                "retired_at": row.retired_at.isoformat() if row.retired_at else None,
            }
        )

    run_rows = (
        await execute_unscoped(
            db,
            select(KeyRotationRun).order_by(KeyRotationRun.created_at.desc()).limit(50),
        )
    ).scalars().all()
    for run in run_rows:
        report.runs.append(
            {
                "run_id": str(run.id),
                "scope_type": run.scope.value if hasattr(run.scope, "value") else str(run.scope),
                "scope": scope_token_for_tenant(run.tenant_id),
                "status": run.status.value if hasattr(run.status, "value") else str(run.status),
                "from_key_version": run.from_key_version,
                "to_key_version": run.to_key_version,
                "processed_records": run.processed_records,
                "total_records": run.total_records,
                "failed_records": run.failed_records,
                "resume_cursor": run.resume_cursor,
                "last_error": run.last_error,
                "is_dry_run": run.is_dry_run,
                "started_at": run.started_at.isoformat() if run.started_at else None,
                "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            }
        )
    return report


# ---------------------------------------------------------------------------
# Tenant resolution for the CLI
# ---------------------------------------------------------------------------


async def resolve_scope_reference(
    db: AsyncSession, reference: str
) -> uuid.UUID | None:
    """Resolve a CLI ``--tenant`` value to a tenant id (``None`` = platform).

    Accepts a tenant UUID, a tenant slug, or the literal ``platform`` /
    ``all`` (which maps to the platform scope for pre-adoption data).
    """
    value = (reference or "").strip()
    if not value:
        raise RotationPreconditionError("--tenant requires a tenant slug or id")
    if value.lower() in {"platform", "all", "none"}:
        return None
    try:
        candidate = uuid.UUID(value)
    except ValueError:
        candidate = None
    if candidate is not None:
        row = (
            await execute_unscoped(
                db, select(Tenant.id).where(Tenant.id == candidate)
            )
        ).scalar_one_or_none()
        if row is None:
            raise RotationPreconditionError(f"tenant id {value!r} does not exist")
        return row
    row = (
        await execute_unscoped(db, select(Tenant.id).where(Tenant.slug == value))
    ).scalar_one_or_none()
    if row is None:
        raise RotationPreconditionError(f"tenant slug {value!r} does not exist")
    return row
