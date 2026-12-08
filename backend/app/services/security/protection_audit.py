"""Read-only protection audit over every registered secret location.

The audit is the operator's verification report **and** the single
machine-readable summary used by CI/operators. It classifies every row of
every registry location and reports **counts and location names only** —
never a secret value, a ciphertext fragment, or a key.

Classifications
---------------
``envelope``
    A ``phnv1$`` tenant/platform-bound envelope (the target state).
``legacy``
    Legacy single-key ciphertext (readable with the configured key, not yet
    re-expressed as an envelope).
``plaintext_suspect``
    A value that is neither an envelope nor a legacy ciphertext: either a
    plaintext secret still in a blob/column, or an OAuth blob that still
    carries a plaintext ``client_secret``.
``unreadable``
    Ciphertext-shaped material that cannot be opened with the configured
    key (corrupt, truncated, or written under a different key).
``hashed``
    A one-way credential (password hash, API-key hash, invitation hash).
    Asserted, never encrypted.
``empty``
    The column is NULL/blank for that row.

Address findings report how many configured base addresses embed a
credential (userinfo or a credential-bearing query parameter). The report is
``ok`` only when no envelope location has ``legacy``/``plaintext_suspect``
rows and no address carries credentials.
"""
from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secret_envelope import (
    NONCE_LENGTH,
    TAG_LENGTH,
    EnvelopeCipher,
    SecretProtectionError,
)
from app.core.secret_registry import (
    SECRET_LOCATIONS,
    SecretLocation,
    SecretProtectionClass,
    SecretScopeOwner,
)
from app.core.url_sanitizer import reject_or_strip_embedded_credentials
import app.db.models  # noqa: F401  (populate Base.metadata for registry tables)
from app.db.session import Base
from app.db.tenant_scoping import execute_unscoped

logger = logging.getLogger(__name__)

#: Classification constants (stable strings for JSON/CI consumers).
ENVELOPE = "envelope"
LEGACY = "legacy"
PLAINTEXT_SUSPECT = "plaintext_suspect"
UNREADABLE = "unreadable"
HASHED = "hashed"
EMPTY = "empty"

CLASSIFICATIONS: tuple[str, ...] = (
    ENVELOPE,
    LEGACY,
    PLAINTEXT_SUSPECT,
    UNREADABLE,
    HASHED,
    EMPTY,
)

#: The JSON-blob key the confidential OAuth client secret used to live under.
LEGACY_CLIENT_SECRET_KEY = "client_secret"

#: Configured address columns scanned for embedded credentials.
#: (location name, table, column)
ADDRESS_LOCATIONS: tuple[tuple[str, str, str], ...] = (
    ("mcp_server_base_url", "mcp_servers", "base_url"),
    ("model_provider_api_base_url", "model_configs", "api_base_url"),
    ("decision_provider_base_url", "system_one_provider_configs", "base_url"),
)


def _legacy_cipher() -> EnvelopeCipher:
    return EnvelopeCipher.from_settings()


def _looks_like_legacy_ciphertext(value: str) -> bool:
    """True when *value* decodes as base64 with at least a nonce+tag."""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) >= NONCE_LENGTH + TAG_LENGTH


def classify_value(value: Any) -> tuple[str, str | None]:
    """Classify one stored value.

    Returns ``(classification, plaintext_or_None)``. The plaintext is only
    returned for a readable legacy value (used by callers that want to
    re-protect it); it is never included in audit output.
    """
    if value is None:
        return EMPTY, None
    if isinstance(value, str) and not value.strip():
        return EMPTY, None
    if not isinstance(value, str):
        # Non-text storage is unexpected for a registered secret column.
        return PLAINTEXT_SUSPECT, None
    if EnvelopeCipher.is_envelope(value):
        return ENVELOPE, None
    if value.startswith("phnv"):
        return UNREADABLE, None
    try:
        plaintext = _legacy_cipher().legacy_decrypt(value)
        return LEGACY, plaintext
    except SecretProtectionError:
        if _looks_like_legacy_ciphertext(value):
            return UNREADABLE, None
        return PLAINTEXT_SUSPECT, value


@dataclass
class LocationReport:
    """Value-free audit result for one registry location."""

    name: str
    table: str
    column: str
    model: str
    protection: str
    counts: dict[str, int] = field(
        default_factory=lambda: {name: 0 for name in CLASSIFICATIONS}
    )
    #: Rows whose OAuth blob still carries a plaintext client secret.
    plaintext_blob_rows: int = 0

    @property
    def location_key(self) -> str:
        return f"{self.table}.{self.column}"

    #: Alias used by the report consumers and tests.
    @property
    def location(self) -> str:
        return self.location_key

    @property
    def has_problems(self) -> bool:
        if self.protection != SecretProtectionClass.envelope.value:
            return False
        return (
            self.counts[LEGACY] > 0
            or self.counts[PLAINTEXT_SUSPECT] > 0
            or self.counts[UNREADABLE] > 0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "location": self.location_key,
            "model": self.model,
            "protection": self.protection,
            "counts": dict(self.counts),
            "plaintext_blob_rows": self.plaintext_blob_rows,
        }


@dataclass
class AddressFinding:
    """Value-free finding for a configured base address."""

    name: str
    location: str
    credential_bearing: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "location": self.location,
            "credential_bearing": self.credential_bearing,
        }


@dataclass
class ProtectionAuditReport:
    """Full verification report (value-free)."""

    locations: list[LocationReport] = field(default_factory=list)
    address_findings: list[AddressFinding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        if any(item.credential_bearing for item in self.address_findings):
            return False
        return not any(location.has_problems for location in self.locations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "verdict": "pass" if self.ok else "fail",
            "locations": [location.to_dict() for location in self.locations],
            "address_findings": [
                finding.to_dict() for finding in self.address_findings
            ],
        }


# ---------------------------------------------------------------------------
# Row selection (scope resolution mirrors the backfill)
# ---------------------------------------------------------------------------


def _table(name: str):
    return Base.metadata.tables[name]


def _location_select(location: SecretLocation, *extra_columns: Any):
    """Build ``(id, tenant_id, value, *extra)`` select for a location."""
    table = _table(location.table)
    value_col = table.c[location.column]

    if location.scope_owner in (
        SecretScopeOwner.tenant,
        SecretScopeOwner.platform,
    ):
        return select(
            table.c.id,
            table.c.get("tenant_id"),
            value_col,
            *extra_columns,
        )

    # via_parent (mcp_sessions -> mcp_servers, channel_properties -> channel)
    if location.table == "mcp_sessions":
        parent = _table("mcp_servers")
        join = table.join(parent, parent.c.id == table.c.server_id)
        return select(
            table.c.id,
            parent.c.tenant_id,
            value_col,
            *extra_columns,
        ).select_from(join)
    if location.table == "channel_properties":
        parent = _table("notification_channels")
        join = table.join(parent, parent.c.id == table.c.channel_id)
        return select(
            table.c.id,
            parent.c.tenant_id,
            value_col,
            *extra_columns,
        ).select_from(join)
    raise ValueError(
        f"unsupported via_parent location {location.table}.{location.column}"
    )


def _oauth_blob_column(location: SecretLocation) -> str | None:
    """The JSON blob carrying the legacy plaintext OAuth client secret.

    Only the protected OAuth client-secret column has a legacy blob source;
    ``mcp_sessions.encrypted_credentials`` is a separate location with no
    blob fallback.
    """
    if location.column != "encrypted_oauth_client_secret":
        return None
    if location.table == "mcp_servers":
        return "oauth_config"
    if location.table == "mcp_sessions":
        return "oauth_metadata"
    return None


def _blob_secret(blob: Any) -> str | None:
    if isinstance(blob, Mapping):
        secret = blob.get(LEGACY_CLIENT_SECRET_KEY)
        if isinstance(secret, str) and secret:
            return secret
    return None


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


class ProtectionAudit:
    """Read-only classifier over the canonical secret registry."""

    async def run(self, db: AsyncSession) -> ProtectionAuditReport:
        report = ProtectionAuditReport()
        for location in SECRET_LOCATIONS:
            report.locations.append(await self._audit_location(location, db))
        report.address_findings = await self._audit_addresses(db)
        return report

    async def _audit_location(
        self, location: SecretLocation, db: AsyncSession
    ) -> LocationReport:
        result = LocationReport(
            name=location.name,
            table=location.table,
            column=location.column,
            model=location.model,
            protection=location.protection.value,
        )
        if location.protection is SecretProtectionClass.hashed:
            # Hashed classes are asserted, not counted row-by-row: they are
            # never envelope-protected and never reversible.
            count = (await execute_unscoped(
                db, select(_table(location.table).c.id)
            )).all()
            result.counts[HASHED] = len(count)
            return result

        blob_column = _oauth_blob_column(location)
        if blob_column is not None:
            stmt = _location_select(
                location, _table(location.table).c[blob_column]
            )
            rows = (await execute_unscoped(db, stmt)).all()
            for _record_id, _tenant_id, value, blob in rows:
                blob_secret = _blob_secret(blob)
                if blob_secret:
                    result.counts[PLAINTEXT_SUSPECT] += 1
                    result.plaintext_blob_rows += 1
                    continue
                classification, _plaintext = classify_value(value)
                result.counts[classification] += 1
            return result

        stmt = _location_select(location)
        rows = (await execute_unscoped(db, stmt)).all()
        for _record_id, _tenant_id, value, *_extra in rows:
            classification, _plaintext = classify_value(value)
            result.counts[classification] += 1
        return result

    async def _audit_addresses(
        self, db: AsyncSession
    ) -> list[AddressFinding]:
        findings: list[AddressFinding] = []
        for name, table_name, column in ADDRESS_LOCATIONS:
            table = _table(table_name)
            if column not in table.c:
                continue
            rows = (await execute_unscoped(
                db, select(table.c[column]).where(table.c[column].isnot(None))
            )).scalars().all()
            bad = 0
            for url in rows:
                if not isinstance(url, str) or not url.strip():
                    continue
                if reject_or_strip_embedded_credentials(url, mode="strip"):
                    bad += 1
            findings.append(
                AddressFinding(
                    name=name,
                    location=f"{table_name}.{column}",
                    credential_bearing=bad,
                )
            )
        return findings


async def run_protection_audit(db: AsyncSession) -> ProtectionAuditReport:
    """Convenience wrapper used by the CLI and tests."""
    return await ProtectionAudit().run(db)
