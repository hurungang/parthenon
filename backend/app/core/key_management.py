"""Key management for tenant secret protection in Control Center.

Three collaborating pieces:

:class:`ProtectionKeyManager`
    Loads the operator-held external master key (KEK) from configuration,
    derives it with HKDF-SHA256, and wraps/unwraps 32-byte data keys with
    AAD binding. Key material is held in memory for the process lifetime only
    — never persisted, logged, or included in errors.

:class:`TenantKeyStore`
    Async access layer over the ``tenant_data_keys`` table. Returns the
    unwrapped data key for a tenant or the platform scope, lazily creating the
    wrapped row when absent, caching unwrapped keys in process memory with an
    explicit invalidation hook. Creation is race-safe across workers.

:class:`SecretEnvelopeService`
    Combines the key store and :class:`~app.core.secret_envelope.EnvelopeCipher`
    into ``encrypt``/``decrypt`` with scope/AAD verification and legacy-format
    read compatibility. All AES-GCM usage lives behind this service.

Only Control Center imports this module. Agent Runtime and Communication Hub
never hold a key and never decrypt.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secret_envelope import (
    DATA_KEY_LENGTH,
    NONCE_LENGTH,
    CiphertextEnvelope,
    EnvelopeCipher,
    SecretBindingError,
    SecretContext,
    SecretCorruptionError,
    SecretKeyUnavailableError,
    b64url_decode,
    b64url_encode,
    scope_token_for_tenant,
    tenant_id_from_scope_token,
)
from app.db.models.tenant_data_key import (
    TenantDataKey,
    TenantDataKeyScope,
    TenantDataKeyStatus,
)
from app.db.tenant_scoping import execute_unscoped

#: HKDF salt — fixed for the envelope scheme (not a secret).
KEK_HKDF_SALT = b"parthenon-secret-envelope-kek-v1"
#: HKDF info prefix; the active key identifier is appended per generation.
KEK_HKDF_INFO_PREFIX = b"phn-secret-kek|"
#: Marker for wrapped data-key material stored in the key table.
WRAPPED_KEY_MARKER = "phnwk1"
#: AAD prefix for data-key wrapping.
WRAP_AAD_PREFIX = b"phn-datakey"
#: Minimum external key length in bytes (AES-256 strength).
MINIMUM_KEK_BYTES = 32
#: Advisory-lock namespace for lazy key creation.
_ADVISORY_LOCK_NAMESPACE = "parthenon:tenant-data-key"


def _derive_kek(raw_key: str, key_id: str) -> bytes:
    """Derive a 32-byte KEK with HKDF-SHA256 for ``key_id``.

    The new envelope scheme is deliberately independent of the legacy
    truncate/zero-pad derivation, so the two can never collide.
    """
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=DATA_KEY_LENGTH,
        salt=KEK_HKDF_SALT,
        info=KEK_HKDF_INFO_PREFIX + key_id.encode("utf-8"),
    )
    return hkdf.derive(raw_key.encode("utf-8"))


def _validate_raw_key(raw_key: str | None, *, variable_name: str) -> str:
    if not raw_key:
        raise SecretKeyUnavailableError(
            f"{variable_name} is not configured; Control Center cannot protect secrets"
        )
    if len(raw_key.encode("utf-8")) < MINIMUM_KEK_BYTES:
        raise SecretKeyUnavailableError(
            f"{variable_name} must be at least {MINIMUM_KEK_BYTES} bytes"
        )
    return raw_key


def _validate_key_id(key_id: str, *, variable_name: str) -> str:
    if not isinstance(key_id, str) or not key_id.strip():
        raise SecretKeyUnavailableError(f"{variable_name} must not be empty")
    if "$" in key_id:
        raise SecretKeyUnavailableError(f"{variable_name} must not contain '$'")
    if len(key_id) > 64:
        raise SecretKeyUnavailableError(
            f"{variable_name} must be at most 64 characters"
        )
    return key_id


def _wrap_aad(*, scope: str, key_version: int, kek_generation: str) -> bytes:
    return b"|".join(
        (
            WRAP_AAD_PREFIX,
            scope.encode("utf-8"),
            str(key_version).encode("ascii"),
            kek_generation.encode("utf-8"),
        )
    )


class ProtectionKeyManager:
    """Loads the external master key and wraps/unwraps data keys.

    Construction rejects an absent or structurally invalid key so a
    misconfigured process fails before serving traffic. The manager never
    persists or logs key material.
    """

    def __init__(
        self,
        *,
        primary_key: str | None,
        key_id: str = "primary",
        previous_key: str | None = None,
        previous_key_id: str | None = None,
    ) -> None:
        raw_primary = _validate_raw_key(
            primary_key, variable_name="CREDENTIAL_VAULT_KEY"
        )
        self._key_id = _validate_key_id(
            key_id, variable_name="CREDENTIAL_VAULT_KEY_ID"
        )
        self._kek = _derive_kek(raw_primary, self._key_id)

        self._previous_key_id: str | None = None
        self._previous_kek: bytes | None = None
        if previous_key:
            resolved_previous_id = previous_key_id or f"{self._key_id}-previous"
            self._previous_key_id = _validate_key_id(
                resolved_previous_id,
                variable_name="CREDENTIAL_VAULT_KEY_PREVIOUS (identifier)",
            )
            if self._previous_key_id == self._key_id:
                raise SecretKeyUnavailableError(
                    "CREDENTIAL_VAULT_KEY_PREVIOUS must use a different key identifier"
                )
            self._previous_kek = _derive_kek(previous_key, self._previous_key_id)

    @classmethod
    def from_settings(cls, settings: Any | None = None) -> "ProtectionKeyManager":
        """Build the manager from Control Center settings."""
        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        previous_raw = getattr(settings, "credential_vault_key_previous", None)
        return cls(
            primary_key=getattr(settings, "credential_vault_key", None),
            key_id=getattr(settings, "credential_vault_key_id", None) or "primary",
            previous_key=previous_raw or None,
            previous_key_id=getattr(
                settings, "credential_vault_key_previous_id", None
            ),
        )

    @property
    def active_key_id(self) -> str:
        """Identifier of the active master-key generation."""
        return self._key_id

    @property
    def active_generation(self) -> str:
        """Generation recorded in envelopes and key rows (the active key id)."""
        return self._key_id

    @property
    def previous_key_id(self) -> str | None:
        """Identifier of the previous master key, if one is configured."""
        return self._previous_key_id

    @property
    def has_previous_key(self) -> bool:
        """True when a previous master key is available for unwrap/re-wrap."""
        return self._previous_kek is not None

    def _kek_for_generation(self, generation: str) -> bytes:
        if generation == self._key_id:
            return self._kek
        if self._previous_key_id is not None and generation == self._previous_key_id:
            assert self._previous_kek is not None  # guarded by construction
            return self._previous_kek
        raise SecretKeyUnavailableError(
            f"master key generation {generation!r} is not loaded"
        )

    def wrap_data_key(self, data_key: bytes, *, scope: str, key_version: int) -> str:
        """Wrap a data key with the active master key.

        The returned material records the active generation and is bound by
        AAD to ``(scope, key_version, generation)`` so it cannot be moved to
        another scope or generation.
        """
        if not isinstance(data_key, (bytes, bytearray)) or len(data_key) != DATA_KEY_LENGTH:
            raise ValueError(
                f"data key must be exactly {DATA_KEY_LENGTH} bytes for AES-256"
            )
        if not isinstance(scope, str) or not scope:
            raise ValueError("scope must be a non-empty scope token")
        # Validates canonical form ("p" or "t:<uuid>").
        tenant_id_from_scope_token(scope)
        if not isinstance(key_version, int) or key_version < 1:
            raise ValueError("key_version must be an integer >= 1")

        nonce = os.urandom(NONCE_LENGTH)
        aad = _wrap_aad(
            scope=scope,
            key_version=key_version,
            kek_generation=self._key_id,
        )
        ciphertext = AESGCM(self._kek).encrypt(nonce, bytes(data_key), aad)
        return f"{WRAPPED_KEY_MARKER}${self._key_id}${b64url_encode(nonce + ciphertext)}"

    def unwrap_data_key(
        self,
        wrapped: str,
        *,
        scope: str,
        key_version: int,
        kek_generation: str,
    ) -> bytes:
        """Unwrap data-key material recorded for ``kek_generation``.

        Raises :class:`SecretCorruptionError` for malformed material,
        :class:`SecretBindingError` when the embedded generation/scope/version
        does not match the request, and :class:`SecretKeyUnavailableError` when
        the generation is not loaded.
        """
        if not isinstance(wrapped, str) or not wrapped.startswith(
            f"{WRAPPED_KEY_MARKER}$"
        ):
            raise SecretCorruptionError("wrapped data key has an unknown format")
        parts = wrapped.split("$")
        if len(parts) != 3:
            raise SecretCorruptionError("wrapped data key is malformed")
        _marker, embedded_generation, payload = parts

        if embedded_generation != kek_generation:
            raise SecretBindingError(
                "wrapped data key generation does not match the requested generation"
            )
        tenant_id_from_scope_token(scope)
        if not isinstance(key_version, int) or key_version < 1:
            raise ValueError("key_version must be an integer >= 1")

        kek = self._kek_for_generation(kek_generation)
        raw = b64url_decode(payload)
        if len(raw) < NONCE_LENGTH + 16:
            raise SecretCorruptionError("wrapped data key is truncated")
        nonce, ciphertext = raw[:NONCE_LENGTH], raw[NONCE_LENGTH:]
        aad = _wrap_aad(
            scope=scope,
            key_version=key_version,
            kek_generation=kek_generation,
        )
        try:
            data_key = AESGCM(kek).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise SecretBindingError(
                "wrapped data key failed authentication; its scope, version, or "
                "generation binding does not match"
            ) from exc
        if len(data_key) != DATA_KEY_LENGTH:
            raise SecretCorruptionError(
                f"unwrapped data key must be {DATA_KEY_LENGTH} bytes"
            )
        return data_key


@dataclass(frozen=True, slots=True)
class LoadedDataKey:
    """An unwrapped data key plus the metadata needed to decrypt envelopes.

    ``repr`` never includes the key material.
    """

    key_row_id: uuid.UUID
    tenant_id: uuid.UUID | None
    scope_token: str
    key_version: int
    key_generation: str
    data_key: bytes = field(repr=False)

    @property
    def is_platform_scope(self) -> bool:
        return self.tenant_id is None

    def __repr__(self) -> str:
        return (
            f"LoadedDataKey(id={self.key_row_id}, scope={self.scope_token!r}, "
            f"key_version={self.key_version}, key_generation={self.key_generation!r})"
        )


class TenantKeyStore:
    """Reads, unwraps, and caches the active data key per protection scope.

    Only wrapped keys are persisted. Unwrapped keys live in process memory;
    :meth:`invalidate` drops them without a restart (used by rotation).
    Retired generations remain readable by version so rotation never breaks
    in-flight reads.
    """

    def __init__(self, key_manager: ProtectionKeyManager) -> None:
        self._key_manager = key_manager
        self._active_cache: dict[str, LoadedDataKey] = {}
        self._version_cache: dict[tuple[str, int], LoadedDataKey] = {}

    # -- public API ---------------------------------------------------------

    async def get_active_key(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> LoadedDataKey:
        """Return the active data key for a tenant (``None`` = platform scope).

        Lazily creates the wrapped key row when the scope has none. Creation
        is serialised per scope across workers (PostgreSQL advisory lock) and
        also tolerates a lost race via a unique-violation re-select.
        """
        loaded, _created = await self.ensure_active_key(tenant_id, db)
        return loaded

    async def ensure_active_key(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> tuple[LoadedDataKey, bool]:
        """Return the active data key and whether this call created it.

        Idempotent and race-safe: a scope that already has an active key is
        reported as not-created and no row is written.
        """
        scope_token = scope_token_for_tenant(tenant_id)
        cached = self._active_cache.get(scope_token)
        if cached is not None:
            return cached, False

        row = await self._select_active(tenant_id, db)
        created = False
        if row is None:
            row, created = await self._create_active_key(tenant_id, db)
        loaded = self._load_row(row)
        self._remember(loaded)
        return loaded, created

    async def find_active_key(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> LoadedDataKey | None:
        """Return the active data key for a scope, or ``None`` without creating one.

        Read-only sibling of :meth:`get_active_key` for dry-run/status paths.
        """
        scope_token = scope_token_for_tenant(tenant_id)
        cached = self._active_cache.get(scope_token)
        if cached is not None:
            return cached
        row = await self._select_active(tenant_id, db)
        if row is None:
            return None
        loaded = self._load_row(row)
        self._remember(loaded)
        return loaded

    async def get_key(
        self, tenant_id: uuid.UUID | None, key_version: int, db: AsyncSession
    ) -> LoadedDataKey:
        """Return a specific (possibly retired) data-key generation."""
        if not isinstance(key_version, int) or key_version < 1:
            raise ValueError("key_version must be an integer >= 1")
        scope_token = scope_token_for_tenant(tenant_id)
        cache_key = (scope_token, key_version)
        cached = self._version_cache.get(cache_key)
        if cached is not None:
            return cached

        stmt = select(TenantDataKey).where(
            self._tenant_filter(tenant_id),
            TenantDataKey.key_version == key_version,
        )
        result = await execute_unscoped(db, stmt)
        row = result.scalars().first()
        if row is None:
            raise SecretKeyUnavailableError(
                f"no data key version {key_version} exists for scope {scope_token!r}"
            )
        loaded = self._load_row(row)
        self._version_cache[cache_key] = loaded
        if row.status is TenantDataKeyStatus.active:
            self._active_cache[scope_token] = loaded
        return loaded

    async def begin_rotation(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> tuple[LoadedDataKey, int | None]:
        """Start a new data-key generation for a scope.

        Creates the next ``active`` key version and marks the previous active
        row ``rotating`` so in-flight envelopes (which carry their version)
        keep decrypting through :meth:`get_key` while the rotation run
        re-encrypts. The scope's cache is invalidated so subsequent writes use
        the new generation.

        Returns ``(new_active_key, previous_version)``. ``previous_version`` is
        ``None`` when the scope had no key yet (nothing to rotate). Serialised
        per scope with the same advisory lock used for lazy creation.
        """
        scope_token = scope_token_for_tenant(tenant_id)
        await self._acquire_scope_lock(db, scope_token)

        current_row = await self._select_active(tenant_id, db)
        if current_row is None:
            loaded, _created = await self._create_active_key(tenant_id, db)
            self.invalidate(tenant_id)
            return loaded, None

        previous_version = current_row.key_version

        # One active key per scope: demote the current row BEFORE inserting the
        # next active generation.
        await db.execute(
            update(TenantDataKey)
            .where(TenantDataKey.id == current_row.id)
            .values(status=TenantDataKeyStatus.rotating)
        )

        new_version = previous_version + 1
        data_key = os.urandom(DATA_KEY_LENGTH)
        wrapped = self._key_manager.wrap_data_key(
            data_key, scope=scope_token, key_version=new_version
        )
        values = {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "scope": (
                TenantDataKeyScope.platform
                if tenant_id is None
                else TenantDataKeyScope.tenant
            ),
            "key_version": new_version,
            "external_key_generation": self._key_manager.active_key_id,
            "wrapped_key_material": wrapped,
            "status": TenantDataKeyStatus.active,
        }
        await db.execute(insert(TenantDataKey.__table__).values(**values))

        new_row = await self._select_active(tenant_id, db)
        if new_row is None:  # pragma: no cover - defensive
            raise SecretKeyUnavailableError(
                f"could not create data key version {new_version} for scope "
                f"{scope_token!r}"
            )
        self.invalidate(tenant_id)
        loaded = self._load_row(new_row)
        self._remember(loaded)
        return loaded, previous_version

    async def retire_version(
        self, tenant_id: uuid.UUID | None, key_version: int, db: AsyncSession
    ) -> bool:
        """Mark a superseded data-key version ``retired``.

        Called only after a rotation run confirms every row moved to the new
        generation. Retired rows are retained (never deleted) so any straggler
        envelope still decrypts; this only changes lifecycle bookkeeping.
        """
        if not isinstance(key_version, int) or key_version < 1:
            raise ValueError("key_version must be an integer >= 1")
        result = await db.execute(
            update(TenantDataKey)
            .where(
                self._tenant_filter(tenant_id),
                TenantDataKey.key_version == key_version,
                TenantDataKey.status != TenantDataKeyStatus.retired,
            )
            .values(status=TenantDataKeyStatus.retired, retired_at=func.now())
        )
        self.invalidate(tenant_id)
        return bool(result.rowcount)

    def invalidate(self, tenant_id: uuid.UUID | None = None) -> None:
        """Drop cached unwrapped keys for one scope (``None`` = platform scope)."""
        scope_token = scope_token_for_tenant(tenant_id)
        self._active_cache.pop(scope_token, None)
        for cache_key in [
            key for key in self._version_cache if key[0] == scope_token
        ]:
            self._version_cache.pop(cache_key, None)

    def invalidate_all(self) -> None:
        """Drop every cached unwrapped key (e.g. after a configuration change)."""
        self._active_cache.clear()
        self._version_cache.clear()

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _tenant_filter(tenant_id: uuid.UUID | None) -> Any:
        if tenant_id is None:
            return TenantDataKey.tenant_id.is_(None)
        return TenantDataKey.tenant_id == tenant_id

    async def _select_active(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> TenantDataKey | None:
        stmt = select(TenantDataKey).where(
            self._tenant_filter(tenant_id),
            TenantDataKey.status == TenantDataKeyStatus.active,
        )
        # Key-store lookups are platform infrastructure: resolve the explicit
        # scope regardless of the session's data-plane tenant scope (a
        # platform-scope row has NULL tenant_id and must stay visible).
        result = await execute_unscoped(db, stmt)
        return result.scalars().first()

    async def _create_active_key(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> tuple[TenantDataKey, bool]:
        """Create the active key for a scope; returns ``(row, created)``."""
        scope_token = scope_token_for_tenant(tenant_id)
        await self._acquire_scope_lock(db, scope_token)

        # Another worker may have created the key while we waited.
        existing = await self._select_active(tenant_id, db)
        if existing is not None:
            return existing, False

        key_version = await self._next_key_version(tenant_id, db)
        data_key = os.urandom(DATA_KEY_LENGTH)
        wrapped = self._key_manager.wrap_data_key(
            data_key, scope=scope_token, key_version=key_version
        )
        scope = (
            TenantDataKeyScope.platform
            if tenant_id is None
            else TenantDataKeyScope.tenant
        )
        values = {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "scope": scope,
            "key_version": key_version,
            "external_key_generation": self._key_manager.active_key_id,
            "wrapped_key_material": wrapped,
            "status": TenantDataKeyStatus.active,
        }
        try:
            # Core insert (not ORM) so the tenant-scope flush stamping cannot
            # rewrite the platform scope's NULL tenant_id.
            if self._is_postgresql(db):
                # Savepoint keeps a lost unique-index race from poisoning the
                # caller's transaction (PostgreSQL aborts the transaction).
                async with db.begin_nested():
                    await db.execute(insert(TenantDataKey.__table__).values(**values))
            else:
                # SQLite/test dialects: pysqlite's legacy transaction handling
                # turns a savepoint release into an implicit commit, so insert
                # directly (single-writer semantics make the race harmless).
                await db.execute(insert(TenantDataKey.__table__).values(**values))
        except IntegrityError:
            existing = await self._select_active(tenant_id, db)
            if existing is None:  # pragma: no cover - defensive
                raise SecretKeyUnavailableError(
                    f"could not create a data key for scope {scope_token!r}"
                )
            return existing, False

        row = await self._select_active(tenant_id, db)
        if row is None:  # pragma: no cover - defensive
            raise SecretKeyUnavailableError(
                f"could not load the data key for scope {scope_token!r}"
            )
        return row, True

    async def _next_key_version(
        self, tenant_id: uuid.UUID | None, db: AsyncSession
    ) -> int:
        stmt = select(func.max(TenantDataKey.key_version)).where(
            self._tenant_filter(tenant_id)
        )
        current = (await execute_unscoped(db, stmt)).scalar()
        return int(current or 0) + 1

    async def _acquire_scope_lock(self, db: AsyncSession, scope_token: str) -> None:
        """Serialize lazy key creation per scope (PostgreSQL only).

        Other dialects (SQLite in tests) skip the advisory lock; the
        unique-index catch still makes creation safe there.
        """
        if not self._is_postgresql(db):
            return
        digest = hashlib.blake2b(
            f"{_ADVISORY_LOCK_NAMESPACE}|{scope_token}".encode("utf-8"),
            digest_size=8,
        ).digest()
        lock_key = int.from_bytes(digest, "big", signed=True)
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": lock_key},
        )

    @staticmethod
    def _is_postgresql(db: AsyncSession) -> bool:
        bind = getattr(db, "bind", None)
        return getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"

    def _load_row(self, row: TenantDataKey) -> LoadedDataKey:
        scope_token = scope_token_for_tenant(row.tenant_id)
        data_key = self._key_manager.unwrap_data_key(
            row.wrapped_key_material,
            scope=scope_token,
            key_version=row.key_version,
            kek_generation=row.external_key_generation,
        )
        return LoadedDataKey(
            key_row_id=row.id,
            tenant_id=row.tenant_id,
            scope_token=scope_token,
            key_version=row.key_version,
            key_generation=row.external_key_generation,
            data_key=data_key,
        )

    def _remember(self, loaded: LoadedDataKey) -> None:
        self._active_cache[loaded.scope_token] = loaded
        self._version_cache[(loaded.scope_token, loaded.key_version)] = loaded


class SecretEnvelopeService:
    """Scope-aware encrypt/decrypt combining the key store and the cipher.

    This is the only place AES-GCM is invoked for secret values. Failures are
    converted to typed :class:`~app.core.secret_envelope.SecretProtectionError`
    subclasses and never include plaintext or key material.
    """

    def __init__(
        self,
        cipher: EnvelopeCipher,
        key_store: TenantKeyStore,
        key_manager: ProtectionKeyManager,
    ) -> None:
        self._cipher = cipher
        self._key_store = key_store
        self._key_manager = key_manager

    @property
    def cipher(self) -> EnvelopeCipher:
        return self._cipher

    @property
    def key_store(self) -> TenantKeyStore:
        return self._key_store

    @property
    def key_manager(self) -> ProtectionKeyManager:
        return self._key_manager

    async def encrypt(
        self,
        plaintext: str,
        context: SecretContext,
        db: AsyncSession | None,
    ) -> str:
        """Encrypt ``plaintext`` into a scope-bound envelope.

        A database session is required: the data key is loaded/unwrapped
        through it. Callers must know the record identifier before the row is
        written (or use the already-assigned identifier).
        """
        if not isinstance(context, SecretContext):
            raise TypeError("context must be a SecretContext")
        if db is None:
            raise SecretKeyUnavailableError(
                "a database session is required to encrypt a scoped secret"
            )
        loaded = await self._key_store.get_active_key(context.tenant_id, db)
        return self._cipher.seal(
            plaintext,
            context,
            data_key=loaded.data_key,
            data_key_version=loaded.key_version,
            key_generation=loaded.key_generation,
        )

    async def decrypt(
        self,
        value: str,
        context: SecretContext | None,
        db: AsyncSession | None,
    ) -> str:
        """Decrypt an envelope or a legacy value.

        Envelopes require a matching context and a database session to load the
        recorded data-key generation. Legacy single-key values decrypt without
        either, so pre-envelope rows remain readable through rollout.
        """
        if not self._cipher.is_envelope(value):
            if isinstance(value, str) and value.startswith("phnv"):
                raise SecretCorruptionError(
                    "secret value uses an unsupported envelope format version"
                )
            # Legacy single-key format: the legacy reader converts its own
            # failures to typed errors and needs neither context nor db.
            return self._cipher.legacy_decrypt(value)

        if context is None:
            raise SecretBindingError(
                "a secret context is required to decrypt an envelope"
            )
        if db is None:
            raise SecretKeyUnavailableError(
                "a database session is required to decrypt envelope-protected secrets"
            )

        envelope: CiphertextEnvelope = self._cipher.parse(value)
        if envelope.scope_token != context.scope_token:
            raise SecretBindingError(
                f"secret envelope scope does not match {context.location_key} binding"
            )
        loaded = await self._key_store.get_key(
            context.tenant_id, envelope.data_key_version, db
        )
        if loaded.key_generation != envelope.key_generation:
            raise SecretBindingError(
                f"secret envelope key generation does not match {context.location_key} "
                "data key"
            )
        return self._cipher.open(envelope, context, data_key=loaded.data_key)


# ---------------------------------------------------------------------------
# Idempotent data-key seeding (platform scope + one key per tenant)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DataKeySeedingResult:
    """Outcome of :func:`seed_tenant_data_keys` — scope tokens only, no keys."""

    created_scopes: tuple[str, ...] = ()
    skipped_scopes: tuple[str, ...] = ()

    @property
    def created(self) -> int:
        """Number of scopes for which a new wrapped data key was created."""
        return len(self.created_scopes)

    @property
    def skipped(self) -> int:
        """Number of scopes that already had an active key."""
        return len(self.skipped_scopes)

    def __str__(self) -> str:
        return (
            f"data-key seeding: created={self.created} skipped={self.skipped} "
            f"(created scopes: {', '.join(self.created_scopes) or '-'})"
        )


async def seed_tenant_data_keys(
    db: AsyncSession,
    *,
    key_store: TenantKeyStore | None = None,
    tenant_ids: Sequence[uuid.UUID] | None = None,
) -> DataKeySeedingResult:
    """Ensure the platform key and one active data key per tenant exist.

    Idempotent and race-safe: scopes that already have an ``active`` key are
    skipped (never rewritten), and lazy creation serialises per scope with a
    PostgreSQL advisory lock plus a unique-violation re-select. Only the
    **wrapped** key material is persisted — the master key never leaves the
    process.

    Callable from startup and from the operator backfill command. The caller
    owns the transaction (flush happens per creation; commit when ready).
    """
    store = key_store or TenantKeyStore(ProtectionKeyManager.from_settings())

    if tenant_ids is None:
        # Platform infrastructure: enumerate every tenant regardless of any
        # request data-plane scope. Imported lazily to keep this module's
        # import graph small.
        from app.db.models.tenant import Tenant

        result = await execute_unscoped(
            db, select(Tenant.id).order_by(Tenant.id)
        )
        tenant_ids = tuple(result.scalars().all())

    created: list[str] = []
    skipped: list[str] = []
    for tenant_id in (None, *tenant_ids):
        loaded, was_created = await store.ensure_active_key(tenant_id, db)
        if was_created:
            created.append(loaded.scope_token)
        else:
            skipped.append(loaded.scope_token)

    return DataKeySeedingResult(
        created_scopes=tuple(created), skipped_scopes=tuple(skipped)
    )
