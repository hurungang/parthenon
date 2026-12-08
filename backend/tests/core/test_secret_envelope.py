"""Unit tests for tenant-bound secret envelope encryption.

Covers the Phase 1 contract end to end: envelope format and parsing, AAD
binding failures, tamper/corruption detection, master-key wrapping and
generations, the async key store/service (SQLite), legacy-format read
compatibility, and the ``get_vault()`` compatibility façade.
"""
from __future__ import annotations

import base64
import uuid

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select

from app.core.config import get_settings
from app.core.credential_vault import (
    UNSCOPED_SECRET_CONTEXT,
    CredentialVault,
    get_vault,
)
from app.core.key_management import (
    LoadedDataKey,
    ProtectionKeyManager,
    SecretEnvelopeService,
    TenantKeyStore,
)
from app.core.secret_envelope import (
    CiphertextEnvelope,
    EnvelopeCipher,
    SecretBindingError,
    SecretContext,
    SecretCorruptionError,
    SecretKeyUnavailableError,
    SecretLegacyFormatError,
    SecretProtectionError,
    b64url_decode,
    b64url_encode,
    scope_token_for_tenant,
    tenant_id_from_scope_token,
)
from app.db.models.tenant import Tenant
from app.db.models.tenant_data_key import (
    TenantDataKey,
    TenantDataKeyScope,
    TenantDataKeyStatus,
)

RAW_PRIMARY_KEY = "unit-test-primary-key-32-bytes-abcdefgh"
RAW_PREVIOUS_KEY = "unit-test-previous-key-32-bytes-zyxwvuts"
LEGACY_KEY = b"0123456789abcdef0123456789abcdef"

TENANT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
TENANT_B = uuid.UUID("22222222-2222-2222-2222-222222222222")
RECORD_ID = "33333333-3333-3333-3333-333333333333"

SENTINEL_SECRET = "sk-sentinel-super-secret-value-42"


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def key_manager() -> ProtectionKeyManager:
    return ProtectionKeyManager(primary_key=RAW_PRIMARY_KEY)


@pytest.fixture
def cipher() -> EnvelopeCipher:
    return EnvelopeCipher(legacy_key=LEGACY_KEY)


@pytest.fixture
def key_store(key_manager: ProtectionKeyManager) -> TenantKeyStore:
    return TenantKeyStore(key_manager)


@pytest.fixture
def service(
    cipher: EnvelopeCipher,
    key_store: TenantKeyStore,
    key_manager: ProtectionKeyManager,
) -> SecretEnvelopeService:
    return SecretEnvelopeService(cipher, key_store, key_manager)


def make_context(
    tenant_id: uuid.UUID | None = TENANT_A,
    *,
    table: str = "model_configs",
    column: str = "encrypted_api_key",
    record_id: str = RECORD_ID,
) -> SecretContext:
    return SecretContext(
        tenant_id=tenant_id, table=table, column=column, record_id=record_id
    )


async def make_tenant(db, slug: str) -> Tenant:
    tenant = Tenant(name=f"Tenant {slug}", slug=slug, is_system_tenant=False)
    db.add(tenant)
    await db.flush()
    return tenant


def flip_last_field_byte(value: str) -> str:
    """Flip one bit in the payload of an envelope or wrapped data key."""
    *head, payload = value.split("$")
    raw = bytearray(b64url_decode(payload))
    raw[-1] ^= 0x01  # tamper the last ciphertext/tag byte
    return "$".join([*head, b64url_encode(bytes(raw))])


# ---------------------------------------------------------------------------
# Cipher: envelope format, round-trip, binding
# ---------------------------------------------------------------------------


class TestEnvelopeCipher:
    def test_round_trip(self, cipher: EnvelopeCipher) -> None:
        context = make_context()
        data_key = b"k" * 32
        envelope = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        parsed = cipher.parse(envelope)
        assert cipher.open(parsed, context, data_key=data_key) == SENTINEL_SECRET

    def test_platform_scope_round_trip(self, cipher: EnvelopeCipher) -> None:
        context = make_context(tenant_id=None)
        data_key = b"p" * 32
        envelope = cipher.seal(
            "platform-value",
            context,
            data_key=data_key,
            data_key_version=3,
            key_generation="primary",
        )
        assert cipher.parse(envelope).is_platform_scope
        assert cipher.open(cipher.parse(envelope), context, data_key=data_key) == (
            "platform-value"
        )

    @pytest.mark.parametrize(
        "plaintext",
        [
            "",
            "pässwörd-üñíçødé-🔐-🧪",
            '{"api_key": "sk-json", "nested": {"refresh_token": "r"}}',
            "x" * 8192,
        ],
        ids=["empty", "unicode-emoji", "json-payload", "multi-kilobyte"],
    )
    def test_round_trip_breadth(self, cipher: EnvelopeCipher, plaintext) -> None:
        """S1 — byte-identical round-trip for awkward real-world values."""
        context = make_context()
        data_key = b"k" * 32
        envelope = cipher.seal(
            plaintext,
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        assert (
            cipher.open(cipher.parse(envelope), context, data_key=data_key)
            == plaintext
        )

    def test_same_plaintext_seals_differently(self, cipher: EnvelopeCipher) -> None:
        """S2 — a fresh nonce makes two envelopes differ, both decryptable."""
        context = make_context()
        data_key = b"k" * 32
        first = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        second = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        assert first != second
        assert cipher.open(cipher.parse(first), context, data_key=data_key) == (
            SENTINEL_SECRET
        )
        assert cipher.open(cipher.parse(second), context, data_key=data_key) == (
            SENTINEL_SECRET
        )

    def test_envelope_format_and_version(self, cipher: EnvelopeCipher) -> None:
        context = make_context()
        envelope = cipher.seal(
            "x",
            context,
            data_key=b"k" * 32,
            data_key_version=7,
            key_generation="primary",
        )
        marker, scope, dkv, kekg, payload = envelope.split("$")
        assert marker == "phnv1"
        assert scope == f"t:{TENANT_A}"
        assert dkv == "7"
        assert kekg == "primary"
        assert payload and "=" not in payload
        raw = b64url_decode(payload)
        assert len(raw) >= 12 + 16  # nonce + tag
        parsed = cipher.parse(envelope)
        assert isinstance(parsed, CiphertextEnvelope)
        assert parsed.format_version == 1
        assert parsed.tenant_id == TENANT_A
        assert parsed.data_key_version == 7
        assert parsed.key_generation == "primary"

    def test_envelope_repr_does_not_expose_payload(self, cipher: EnvelopeCipher) -> None:
        context = make_context()
        envelope = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=b"k" * 32,
            data_key_version=1,
            key_generation="primary",
        )
        parsed = cipher.parse(envelope)
        assert SENTINEL_SECRET not in repr(parsed)
        assert envelope.split("$")[-1] not in repr(parsed)

    def test_parse_rejects_legacy_value(self, cipher: EnvelopeCipher) -> None:
        legacy = cipher.legacy_encrypt("legacy-value")
        assert EnvelopeCipher.is_envelope(legacy) is False
        with pytest.raises(SecretLegacyFormatError):
            cipher.parse(legacy)

    def test_unsupported_version_is_corruption_not_legacy(
        self, cipher: EnvelopeCipher
    ) -> None:
        with pytest.raises(SecretCorruptionError):
            cipher.parse("phnv2$p$1$primary$AAAA")

    def test_truncated_envelope_is_corruption(self, cipher: EnvelopeCipher) -> None:
        context = make_context()
        envelope = cipher.seal(
            "x",
            context,
            data_key=b"k" * 32,
            data_key_version=1,
            key_generation="primary",
        )
        truncated_payload = envelope.split("$")[4][:8]
        truncated = "$".join(envelope.split("$")[:4] + [truncated_payload])
        with pytest.raises(SecretCorruptionError):
            cipher.parse(truncated)

    def test_malformed_field_count_is_corruption(self, cipher: EnvelopeCipher) -> None:
        with pytest.raises(SecretCorruptionError):
            cipher.parse("phnv1$p$1$primary")

    def test_malformed_base64_payload_is_corruption(
        self, cipher: EnvelopeCipher
    ) -> None:
        with pytest.raises(SecretCorruptionError):
            cipher.parse("phnv1$p$1$primary$not*valid*base64url!")

    def test_empty_secret_round_trips(self, cipher: EnvelopeCipher) -> None:
        """An empty string is a real (configured) value, not "unset"."""
        context = make_context()
        data_key = b"k" * 32
        envelope = cipher.seal(
            "",
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        assert cipher.open(cipher.parse(envelope), context, data_key=data_key) == ""

    def test_non_canonical_tenant_scope_is_corruption(
        self, cipher: EnvelopeCipher
    ) -> None:
        with pytest.raises(SecretCorruptionError):
            cipher.parse("phnv1$t:not-a-uuid$1$primary$AAAA")

    def test_tampered_ciphertext_fails_authentication(
        self, cipher: EnvelopeCipher
    ) -> None:
        context = make_context()
        data_key = b"k" * 32
        envelope = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        with pytest.raises(SecretBindingError) as excinfo:
            cipher.open(
                cipher.parse(flip_last_field_byte(envelope)), context, data_key=data_key
            )
        assert SENTINEL_SECRET not in str(excinfo.value)

    def test_wrong_tenant_fails_with_binding_error(
        self, cipher: EnvelopeCipher
    ) -> None:
        data_key = b"k" * 32
        envelope = cipher.seal(
            SENTINEL_SECRET,
            make_context(TENANT_A),
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        with pytest.raises(SecretBindingError):
            cipher.open(cipher.parse(envelope), make_context(TENANT_B), data_key=data_key)

    @pytest.mark.parametrize(
        "table,column,record_id",
        [
            ("model_configs", "encrypted_api_key", "44444444-4444-4444-4444-444444444444"),
            ("other_table", "encrypted_api_key", RECORD_ID),
            ("model_configs", "other_column", RECORD_ID),
        ],
        ids=["wrong-record", "wrong-table", "wrong-column"],
    )
    def test_wrong_location_fails_with_binding_error(
        self, cipher: EnvelopeCipher, table: str, column: str, record_id: str
    ) -> None:
        data_key = b"k" * 32
        envelope = cipher.seal(
            SENTINEL_SECRET,
            make_context(),
            data_key=data_key,
            data_key_version=1,
            key_generation="primary",
        )
        other = SecretContext(
            tenant_id=TENANT_A, table=table, column=column, record_id=record_id
        )
        with pytest.raises(SecretBindingError):
            cipher.open(cipher.parse(envelope), other, data_key=data_key)

    def test_wrong_data_key_fails(self, cipher: EnvelopeCipher) -> None:
        context = make_context()
        envelope = cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=b"k" * 32,
            data_key_version=1,
            key_generation="primary",
        )
        with pytest.raises(SecretBindingError):
            cipher.open(cipher.parse(envelope), context, data_key=b"z" * 32)

    def test_context_rejects_aad_separator(self) -> None:
        with pytest.raises(ValueError):
            SecretContext(
                tenant_id=TENANT_A,
                table="model_configs",
                column="encrypted_api_key",
                record_id="a|b",
            )

    def test_scope_token_helpers(self) -> None:
        assert scope_token_for_tenant(None) == "p"
        assert scope_token_for_tenant(TENANT_A) == f"t:{TENANT_A}"
        assert tenant_id_from_scope_token("p") is None
        assert tenant_id_from_scope_token(f"t:{TENANT_A}") == TENANT_A
        with pytest.raises(SecretCorruptionError):
            tenant_id_from_scope_token("tenant-a")


class TestLegacyFormat:
    def test_legacy_round_trip(self, cipher: EnvelopeCipher) -> None:
        encrypted = cipher.legacy_encrypt(SENTINEL_SECRET)
        assert EnvelopeCipher.is_envelope(encrypted) is False
        assert cipher.legacy_decrypt(encrypted) == SENTINEL_SECRET

    def test_legacy_derivation_matches_current_vault_behaviour(self) -> None:
        """A value written with today's truncate/zero-pad key still decrypts."""
        settings = get_settings()
        raw_key = settings.credential_vault_key.encode()[:32].ljust(32, b"\x00")
        nonce = b"\x00" * 12
        ciphertext = AESGCM(raw_key).encrypt(nonce, b"legacy-payload", None)
        stored = base64.b64encode(nonce + ciphertext).decode("ascii")
        assert EnvelopeCipher.from_settings(settings).legacy_decrypt(stored) == (
            "legacy-payload"
        )

    def test_legacy_invalid_ciphertext_raises_typed_error(
        self, cipher: EnvelopeCipher
    ) -> None:
        with pytest.raises(SecretCorruptionError):
            cipher.legacy_decrypt("not-valid-base64-or-ciphertext!!!")


# ---------------------------------------------------------------------------
# Protection key manager
# ---------------------------------------------------------------------------


class TestProtectionKeyManager:
    def test_wrap_unwrap_round_trip(self, key_manager: ProtectionKeyManager) -> None:
        data_key = b"d" * 32
        wrapped = key_manager.wrap_data_key(
            data_key, scope="p", key_version=1
        )
        assert wrapped.startswith("phnwk1$primary$")
        recovered = key_manager.unwrap_data_key(
            wrapped,
            scope="p",
            key_version=1,
            kek_generation=key_manager.active_generation,
        )
        assert recovered == data_key

    def test_active_key_identity_and_generation(
        self, key_manager: ProtectionKeyManager
    ) -> None:
        assert key_manager.active_key_id == "primary"
        assert key_manager.active_generation == "primary"
        assert key_manager.previous_key_id is None
        assert key_manager.has_previous_key is False

    def test_missing_key_is_rejected(self) -> None:
        with pytest.raises(SecretKeyUnavailableError):
            ProtectionKeyManager(primary_key=None)

    def test_short_key_is_rejected(self) -> None:
        with pytest.raises(SecretKeyUnavailableError):
            ProtectionKeyManager(primary_key="too-short")

    def test_invalid_key_id_is_rejected(self) -> None:
        with pytest.raises(SecretKeyUnavailableError):
            ProtectionKeyManager(primary_key=RAW_PRIMARY_KEY, key_id="has$dollar")

    def test_wrong_generation_binding_fails(
        self, key_manager: ProtectionKeyManager
    ) -> None:
        wrapped = key_manager.wrap_data_key(b"d" * 32, scope="p", key_version=1)
        with pytest.raises(SecretProtectionError):
            key_manager.unwrap_data_key(
                wrapped, scope="p", key_version=1, kek_generation="other"
            )

    def test_wrong_scope_or_version_binding_fails(
        self, key_manager: ProtectionKeyManager
    ) -> None:
        wrapped = key_manager.wrap_data_key(
            b"d" * 32, scope=f"t:{TENANT_A}", key_version=2
        )
        with pytest.raises(SecretBindingError):
            key_manager.unwrap_data_key(
                wrapped,
                scope=f"t:{TENANT_A}",
                key_version=3,
                kek_generation=key_manager.active_generation,
            )
        with pytest.raises(SecretBindingError):
            key_manager.unwrap_data_key(
                wrapped,
                scope="p",
                key_version=2,
                kek_generation=key_manager.active_generation,
            )

    def test_previous_generation_can_unwrap(self) -> None:
        old_manager = ProtectionKeyManager(
            primary_key=RAW_PREVIOUS_KEY, key_id="previous-generation"
        )
        wrapped = old_manager.wrap_data_key(b"d" * 32, scope="p", key_version=1)

        rotating_manager = ProtectionKeyManager(
            primary_key=RAW_PRIMARY_KEY,
            key_id="primary",
            previous_key=RAW_PREVIOUS_KEY,
            previous_key_id="previous-generation",
        )
        assert rotating_manager.has_previous_key
        assert rotating_manager.previous_key_id == "previous-generation"
        recovered = rotating_manager.unwrap_data_key(
            wrapped,
            scope="p",
            key_version=1,
            kek_generation="previous-generation",
        )
        assert recovered == b"d" * 32

    def test_unknown_generation_is_unavailable(
        self, key_manager: ProtectionKeyManager
    ) -> None:
        wrapped = key_manager.wrap_data_key(b"d" * 32, scope="p", key_version=1)
        tampered = wrapped.replace("$primary$", "$ghost$")
        with pytest.raises(SecretKeyUnavailableError):
            key_manager.unwrap_data_key(
                tampered, scope="p", key_version=1, kek_generation="ghost"
            )

    def test_tampered_wrapped_key_fails(self, key_manager: ProtectionKeyManager) -> None:
        wrapped = key_manager.wrap_data_key(b"d" * 32, scope="p", key_version=1)
        with pytest.raises(SecretProtectionError):
            key_manager.unwrap_data_key(
                flip_last_field_byte(wrapped),
                scope="p",
                key_version=1,
                kek_generation="primary",
            )


# ---------------------------------------------------------------------------
# Key store + service (async, SQLite)
# ---------------------------------------------------------------------------


class TestSecretEnvelopeService:
    async def test_platform_scope_round_trip_creates_platform_key(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        context = make_context(tenant_id=None)
        envelope = await service.encrypt(SENTINEL_SECRET, context, db_session)
        assert EnvelopeCipher.is_envelope(envelope)
        assert "$p$" in envelope
        assert await service.decrypt(envelope, context, db_session) == SENTINEL_SECRET

        rows = (await db_session.execute(select(TenantDataKey))).scalars().all()
        assert len(rows) == 1
        assert rows[0].scope is TenantDataKeyScope.platform
        assert rows[0].tenant_id is None
        assert rows[0].status is TenantDataKeyStatus.active
        assert rows[0].key_version == 1

    async def test_tenant_round_trip_creates_tenant_key(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        context = make_context(tenant.id)
        envelope = await service.encrypt(SENTINEL_SECRET, context, db_session)
        assert f"t:{tenant.id}" in envelope
        assert await service.decrypt(envelope, context, db_session) == SENTINEL_SECRET

        rows = (await db_session.execute(select(TenantDataKey))).scalars().all()
        assert len(rows) == 1
        assert rows[0].scope is TenantDataKeyScope.tenant
        assert rows[0].tenant_id == tenant.id

    async def test_value_for_tenant_a_does_not_decrypt_as_tenant_b(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant_a = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        tenant_b = await make_tenant(db_session, f"b-{uuid.uuid4().hex[:8]}")
        envelope = await service.encrypt(
            SENTINEL_SECRET, make_context(tenant_a.id), db_session
        )
        with pytest.raises(SecretBindingError) as excinfo:
            await service.decrypt(envelope, make_context(tenant_b.id), db_session)
        assert SENTINEL_SECRET not in str(excinfo.value)

    async def test_platform_value_does_not_decrypt_in_tenant_scope(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        envelope = await service.encrypt(
            SENTINEL_SECRET, make_context(tenant_id=None), db_session
        )
        with pytest.raises(SecretBindingError):
            await service.decrypt(envelope, make_context(tenant.id), db_session)

    async def test_wrong_record_fails(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        context = make_context(tenant.id)
        envelope = await service.encrypt(SENTINEL_SECRET, context, db_session)
        other_record = make_context(
            tenant.id, record_id="44444444-4444-4444-4444-444444444444"
        )
        with pytest.raises(SecretBindingError):
            await service.decrypt(envelope, other_record, db_session)
        other_column = make_context(tenant.id, column="other_column")
        with pytest.raises(SecretBindingError):
            await service.decrypt(envelope, other_column, db_session)

    async def test_active_key_is_cached_and_invalidation_reloads(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        first = await service.key_store.get_active_key(tenant.id, db_session)
        second = await service.key_store.get_active_key(tenant.id, db_session)
        assert first is second  # cached instance
        assert isinstance(first, LoadedDataKey)
        assert "data_key" not in repr(first)

        service.key_store.invalidate(tenant.id)
        third = await service.key_store.get_active_key(tenant.id, db_session)
        assert third is not first
        assert third.data_key == first.data_key
        rows = (await db_session.execute(select(TenantDataKey))).scalars().all()
        assert len(rows) == 1

    async def test_retired_generation_remains_readable(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        context = make_context(tenant.id)
        first_envelope = await service.encrypt(SENTINEL_SECRET, context, db_session)

        # Simulate a completed rotation: retire v1 and drop cached keys.
        row = (
            await db_session.execute(
                select(TenantDataKey).where(TenantDataKey.tenant_id == tenant.id)
            )
        ).scalars().one()
        row.status = TenantDataKeyStatus.retired
        await db_session.flush()
        service.key_store.invalidate(tenant.id)

        second_envelope = await service.encrypt("new-value", context, db_session)
        assert "$2$" in second_envelope  # next generation
        assert await service.decrypt(second_envelope, context, db_session) == "new-value"
        # The old envelope still opens with the retired generation.
        assert await service.decrypt(first_envelope, context, db_session) == SENTINEL_SECRET
        rows = (await db_session.execute(select(TenantDataKey))).scalars().all()
        assert len(rows) == 2

    async def test_unknown_key_version_is_unavailable(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        await service.key_store.get_active_key(tenant.id, db_session)
        with pytest.raises(SecretKeyUnavailableError):
            await service.key_store.get_key(tenant.id, 99, db_session)

    async def test_envelope_naming_an_unknown_generation_is_unavailable(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        """A well-formed envelope whose data-key generation is absent fails
        closed with the typed key-unavailable error (no active-key fallback)."""
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        active = await service.key_store.get_active_key(tenant.id, db_session)
        context = make_context(tenant.id)
        # Seal against a generation number that was never persisted.
        envelope = service.cipher.seal(
            SENTINEL_SECRET,
            context,
            data_key=active.data_key,
            data_key_version=active.key_version + 1,
            key_generation=active.key_generation,
        )
        with pytest.raises(SecretKeyUnavailableError):
            await service.decrypt(envelope, context, db_session)

    async def test_service_rejects_unsupported_version_as_corruption(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        with pytest.raises(SecretCorruptionError):
            await service.decrypt(
                "phnv2$p$1$primary$AAAA", make_context(tenant.id), db_session
            )

    async def test_service_rejects_malformed_base64_as_corruption(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        with pytest.raises(SecretCorruptionError):
            await service.decrypt(
                "phnv1$p$1$primary$not*valid*base64url!",
                make_context(tenant.id),
                db_session,
            )

    async def test_empty_secret_round_trips_through_service(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        context = make_context(tenant.id)
        envelope = await service.encrypt("", context, db_session)
        assert EnvelopeCipher.is_envelope(envelope)
        assert await service.decrypt(envelope, context, db_session) == ""

    async def test_legacy_value_readable_through_service_without_context(
        self, service: SecretEnvelopeService
    ) -> None:
        legacy = service.cipher.legacy_encrypt(SENTINEL_SECRET)
        assert await service.decrypt(legacy, None, None) == SENTINEL_SECRET

    async def test_envelope_requires_context_and_db(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        context = make_context()
        envelope = await service.encrypt(SENTINEL_SECRET, context, db_session)
        with pytest.raises(SecretBindingError):
            await service.decrypt(envelope, None, db_session)
        with pytest.raises(SecretKeyUnavailableError):
            await service.decrypt(envelope, context, None)

    async def test_encrypt_without_db_is_a_typed_error(
        self, service: SecretEnvelopeService
    ) -> None:
        with pytest.raises(SecretKeyUnavailableError):
            await service.encrypt(SENTINEL_SECRET, make_context(), None)

    async def test_data_key_cache_is_not_shared_across_scopes(
        self, service: SecretEnvelopeService, db_session
    ) -> None:
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        platform_key = await service.key_store.get_active_key(None, db_session)
        tenant_key = await service.key_store.get_active_key(tenant.id, db_session)
        assert platform_key.data_key != tenant_key.data_key


# ---------------------------------------------------------------------------
# Compatibility façade
# ---------------------------------------------------------------------------


class TestCredentialVaultFacade:
    def test_get_vault_is_importable_singleton(self) -> None:
        vault = get_vault()
        assert isinstance(vault, CredentialVault)
        assert get_vault() is vault

    def test_legacy_encrypt_decrypt_through_facade(self) -> None:
        vault = CredentialVault()
        encrypted = vault.encrypt(SENTINEL_SECRET)
        assert isinstance(encrypted, str)
        assert encrypted != SENTINEL_SECRET
        assert vault.decrypt(encrypted) == SENTINEL_SECRET

    async def test_scoped_envelope_round_trip_through_facade(self, db_session) -> None:
        vault = CredentialVault()
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        context = make_context(tenant.id)

        envelope = await vault.encrypt(SENTINEL_SECRET, context, db_session)
        assert EnvelopeCipher.is_envelope(envelope)
        assert await vault.decrypt(envelope, context, db_session) == SENTINEL_SECRET

        # Explicit scoped helpers always return awaitables.
        envelope2 = await vault.encrypt_scoped(SENTINEL_SECRET, context, db_session)
        assert (
            await vault.decrypt_scoped(envelope2, context, db_session)
            == SENTINEL_SECRET
        )

    async def test_unscoped_facade_uses_platform_scope(self, db_session) -> None:
        vault = CredentialVault()
        envelope = await vault.encrypt(SENTINEL_SECRET, None, db_session)
        assert EnvelopeCipher.is_envelope(envelope)
        assert "$p$" in envelope
        # Decrypting with None resolves the documented unscoped platform context.
        assert await vault.decrypt(envelope, None, db_session) == SENTINEL_SECRET
        assert UNSCOPED_SECRET_CONTEXT.scope_token == "p"

    async def test_unscoped_decrypt_of_tenant_value_fails_closed(
        self, db_session
    ) -> None:
        vault = CredentialVault()
        tenant = await make_tenant(db_session, f"a-{uuid.uuid4().hex[:8]}")
        envelope = await vault.encrypt(
            SENTINEL_SECRET, make_context(tenant.id), db_session
        )
        with pytest.raises(SecretBindingError):
            await vault.decrypt(envelope, None, db_session)

    async def test_new_format_without_db_is_a_typed_error(self) -> None:
        vault = CredentialVault()
        context = make_context()
        with pytest.raises(SecretKeyUnavailableError):
            vault.encrypt(SENTINEL_SECRET, context, None)
        with pytest.raises(SecretKeyUnavailableError):
            vault.decrypt("phnv1$p$1$primary$AAAA", context, None)

    async def test_facade_envelope_without_context_requires_db(self) -> None:
        vault = CredentialVault()
        with pytest.raises(SecretKeyUnavailableError):
            vault.decrypt("phnv1$p$1$primary$AAAA", None, None)
