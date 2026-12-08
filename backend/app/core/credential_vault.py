"""Compatibility façade over tenant-bound secret envelope encryption.

Historically this module exposed a single global AES-256 key. It now fronts
the ``encrypt-tenant-secrets`` design: every protected value is a
self-describing, tenant/platform-scope-bound envelope produced by
:class:`app.core.key_management.SecretEnvelopeService` (see
:mod:`app.core.secret_envelope` for the wire format).

Compatibility contract
----------------------

``get_vault()`` and ``CredentialVault()`` keep working so every existing
consumer compiles unchanged. Two modes exist during the Phase 1 -> Phase 3
migration window:

1. **Legacy / unscoped (synchronous, transitional).** A call with no
   ``context`` and no ``db`` reads or writes the legacy single-key format
   exactly as before. This keeps current database call sites and the
   certificate-authority environment-key path
   (``app/services/certificate_authority.py``) working until they migrate.
2. **Scoped envelope (awaitable).** Supplying ``context`` and ``db`` returns
   an awaitable that encrypts/decrypts a tenant/platform-bound envelope. This
   is the destination for every database call site; Phase 3 migrates them to
   ``await vault.encrypt(plaintext, context, db)`` /
   ``await vault.decrypt(value, context, db)``.

When ``context`` is omitted but ``db`` is supplied, the platform scope with
location ``unscoped/unscoped/-`` is used. A new-format operation without a
database session raises
:class:`~app.core.secret_envelope.SecretKeyUnavailableError` — the façade
never invents a key from nowhere.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.key_management import (
    ProtectionKeyManager,
    SecretEnvelopeService,
    TenantKeyStore,
)
from app.core.secret_envelope import (
    EnvelopeCipher,
    SecretBindingError,
    SecretContext,
    SecretKeyUnavailableError,
)

#: Platform-scope context for values that have no tenant or record binding
#: (certificate-authority environment key; any remaining unmigrated caller).
UNSCOPED_SECRET_CONTEXT = SecretContext(
    tenant_id=None,
    table="unscoped",
    column="unscoped",
    record_id="-",
)


class CredentialVault:
    """Tenant-aware secret protection façade.

    Credentials are never logged or returned in API responses. Decryption
    happens at call time only, inside Control Center.
    """

    def __init__(self) -> None:
        settings = get_settings()
        self._key_manager = ProtectionKeyManager.from_settings(settings)
        self._cipher = EnvelopeCipher.from_settings(settings)
        self._key_store = TenantKeyStore(self._key_manager)
        self._service = SecretEnvelopeService(
            self._cipher, self._key_store, self._key_manager
        )

    # ------------------------------------------------------------------
    # Public compatibility API
    # ------------------------------------------------------------------

    def encrypt(
        self,
        plaintext: str,
        context: SecretContext | None = None,
        db: AsyncSession | None = None,
    ) -> Any:
        """Encrypt ``plaintext``.

        Returns:
            ``str`` for the transitional unscoped/legacy path, or an awaitable
            resolving to the envelope string when ``context``/``db`` are used.
        """
        if context is not None and not isinstance(context, SecretContext):
            raise TypeError("context must be a SecretContext or None")

        if context is None and db is None:
            # Transitional legacy write. Phase 3 migrates every database call
            # site to pass (context, db) and this branch is retired.
            return self._cipher.legacy_encrypt(plaintext)

        if db is None:
            raise SecretKeyUnavailableError(
                "a database session is required to encrypt a scoped secret"
            )
        return self._service.encrypt(
            plaintext, context or UNSCOPED_SECRET_CONTEXT, db
        )

    def decrypt(
        self,
        value: str,
        context: SecretContext | None = None,
        db: AsyncSession | None = None,
    ) -> Any:
        """Decrypt ``value``.

        Legacy single-key values decrypt synchronously and need no context.
        Envelope values require a context and a database session and return an
        awaitable resolving to the plaintext.
        """
        if context is not None and not isinstance(context, SecretContext):
            raise TypeError("context must be a SecretContext or None")

        if not EnvelopeCipher.is_envelope(value):
            # Legacy single-key ciphertext (or a plaintext/unsupported value —
            # the legacy reader raises the typed corruption error for that).
            return self._cipher.legacy_decrypt(value)

        if db is None:
            raise SecretKeyUnavailableError(
                "a database session is required to decrypt envelope-protected secrets"
            )
        resolved_context = context or UNSCOPED_SECRET_CONTEXT
        return self._service.decrypt(value, resolved_context, db)

    # ------------------------------------------------------------------
    # Scoped helpers (explicit, always awaitable)
    # ------------------------------------------------------------------

    async def encrypt_scoped(
        self,
        plaintext: str,
        context: SecretContext,
        db: AsyncSession,
    ) -> str:
        """Always-awaitable scoped encryption (the Phase 3 target API)."""
        if not isinstance(context, SecretContext):
            raise SecretBindingError("a secret context is required to encrypt")
        return await self._service.encrypt(plaintext, context, db)

    async def decrypt_scoped(
        self,
        value: str,
        context: SecretContext,
        db: AsyncSession | None,
    ) -> str:
        """Always-awaitable scoped decryption (the Phase 3 target API)."""
        if not isinstance(context, SecretContext):
            raise SecretBindingError("a secret context is required to decrypt")
        return await self._service.decrypt(value, context, db)


# Singleton
_vault: CredentialVault | None = None


def get_vault() -> CredentialVault:
    """Return the singleton CredentialVault instance."""
    global _vault
    if _vault is None:
        _vault = CredentialVault()
    return _vault
