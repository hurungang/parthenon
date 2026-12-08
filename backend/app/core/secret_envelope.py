"""Versioned, AAD-bound AES-256-GCM envelope ciphertext.

Envelope contract (format version 1)
------------------------------------

::

    phnv1$<scope>$<dkv>$<kekg>$<base64url(nonce | ciphertext | tag)>

* ``phnv1``  — literal format marker. Anything that does not start with
  ``phnv1$`` is **not** an envelope (legacy single-key ciphertext or plaintext)
  and can never be parsed as one. A value starting with ``phnv`` but an
  unknown version is rejected as corrupt rather than treated as legacy.
* ``scope``  — protection scope: ``p`` for the platform scope (rows with no
  tenant assignment) or ``t:<tenant_uuid>`` for a tenant.
* ``dkv``    — integer data-key version recorded so decryption selects the
  generation that produced the value.
* ``kekg``   — identifier of the external master key (KEK) generation that
  wrapped the data key. Must not contain ``$`` and is at most 64 characters.
* payload    — URL-safe base64 (no padding) of ``nonce(12) | ciphertext | tag(16)``.

Additional authenticated data (AAD) is the UTF-8 encoding of::

    phn-secret|<scope>|<table>|<column>|<record_id>

so a value cannot be replayed into another tenant, table, column, or record.
The AES-256-GCM nonce is a fresh 12 random bytes per encryption; the data key
is 32 random bytes.

Legacy compatibility
--------------------

Values written by the pre-envelope single-key vault are base64 of
``nonce(12) | ciphertext | tag`` with **no** AAD and a key derived by
truncating/zero-padding the configured vault key to 32 bytes. That legacy
format is still readable here (and only here) so a mixed estate never errors;
legacy decryption deliberately does not require a :class:`SecretContext`.
"""
from __future__ import annotations

import base64
import binascii
import os
import uuid
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

#: Envelope format marker.
ENVELOPE_FORMAT_MARKER = "phnv1"
#: Envelope field separator.
ENVELOPE_SEPARATOR = "$"
#: AAD domain separator.
AAD_PREFIX = "phn-secret"
#: Platform-scope token inside envelopes and AAD.
PLATFORM_SCOPE_TOKEN = "p"
#: Tenant-scope token prefix inside envelopes and AAD.
TENANT_SCOPE_PREFIX = "t:"
#: AES-GCM nonce length in bytes.
NONCE_LENGTH = 12
#: AES-GCM authentication tag length in bytes.
TAG_LENGTH = 16
#: Required data-key length for AES-256.
DATA_KEY_LENGTH = 32
#: Maximum length of the KEK generation identifier (matches the key table column).
KEY_GENERATION_MAX_LENGTH = 64


# ---------------------------------------------------------------------------
# Typed protection errors — never carry plaintext or key material
# ---------------------------------------------------------------------------


class SecretProtectionError(Exception):
    """Base class for every typed secret-protection failure.

    Messages name the location and the cause only. They must never contain a
    plaintext value, ciphertext payload, or key material.
    """


class SecretBindingError(SecretProtectionError):
    """AAD / scope / location / record binding verification failed.

    Raised when an envelope is moved to another tenant, table, column, or
    record, or when its authentication tag does not verify (the AES-GCM tag
    cannot distinguish a wrong binding from a tampered ciphertext).
    """


class SecretCorruptionError(SecretProtectionError):
    """The stored value is structurally corrupt, truncated, or unparseable."""


class SecretKeyUnavailableError(SecretProtectionError):
    """A required master key or data key generation could not be obtained."""


class SecretLegacyFormatError(SecretProtectionError):
    """The value is not an envelope (legacy single-key ciphertext or plaintext)."""


# ---------------------------------------------------------------------------
# Scope helpers
# ---------------------------------------------------------------------------


def scope_token_for_tenant(tenant_id: uuid.UUID | None) -> str:
    """Return the envelope/AAD scope token for a tenant id (``None`` = platform)."""
    if tenant_id is None:
        return PLATFORM_SCOPE_TOKEN
    if not isinstance(tenant_id, uuid.UUID):
        raise TypeError("tenant_id must be a uuid.UUID or None")
    return f"{TENANT_SCOPE_PREFIX}{tenant_id}"


def tenant_id_from_scope_token(token: str) -> uuid.UUID | None:
    """Parse a scope token, returning the tenant id (or ``None`` for platform).

    Raises :class:`SecretCorruptionError` for anything that is not exactly
    ``p`` or ``t:<canonical uuid>``.
    """
    if token == PLATFORM_SCOPE_TOKEN:
        return None
    if isinstance(token, str) and token.startswith(TENANT_SCOPE_PREFIX):
        raw = token[len(TENANT_SCOPE_PREFIX) :]
        try:
            tenant_id = uuid.UUID(raw)
        except (ValueError, AttributeError, TypeError) as exc:
            raise SecretCorruptionError(
                "secret envelope has a malformed tenant scope"
            ) from exc
        if str(tenant_id) != raw:
            raise SecretCorruptionError("secret envelope has a non-canonical tenant scope")
        return tenant_id
    raise SecretCorruptionError("secret envelope has an unknown scope token")


# ---------------------------------------------------------------------------
# Secret context — the AAD tuple
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SecretContext:
    """The AAD tuple a protected value is bound to.

    ``tenant_id=None`` selects the platform scope. ``record_id`` is the owning
    row identifier as a string (the value is known before the row is flushed,
    or read back from the persisted row).
    """

    tenant_id: uuid.UUID | None
    table: str
    column: str
    record_id: str

    def __post_init__(self) -> None:
        if self.tenant_id is not None and not isinstance(self.tenant_id, uuid.UUID):
            raise TypeError("SecretContext.tenant_id must be a uuid.UUID or None")
        for field_name in ("table", "column", "record_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"SecretContext.{field_name} must be a non-empty string")
            if "|" in value:
                raise ValueError(
                    f"SecretContext.{field_name} must not contain the AAD separator '|'"
                )

    @property
    def scope_token(self) -> str:
        """Envelope scope token for this context."""
        return scope_token_for_tenant(self.tenant_id)

    @property
    def location_key(self) -> str:
        """Stable ``table.column`` location key."""
        return f"{self.table}.{self.column}"

    def aad(self) -> bytes:
        """Return the UTF-8 AAD bytes bound into AES-GCM."""
        return build_aad(self)

    def __repr__(self) -> str:  # no secret material is ever present here
        return (
            f"SecretContext(tenant_id={self.tenant_id}, table={self.table!r}, "
            f"column={self.column!r}, record_id={self.record_id!r})"
        )


def build_aad(context: SecretContext) -> bytes:
    """Build the AAD byte string for a context."""
    return (
        f"{AAD_PREFIX}|{context.scope_token}|{context.table}|"
        f"{context.column}|{context.record_id}"
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Base64url helpers (no padding on the wire)
# ---------------------------------------------------------------------------


def b64url_encode(raw: bytes) -> str:
    """URL-safe base64 without padding (the wire encoding for envelopes)."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(encoded: str) -> bytes:
    """Decode URL-safe base64 without padding.

    Raises :class:`SecretCorruptionError` for invalid characters or padding.
    """
    padding = "=" * (-len(encoded) % 4)
    try:
        return base64.b64decode(encoded + padding, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SecretCorruptionError("secret envelope payload is not valid base64url") from exc


def _validate_key_generation(key_generation: str) -> str:
    if not isinstance(key_generation, str) or not key_generation.strip():
        raise ValueError("key generation identifier must be a non-empty string")
    if ENVELOPE_SEPARATOR in key_generation:
        raise ValueError("key generation identifier must not contain '$'")
    if len(key_generation) > KEY_GENERATION_MAX_LENGTH:
        raise ValueError(
            "key generation identifier must be at most "
            f"{KEY_GENERATION_MAX_LENGTH} characters"
        )
    return key_generation


def _validate_data_key_version(data_key_version: int) -> int:
    if not isinstance(data_key_version, int) or isinstance(data_key_version, bool):
        raise ValueError("data key version must be an integer")
    if data_key_version < 1:
        raise ValueError("data key version must be >= 1")
    return data_key_version


def _require_data_key(data_key: bytes) -> bytes:
    if not isinstance(data_key, (bytes, bytearray)) or len(data_key) != DATA_KEY_LENGTH:
        # Never echo the key material, only the expected length.
        raise ValueError(
            f"data key must be exactly {DATA_KEY_LENGTH} bytes for AES-256"
        )
    return bytes(data_key)


# ---------------------------------------------------------------------------
# Parsed envelope
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CiphertextEnvelope:
    """A parsed ``phnv1`` envelope.

    ``__repr__`` deliberately omits the nonce and ciphertext payload.
    """

    scope_token: str
    data_key_version: int
    key_generation: str
    nonce: bytes
    ciphertext: bytes

    @property
    def format_version(self) -> int:
        """Envelope format version (always ``1`` for ``phnv1``)."""
        return 1

    @property
    def tenant_id(self) -> uuid.UUID | None:
        """Tenant id encoded in the scope, or ``None`` for the platform scope."""
        return tenant_id_from_scope_token(self.scope_token)

    @property
    def is_platform_scope(self) -> bool:
        """True when the envelope is bound to the platform scope."""
        return self.scope_token == PLATFORM_SCOPE_TOKEN

    def __repr__(self) -> str:
        return (
            f"CiphertextEnvelope(version=1, scope={self.scope_token!r}, "
            f"data_key_version={self.data_key_version}, "
            f"key_generation={self.key_generation!r})"
        )


# ---------------------------------------------------------------------------
# Cipher
# ---------------------------------------------------------------------------


class EnvelopeCipher:
    """Stateless envelope/AES-GCM primitive plus legacy-format compatibility.

    The cipher never loads keys itself: callers pass the already-unwrapped
    32-byte data key for each operation. The legacy single-key derivation is
    supplied at construction (see :meth:`from_settings`) so legacy values stay
    readable without a context.
    """

    def __init__(self, legacy_key: bytes) -> None:
        self._legacy_key = _require_data_key(legacy_key)

    @classmethod
    def from_settings(cls, settings: object | None = None) -> "EnvelopeCipher":
        """Build a cipher using the configured legacy vault key derivation.

        This mirrors the pre-envelope vault exactly: the configured value is
        UTF-8 encoded, truncated to 32 bytes, and zero padded when shorter.
        """
        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        raw = str(getattr(settings, "credential_vault_key", "") or "").encode("utf-8")
        legacy_key = raw[:DATA_KEY_LENGTH].ljust(DATA_KEY_LENGTH, b"\x00")
        return cls(legacy_key=legacy_key)

    # -- legacy format -----------------------------------------------------

    def legacy_encrypt(self, plaintext: str) -> str:
        """Encrypt using the legacy single-key format (no AAD, no envelope).

        Transitional only: every database call site migrates to scoped
        envelope encryption in Phase 3. Kept here so pre-envelope consumers
        and the certificate-authority environment key path keep working.
        """
        nonce = os.urandom(NONCE_LENGTH)
        ciphertext = AESGCM(self._legacy_key).encrypt(
            nonce, plaintext.encode("utf-8"), None
        )
        return base64.b64encode(nonce + ciphertext).decode("ascii")

    def legacy_decrypt(self, value: str) -> str:
        """Decrypt a legacy single-key value. Requires no context.

        Raises :class:`SecretCorruptionError` when the value is not a valid
        legacy ciphertext. Never echoes the value.
        """
        if not isinstance(value, str):
            raise SecretCorruptionError("legacy ciphertext must be a string")
        try:
            raw = base64.b64decode(value)
        except (binascii.Error, ValueError) as exc:
            raise SecretCorruptionError("legacy ciphertext is not valid base64") from exc
        if len(raw) < NONCE_LENGTH + TAG_LENGTH:
            raise SecretCorruptionError("legacy ciphertext is truncated")
        nonce, ciphertext = raw[:NONCE_LENGTH], raw[NONCE_LENGTH:]
        try:
            plaintext = AESGCM(self._legacy_key).decrypt(nonce, ciphertext, None)
        except InvalidTag as exc:
            raise SecretCorruptionError(
                "legacy ciphertext failed authentication with the configured key"
            ) from exc
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretCorruptionError("legacy plaintext is not valid UTF-8") from exc

    # -- envelope detection / parsing --------------------------------------

    @staticmethod
    def is_envelope(value: object) -> bool:
        """True only for a ``phnv1`` envelope string (legacy format is False)."""
        return isinstance(value, str) and value.startswith(
            f"{ENVELOPE_FORMAT_MARKER}{ENVELOPE_SEPARATOR}"
        )

    @classmethod
    def parse(cls, value: str) -> CiphertextEnvelope:
        """Parse and structurally validate an envelope.

        Raises :class:`SecretLegacyFormatError` when the value is not an
        envelope at all (legacy ciphertext/plaintext), and
        :class:`SecretCorruptionError` when it claims to be an envelope but is
        malformed, truncated, or an unsupported version.
        """
        if not isinstance(value, str):
            raise SecretLegacyFormatError("value is not a secret envelope")
        if not cls.is_envelope(value):
            if value.startswith("phnv"):
                raise SecretCorruptionError(
                    "secret envelope uses an unsupported format version"
                )
            raise SecretLegacyFormatError("value is not a secret envelope")

        parts = value.split(ENVELOPE_SEPARATOR)
        if len(parts) != 5:
            raise SecretCorruptionError("secret envelope is malformed")
        marker, scope_token, dkv_raw, key_generation, payload = parts
        if marker != ENVELOPE_FORMAT_MARKER:
            raise SecretCorruptionError("secret envelope uses an unsupported format version")

        # Validates the scope token form and canonical tenant uuid.
        tenant_id_from_scope_token(scope_token)

        try:
            data_key_version = int(dkv_raw)
        except (TypeError, ValueError) as exc:
            raise SecretCorruptionError(
                "secret envelope has a malformed data key version"
            ) from exc
        if data_key_version < 1:
            raise SecretCorruptionError("secret envelope has an invalid data key version")

        try:
            _validate_key_generation(key_generation)
        except ValueError as exc:
            raise SecretCorruptionError(
                "secret envelope has a malformed key generation identifier"
            ) from exc

        raw = b64url_decode(payload)
        if len(raw) < NONCE_LENGTH + TAG_LENGTH:
            raise SecretCorruptionError("secret envelope payload is truncated")
        nonce = raw[:NONCE_LENGTH]
        ciphertext = raw[NONCE_LENGTH:]
        return CiphertextEnvelope(
            scope_token=scope_token,
            data_key_version=data_key_version,
            key_generation=key_generation,
            nonce=nonce,
            ciphertext=ciphertext,
        )

    # -- envelope encrypt / decrypt ----------------------------------------

    def seal(
        self,
        plaintext: str,
        context: SecretContext,
        *,
        data_key: bytes,
        data_key_version: int,
        key_generation: str,
    ) -> str:
        """Encrypt ``plaintext`` into a ``phnv1`` envelope bound to ``context``."""
        if not isinstance(context, SecretContext):
            raise TypeError("context must be a SecretContext")
        if not isinstance(plaintext, str):
            raise TypeError("plaintext must be a string")
        key = _require_data_key(data_key)
        version = _validate_data_key_version(data_key_version)
        generation = _validate_key_generation(key_generation)

        nonce = os.urandom(NONCE_LENGTH)
        ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), context.aad())
        return ENVELOPE_SEPARATOR.join(
            (
                ENVELOPE_FORMAT_MARKER,
                context.scope_token,
                str(version),
                generation,
                b64url_encode(nonce + ciphertext),
            )
        )

    def open(
        self,
        envelope: CiphertextEnvelope,
        context: SecretContext,
        *,
        data_key: bytes,
    ) -> str:
        """Verify and decrypt an envelope for ``context``.

        Scope, AAD tuple, and data-key binding must all match; any mismatch
        raises :class:`SecretBindingError` before plaintext is produced.
        """
        if not isinstance(envelope, CiphertextEnvelope):
            raise TypeError("envelope must be a CiphertextEnvelope")
        if not isinstance(context, SecretContext):
            raise TypeError("context must be a SecretContext")
        if envelope.scope_token != context.scope_token:
            raise SecretBindingError(
                f"secret envelope scope does not match {context.location_key} binding"
            )
        key = _require_data_key(data_key)
        try:
            plaintext = AESGCM(key).decrypt(
                envelope.nonce, envelope.ciphertext, context.aad()
            )
        except InvalidTag as exc:
            raise SecretBindingError(
                "secret envelope authentication failed for "
                f"{context.location_key}; the value was tampered with or bound "
                "to a different tenant, location, or record"
            ) from exc
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretCorruptionError("secret envelope plaintext is not valid UTF-8") from exc
