"""Resumable, idempotent secret backfill for Control Center.

Two conversion shapes, both driven by the canonical secret registry:

1. **Legacy / plaintext ciphertext columns** — every envelope-protected
   location is walked in primary-key order. An envelope already bound to the
   owning scope is skipped; legacy single-key ciphertext and plaintext-
   suspect values are re-expressed as tenant/platform-bound ``phnv1``
   envelopes. A value that is already tenant-bound is never rewritten, so
   re-running a completed batch is a no-op.
2. **Plaintext OAuth client secrets** — an MCP server/session blob that still
   carries ``client_secret`` is moved into the protected column for the
   owning tenant/record and only then removed from the blob. Re-running is a
   no-op once the protected copy exists and the blob is clean.

Progress is persisted in ``platform_settings`` under
:data:`PROGRESS_SETTING_KEY` as JSON keyed by location
(``<table>.<column>``) holding the last processed primary key plus counts.
No new table and no migration is introduced. Batches commit per batch (when
``commit=True``) so an interruption resumes without duplicate work.

The service is read-only when ``dry_run=True``: it classifies, counts, and
returns the same classification the audit reports, but writes nothing.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.credential_vault import get_vault
from app.core.log_redaction import redact_secrets
from app.core.secret_envelope import (
    EnvelopeCipher,
    SecretContext,
    SecretProtectionError,
)
from app.core.secret_registry import (
    DEFAULT_SECRET_REGISTRY,
    SECRET_LOCATIONS,
    SecretLocation,
    SecretProtectionClass,
    SecretScopeOwner,
    build_secret_context,
)
from app.core.url_sanitizer import reject_or_strip_embedded_credentials
import app.db.models  # noqa: F401  (populate Base.metadata for registry tables)
from app.db.models.platform_setting import (
    PlatformSetting,
    PlatformSettingCategory,
)
from app.db.session import Base
from app.db.tenant_scoping import execute_unscoped
from app.services.security.protection_audit import (
    ADDRESS_LOCATIONS,
    EMPTY,
    ENVELOPE,
    LEGACY,
    PLAINTEXT_SUSPECT,
    classify_value,
)

logger = logging.getLogger(__name__)

#: ``platform_settings`` key holding the resumable backfill cursor/counts.
PROGRESS_SETTING_KEY = "secret_backfill_progress"

#: Default batch size when no --batch-size / setting is supplied.
DEFAULT_BATCH_SIZE = 200

#: The JSON-blob key the confidential OAuth client secret used to live under.
LEGACY_CLIENT_SECRET_KEY = "client_secret"


def _as_tenant_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str) and value:
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None


def _table(name: str):
    return Base.metadata.tables[name]


def _oauth_blob_column(location: SecretLocation) -> str | None:
    """The JSON blob carrying the legacy plaintext OAuth client secret.

    Only the protected OAuth client-secret column has a legacy blob source.
    """
    if location.column != "encrypted_oauth_client_secret":
        return None
    if location.table == "mcp_servers":
        return "oauth_config"
    if location.table == "mcp_sessions":
        return "oauth_metadata"
    return None


def _blob_without_secret(blob: Mapping[str, Any]) -> dict[str, Any] | None:
    cleaned = {k: v for k, v in blob.items() if k != LEGACY_CLIENT_SECRET_KEY}
    return cleaned or None


# ---------------------------------------------------------------------------
# Re-protection primitive (shared with tenant adoption)
# ---------------------------------------------------------------------------


async def reprotect_value(
    value: str,
    context: SecretContext,
    db: AsyncSession,
) -> tuple[str, bool]:
    """Re-protect *value* under *context*; returns ``(new_value, changed)``.

    * An envelope already bound to ``context`` is returned unchanged
      (idempotent — the adoption hook relies on this).
    * An envelope bound to a different tenant/platform scope is opened with
      its **recorded** scope and re-sealed under ``context`` (platform →
      tenant adoption).
    * Legacy single-key ciphertext is decrypted and re-sealed under
      ``context``.
    * A plaintext-suspect value is treated as plaintext and sealed.
    """
    vault = get_vault()
    if EnvelopeCipher.is_envelope(value):
        envelope = EnvelopeCipher.parse(value)
        if envelope.scope_token == context.scope_token:
            return value, False
        original_context = SecretContext(
            tenant_id=envelope.tenant_id,
            table=context.table,
            column=context.column,
            record_id=context.record_id,
        )
        plaintext = await vault.decrypt_scoped(value, original_context, db)
        return await vault.encrypt_scoped(plaintext, context, db), True

    # Legacy ciphertext is readable without a context; on failure the value
    # is treated as plaintext (the documented plaintext-suspect path).
    try:
        plaintext = EnvelopeCipher.from_settings().legacy_decrypt(value)
    except SecretProtectionError:
        plaintext = value
    return await vault.encrypt_scoped(plaintext, context, db), True


# ---------------------------------------------------------------------------
# Summary types
# ---------------------------------------------------------------------------


@dataclass
class LocationBackfillResult:
    """Value-free summary for one location."""

    location: str
    name: str
    dry_run: bool
    processed: int = 0
    converted: int = 0
    skipped: int = 0
    failed: int = 0
    plaintext_blobs_cleared: int = 0
    next_cursor: str | None = None
    complete: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "location": self.location,
            "name": self.name,
            "dry_run": self.dry_run,
            "processed": self.processed,
            "converted": self.converted,
            "skipped": self.skipped,
            "failed": self.failed,
            "plaintext_blobs_cleared": self.plaintext_blobs_cleared,
            "next_cursor": self.next_cursor,
            "complete": self.complete,
        }


@dataclass
class AddressBackfillResult:
    """Value-free summary for the base-address sanitiser."""

    location: str
    scanned: int = 0
    sanitized: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "location": self.location,
            "scanned": self.scanned,
            "sanitized": self.sanitized,
        }


@dataclass
class BackfillRunResult:
    """Full run summary — counts and location names only, never a value."""

    dry_run: bool
    batch_size: int
    locations: list[LocationBackfillResult] = field(default_factory=list)
    addresses: list[AddressBackfillResult] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return sum(item.processed for item in self.locations)

    @property
    def converted(self) -> int:
        return sum(item.converted for item in self.locations)

    @property
    def skipped(self) -> int:
        return sum(item.skipped for item in self.locations)

    @property
    def failed(self) -> int:
        return sum(item.failed for item in self.locations)

    @property
    def next_cursor(self) -> dict[str, str]:
        return {
            item.location: item.next_cursor
            for item in self.locations
            if item.next_cursor is not None and not item.complete
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "batch_size": self.batch_size,
            "ok": self.failed == 0,
            "processed": self.processed,
            "converted": self.converted,
            "skipped": self.skipped,
            "failed": self.failed,
            "next_cursor": self.next_cursor,
            "locations": [item.to_dict() for item in self.locations],
            "addresses": [item.to_dict() for item in self.addresses],
        }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


def _tenant_expr(location: SecretLocation):
    """The tenant-id expression for a location (parent-resolved when needed)."""
    if location.scope_owner in (
        SecretScopeOwner.tenant,
        SecretScopeOwner.platform,
    ):
        return _table(location.table).c.get("tenant_id")
    if location.table == "mcp_sessions":
        return _table("mcp_servers").c.tenant_id
    if location.table == "channel_properties":
        return _table("notification_channels").c.tenant_id
    raise ValueError(f"unsupported location {location.table}.{location.column}")


def _scope_select(location: SecretLocation, *extra_columns: Any):
    """Build the ``(id, tenant_id, value, *extra)`` select for a location."""
    table = _table(location.table)
    value_col = table.c[location.column]
    if location.scope_owner in (
        SecretScopeOwner.tenant,
        SecretScopeOwner.platform,
    ):
        return select(
            table.c.id, table.c.get("tenant_id"), value_col, *extra_columns
        )
    if location.table == "mcp_sessions":
        parent = _table("mcp_servers")
        return select(
            table.c.id, parent.c.tenant_id, value_col, *extra_columns
        ).select_from(table.join(parent, parent.c.id == table.c.server_id))
    if location.table == "channel_properties":
        parent = _table("notification_channels")
        return select(
            table.c.id, parent.c.tenant_id, value_col, *extra_columns
        ).select_from(table.join(parent, parent.c.id == table.c.channel_id))
    raise ValueError(f"unsupported location {location.table}.{location.column}")


def _batch_rows(
    location: SecretLocation, cursor: uuid.UUID | None, batch_size: int
):
    table = _table(location.table)
    blob_column = _oauth_blob_column(location)
    extra = [table.c[blob_column]] if blob_column else []
    stmt = _scope_select(location, *extra)

    # Always constrain to the rows the conversion can act on.
    if blob_column:
        # Include rows whose protected column is still empty but whose
        # OAuth blob carries the plaintext secret (move-and-clear).
        stmt = stmt.where(
            or_(
                table.c[location.column].isnot(None),
                table.c[blob_column].isnot(None),
            )
        )
    else:
        stmt = stmt.where(table.c[location.column].isnot(None))
    if cursor is not None:
        stmt = stmt.where(table.c.id > cursor)
    return stmt.order_by(table.c.id).limit(batch_size)


class BackfillService:
    """Resumable legacy/plaintext-to-envelope conversion."""

    def __init__(
        self,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        commit: bool = True,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        self._batch_size = batch_size
        self._commit = commit

    async def run(
        self,
        db: AsyncSession,
        *,
        dry_run: bool = False,
        locations: Iterable[str] | None = None,
        after: str | None = None,
        sanitize_addresses: bool = True,
    ) -> BackfillRunResult:
        result = BackfillRunResult(
            dry_run=dry_run, batch_size=self._batch_size
        )
        targets = self._resolve_locations(locations)
        progress = await self._load_progress(db)

        for location in targets:
            location_result = await self._backfill_location(
                db,
                location,
                dry_run=dry_run,
                after=after,
                progress=progress,
            )
            result.locations.append(location_result)

        if sanitize_addresses:
            result.addresses = await self._sanitize_addresses(db, dry_run=dry_run)

        if not dry_run:
            await self._save_progress(db, progress)
            if self._commit:
                await db.commit()
        return result

    # -- location selection -------------------------------------------------

    @staticmethod
    def _resolve_locations(
        locations: Iterable[str] | None,
    ) -> list[SecretLocation]:
        if locations is None:
            return [
                location
                for location in SECRET_LOCATIONS
                if location.protection is SecretProtectionClass.envelope
            ]
        wanted = {value.strip() for value in locations if value and value.strip()}
        resolved: list[SecretLocation] = []
        for key in wanted:
            table, _, column = key.partition(".")
            location = DEFAULT_SECRET_REGISTRY.get(table, column)
            if location is None:
                raise ValueError(f"{key!r} is not a registered secret location")
            if location.protection is not SecretProtectionClass.envelope:
                raise ValueError(f"{key!r} is not an envelope-protected location")
            resolved.append(location)
        # Keep registry order for deterministic output.
        order = {location.name: i for i, location in enumerate(SECRET_LOCATIONS)}
        return sorted(resolved, key=lambda loc: order[loc.name])

    # -- progress -----------------------------------------------------------

    async def _load_progress(self, db: AsyncSession) -> dict[str, dict[str, Any]]:
        row = (
            await execute_unscoped(
                db,
                select(PlatformSetting).where(
                    PlatformSetting.key == PROGRESS_SETTING_KEY
                ),
            )
        ).scalar_one_or_none()
        if row is None or not isinstance(row.value, dict):
            return {}
        return {
            str(key): dict(value)
            for key, value in row.value.items()
            if isinstance(value, dict)
        }

    async def _save_progress(
        self, db: AsyncSession, progress: dict[str, dict[str, Any]]
    ) -> None:
        row = (
            await execute_unscoped(
                db,
                select(PlatformSetting).where(
                    PlatformSetting.key == PROGRESS_SETTING_KEY
                ),
            )
        ).scalar_one_or_none()
        if row is None:
            row = PlatformSetting(
                id=uuid.uuid4(),
                key=PROGRESS_SETTING_KEY,
                description=(
                    "Resumable tenant secret backfill cursor and counts "
                    "(operator CLI only; no secret values)"
                ),
                category=PlatformSettingCategory.platform,
                is_tenant_agnostic=True,
            )
            db.add(row)
        row.value = progress

    # -- per-location loops -------------------------------------------------

    async def _backfill_location(
        self,
        db: AsyncSession,
        location: SecretLocation,
        *,
        dry_run: bool,
        after: str | None,
        progress: dict[str, dict[str, Any]],
    ) -> LocationBackfillResult:
        location_key = f"{location.table}.{location.column}"
        result = LocationBackfillResult(
            location=location_key,
            name=location.name,
            dry_run=dry_run,
        )
        entry = progress.get(location_key, {})
        base_processed = int(entry.get("processed", 0))
        base_converted = int(entry.get("converted", 0))
        base_skipped = int(entry.get("skipped", 0))
        base_failed = int(entry.get("failed", 0))
        cursor = self._parse_cursor(after) if after else self._parse_cursor(
            entry.get("last_processed_id")
        )
        table = _table(location.table)
        blob_column = _oauth_blob_column(location)

        while True:
            stmt = _batch_rows(location, cursor, self._batch_size)
            rows = (await execute_unscoped(db, stmt)).all()
            if not rows:
                result.complete = True
                break

            for row in rows:
                record_id = row[0]
                tenant_id = _as_tenant_uuid(row[1])
                value = row[2]
                blob = row[3] if blob_column else None
                try:
                    changed, blob_cleared = await self._convert_row(
                        db,
                        location,
                        table,
                        record_id,
                        tenant_id,
                        value,
                        blob,
                        blob_column=blob_column,
                        dry_run=dry_run,
                    )
                except SecretProtectionError as exc:
                    result.failed += 1
                    logger.warning(
                        "Secret backfill failed for %s record=%s tenant=%s: %s",
                        location_key,
                        record_id,
                        tenant_id,
                        redact_secrets(str(exc)),
                    )
                except Exception as exc:  # noqa: BLE001 - per-row isolation
                    result.failed += 1
                    logger.warning(
                        "Secret backfill error for %s record=%s tenant=%s: %s",
                        location_key,
                        record_id,
                        tenant_id,
                        redact_secrets(str(exc)),
                    )
                else:
                    if changed:
                        result.converted += 1
                        if blob_cleared:
                            result.plaintext_blobs_cleared += 1
                    else:
                        result.skipped += 1

            result.processed += len(rows)
            cursor = rows[-1][0]
            result.next_cursor = str(cursor)
            if not dry_run:
                progress[location_key] = {
                    "last_processed_id": str(cursor),
                    "processed": base_processed + result.processed,
                    "converted": base_converted + result.converted,
                    "skipped": base_skipped + result.skipped,
                    "failed": base_failed + result.failed,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                await self._save_progress(db, progress)
                await db.flush()
                if self._commit:
                    await db.commit()

            if len(rows) < self._batch_size:
                result.complete = True
                break

        if not dry_run:
            progress.setdefault(location_key, {})["complete"] = result.complete
        return result

    @staticmethod
    def _parse_cursor(value: Any) -> uuid.UUID | None:
        if not value:
            return None
        if isinstance(value, uuid.UUID):
            return value
        try:
            return uuid.UUID(str(value))
        except (ValueError, AttributeError):
            return None

    async def _convert_row(
        self,
        db: AsyncSession,
        location: SecretLocation,
        table,
        record_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        value: Any,
        blob: Any,
        *,
        blob_column: str | None,
        dry_run: bool,
    ) -> tuple[bool, bool]:
        """Convert one row.

        Returns ``(changed, blob_cleared)``. ``changed`` is True when a write
        would be / is needed; ``blob_cleared`` is True only when a plaintext
        OAuth client secret was removed from the JSON blob.
        """
        context = build_secret_context(
            location.table, location.column, record_id, tenant_id
        )

        if blob_column is not None:
            blob_secret = (
                blob.get(LEGACY_CLIENT_SECRET_KEY)
                if isinstance(blob, Mapping)
                else None
            )
            if isinstance(blob_secret, str) and blob_secret:
                if dry_run:
                    return True, True
                new_protected = value
                if not (isinstance(value, str) and value.strip()):
                    new_protected = await get_vault().encrypt_scoped(
                        blob_secret, context, db
                    )
                elif isinstance(new_protected, str) and new_protected.strip():
                    # A legacy/plaintext protected copy is upgraded in the
                    # same pass so the location reaches the envelope state.
                    new_protected, _ = await reprotect_value(
                        new_protected, context, db
                    )
                await self._write(
                    db, table, location.column, record_id, new_protected
                )
                await self._write(
                    db,
                    table,
                    blob_column,
                    record_id,
                    _blob_without_secret(blob),
                )
                return True, True

        classification, _plaintext = classify_value(value)
        if classification == EMPTY:
            return False, False

        if dry_run:
            if classification == ENVELOPE:
                envelope = EnvelopeCipher.parse(value)
                return envelope.scope_token != context.scope_token, False
            return classification in (LEGACY, PLAINTEXT_SUSPECT), False

        new_value, changed = await reprotect_value(value, context, db)
        if changed:
            await self._write(db, table, location.column, record_id, new_value)
        return changed, False

    @staticmethod
    async def _write(
        db: AsyncSession, table, column: str, record_id: uuid.UUID, value: Any
    ) -> None:
        await db.execute(
            table.update().where(table.c.id == record_id).values({column: value})
        )

    # -- address sanitiser --------------------------------------------------

    async def _sanitize_addresses(
        self, db: AsyncSession, *, dry_run: bool
    ) -> list[AddressBackfillResult]:
        results: list[AddressBackfillResult] = []
        for name, table_name, column in ADDRESS_LOCATIONS:
            table = _table(table_name)
            if column not in table.c:
                continue
            result = AddressBackfillResult(location=f"{table_name}.{column}")
            rows = (
                await execute_unscoped(
                    db,
                    select(table.c.id, table.c[column]).where(
                        table.c[column].isnot(None)
                    ),
                )
            ).all()
            for record_id, url in rows:
                if not isinstance(url, str) or not url.strip():
                    continue
                result.scanned += 1
                sanitized = reject_or_strip_embedded_credentials(
                    url, mode="strip"
                )
                if not sanitized:
                    continue
                if not dry_run:
                    await self._write(db, table, column, record_id, sanitized.url)
                result.sanitized += 1
            results.append(result)
        return results


async def run_backfill(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    locations: Iterable[str] | None = None,
    after: str | None = None,
    commit: bool = True,
) -> BackfillRunResult:
    """Convenience wrapper used by the CLI and tests."""
    return await BackfillService(batch_size=batch_size, commit=commit).run(
        db,
        dry_run=dry_run,
        locations=locations,
        after=after,
    )


async def reprotect_tenant_secrets(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    batch_size: int = 500,
    commit: bool = False,
) -> dict[str, Any]:
    """Re-protect secrets adopted into *tenant_id* (Phase 4.7).

    Called from tenant adoption after legacy rows have been re-homed. For
    every envelope-protected location the rows now owned by ``tenant_id`` are
    walked; a value already bound to that tenant scope is skipped
    (idempotent), while a platform-scope envelope or legacy ciphertext is
    re-sealed under the tenant's key and AAD binding.

    Returns a value-free summary::

        {"converted": n, "skipped": n, "failed": n,
         "locations": {"<table.column>": {"converted": n, ...}}}

    Never raises for a single unreadable value: a protection failure is
    counted and logged (redacted) so adoption itself still completes.
    """
    summary: dict[str, Any] = {
        "tenant_id": str(tenant_id),
        "converted": 0,
        "skipped": 0,
        "failed": 0,
        "locations": {},
    }

    for location in SECRET_LOCATIONS:
        if location.protection is not SecretProtectionClass.envelope:
            continue
        table = _table(location.table)
        counts = {"converted": 0, "skipped": 0, "failed": 0}
        cursor: uuid.UUID | None = None
        while True:
            stmt = _scope_select(location).where(
                _tenant_expr(location) == tenant_id,
                table.c[location.column].isnot(None),
            )
            if cursor is not None:
                stmt = stmt.where(table.c.id > cursor)
            rows = (
                await execute_unscoped(
                    db, stmt.order_by(table.c.id).limit(batch_size)
                )
            ).all()
            if not rows:
                break
            for row in rows:
                record_id, _row_tenant, value = row[0], row[1], row[2]
                if not isinstance(value, str) or not value.strip():
                    counts["skipped"] += 1
                    continue
                context = build_secret_context(
                    location.table, location.column, record_id, tenant_id
                )
                try:
                    new_value, changed = await reprotect_value(value, context, db)
                    if changed:
                        await db.execute(
                            table.update()
                            .where(table.c.id == record_id)
                            .values({location.column: new_value})
                        )
                        counts["converted"] += 1
                    else:
                        counts["skipped"] += 1
                except SecretProtectionError as exc:
                    counts["failed"] += 1
                    logger.warning(
                        "Adoption re-protection failed for %s record=%s "
                        "tenant=%s: %s",
                        f"{location.table}.{location.column}",
                        record_id,
                        tenant_id,
                        redact_secrets(str(exc)),
                    )
            cursor = rows[-1][0]
            if commit:
                await db.commit()
            if len(rows) < batch_size:
                break
        summary["locations"][f"{location.table}.{location.column}"] = counts
        summary["converted"] += counts["converted"]
        summary["skipped"] += counts["skipped"]
        summary["failed"] += counts["failed"]

    return summary
