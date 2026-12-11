"""Platform-scope crypto helper tests for the integration credential.

The integration property value is the only credential the platform itself owns.
These tests prove it round-trips under the **platform** scope (null tenant),
that the AAD binds the value to its exact property record, and that a wrong or
unregistered location fails loudly instead of silently storing something
readable.
"""
from __future__ import annotations

import logging
import uuid

import pytest

from app.core.secret_envelope import SecretBindingError
from app.core.secret_registry import build_secret_context
from app.services.email import platform_email_secrets as secrets_module
from app.services.email.platform_email_secrets import (
    PROPERTY_COLUMN,
    PROPERTY_TABLE,
    decrypt_integration_property,
    encrypt_integration_property,
    integration_property_context,
)

pytestmark = pytest.mark.asyncio

CREDENTIAL = "relay-password-with-unicode-\u00e9\u00e8-and-symbols-!@#"


class TestRoundTrip:
    async def test_round_trip_under_platform_scope(self, db_session):
        record_id = uuid.uuid4()
        ciphertext = await encrypt_integration_property(CREDENTIAL, record_id, db_session)

        assert ciphertext.startswith("phnv1$")
        assert CREDENTIAL not in ciphertext
        # The envelope records the platform scope token (no tenant).
        assert ciphertext.split("$")[1] == "p"

        plaintext = await decrypt_integration_property(ciphertext, record_id, db_session)
        assert plaintext == CREDENTIAL

    async def test_context_uses_the_registered_platform_location(self):
        record_id = uuid.uuid4()
        context = integration_property_context(record_id)
        assert context.table == PROPERTY_TABLE
        assert context.column == PROPERTY_COLUMN
        assert context.tenant_id is None
        assert context.record_id == str(record_id)

    async def test_ciphertext_is_record_bound(self, db_session):
        record_a = uuid.uuid4()
        record_b = uuid.uuid4()
        ciphertext = await encrypt_integration_property("credential-a", record_a, db_session)

        # Decrypting as a different property row must fail (AAD binding).
        with pytest.raises(SecretBindingError):
            await decrypt_integration_property(ciphertext, record_b, db_session)

        # And the original record still works.
        assert (
            await decrypt_integration_property(ciphertext, record_a, db_session)
            == "credential-a"
        )

    async def test_ciphertext_is_platform_scope_bound(self, db_session):
        record_id = uuid.uuid4()
        ciphertext = await encrypt_integration_property("credential", record_id, db_session)
        tenant_id = uuid.uuid4()
        tenant_context = build_secret_context(
            PROPERTY_TABLE, PROPERTY_COLUMN, record_id, tenant_id
        )
        from app.core.credential_vault import get_vault

        with pytest.raises(SecretBindingError):
            await get_vault().decrypt_scoped(ciphertext, tenant_context, db_session)


class TestLoudFailure:
    def test_unregistered_location_fails_loudly(self):
        with pytest.raises(KeyError):
            build_secret_context(
                "not_a_real_table", "encrypted_value", uuid.uuid4(), None
            )

    def test_unregistered_column_fails_loudly(self):
        with pytest.raises(KeyError):
            build_secret_context(PROPERTY_TABLE, "not_a_column", uuid.uuid4(), None)

    def test_hashed_location_is_not_usable_as_envelope(self):
        # A one-way hashed location must never be encrypted/decrypted.
        with pytest.raises(ValueError):
            build_secret_context(
                "platform_users", "password_credential", uuid.uuid4(), None
            )


class TestNoSecretLogging:
    async def test_helpers_do_not_log_values_lengths_or_ciphertext(
        self, db_session, caplog
    ):
        caplog.set_level(logging.DEBUG)
        record_id = uuid.uuid4()
        ciphertext = await encrypt_integration_property(CREDENTIAL, record_id, db_session)
        await decrypt_integration_property(ciphertext, record_id, db_session)

        # The helper module has no logger and emits nothing; assert defensively
        # in case a future edit adds one that leaks the value.
        module_records = [
            record
            for record in caplog.records
            if record.name == secrets_module.__name__
        ]
        assert module_records == []
        blob = "\n".join(record.getMessage() for record in caplog.records)
        assert CREDENTIAL not in blob
        assert ciphertext not in blob
        assert str(len(CREDENTIAL)) not in blob
