"""Platform email integration service tests (validation, credentials, health).

Covers the service contract behind ``/platform/settings/email-integration``:

* per-family validation with field-level messages and **no persistence** on
  rejection;
* first-save credential requirement, preserve-on-omit and replace-on-supply;
* the response exposes configured indicators only (never a value/fragment/length);
* health facts reset on an identity change (family / sender / credential) but
  not on a non-identity edit;
* singleton upsert, property reconciliation and removal semantics;
* audit events for created / updated / disabled / removed.
"""
from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.db.models.platform_email_delivery import (
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import (
    PlatformEmailIntegration,
    PlatformEmailIntegrationProperty,
    PlatformEmailProviderFamily,
)
from app.db.models.tenant_audit_event import TenantAuditEvent, TenantAuditEventType
from app.services.email.platform_email_availability import PlatformEmailAvailability
from app.services.email.platform_email_integration_service import (
    PlatformEmailConfigError,
    PlatformEmailIntegrationService,
)
from tests.services.platform_email_helpers import (
    SMTP_CREDENTIAL,
    SMTP_SETTINGS,
    read_property_plaintexts,
    save_api_integration,
    save_smtp_integration,
)

pytestmark = pytest.mark.asyncio


async def _counts(db) -> tuple[int, int]:
    integrations = (await db.execute(select(PlatformEmailIntegration))).scalars().all()
    properties = (
        await db.execute(select(PlatformEmailIntegrationProperty))
    ).scalars().all()
    return len(integrations), len(properties)


class TestValidation:
    async def test_valid_smtp_configuration_persists_one_integration(self, db_session):
        view = await save_smtp_integration(db_session)
        await db_session.flush()

        assert view.configured is True
        assert view.enabled is True
        assert view.provider_family == "smtp"
        assert view.sender_address == "platform@example.test"
        assert view.settings["smtp_host"] == "smtp.test.local"
        assert view.settings["smtp_port"] == "2525"
        assert view.secret_configured["smtp_password"] is True
        assert view.availability.status is PlatformEmailAvailability.configured_unverified
        assert await _counts(db_session) == (1, 5)  # 4 non-secret + 1 secret

    @pytest.mark.parametrize(
        "family", [PlatformEmailProviderFamily.sendgrid, PlatformEmailProviderFamily.resend]
    )
    async def test_valid_api_key_configuration_reports_family_exactly(
        self, db_session, family
    ):
        view = await save_api_integration(db_session, provider_family=family)
        assert view.provider_family == family.value
        assert view.secret_configured["api_key"] is True
        assert view.settings == {}
        assert view.availability.status is PlatformEmailAvailability.configured_unverified

    @pytest.mark.parametrize(
        ("overrides", "field"),
        [
            ({"sender_address": ""}, "sender_address"),
            ({"sender_address": "not-an-email"}, "sender_address"),
            ({"settings": {**SMTP_SETTINGS, "smtp_host": ""}}, "smtp_host"),
            ({"settings": {**SMTP_SETTINGS, "smtp_port": ""}}, "smtp_port"),
            ({"settings": {**SMTP_SETTINGS, "smtp_port": "notaport"}}, "smtp_port"),
            ({"settings": {**SMTP_SETTINGS, "smtp_port": "70000"}}, "smtp_port"),
            ({"settings": {**SMTP_SETTINGS, "smtp_username": ""}}, "smtp_username"),
        ],
    )
    async def test_invalid_smtp_payload_writes_nothing(
        self, db_session, overrides, field
    ):
        before = await _counts(db_session)
        with pytest.raises(PlatformEmailConfigError) as exc:
            await save_smtp_integration(db_session, **overrides)
        assert field in exc.value.field_errors
        assert await _counts(db_session) == before

    async def test_unknown_provider_family_rejected(self, db_session):
        before = await _counts(db_session)
        with pytest.raises(PlatformEmailConfigError) as exc:
            await PlatformEmailIntegrationService(db_session).save_integration(
                enabled=True,
                provider_family="postmark",
                sender_address="platform@example.test",
                settings={},
                credential="key",
            )
        assert "provider_family" in exc.value.field_errors
        assert await _counts(db_session) == before

    async def test_unknown_setting_key_rejected(self, db_session):
        before = await _counts(db_session)
        with pytest.raises(PlatformEmailConfigError) as exc:
            await save_smtp_integration(
                db_session,
                settings={**SMTP_SETTINGS, "smtp_who_knows": "x"},
            )
        assert "smtp_who_knows" in exc.value.field_errors
        assert await _counts(db_session) == before

    async def test_first_save_without_credential_rejected(self, db_session):
        before = await _counts(db_session)
        with pytest.raises(PlatformEmailConfigError) as exc:
            await save_smtp_integration(db_session, credential=None)
        assert "credential" in exc.value.field_errors
        assert await _counts(db_session) == before

    async def test_field_errors_never_echo_a_credential(self, db_session):
        marker = "super-secret-marker-value"
        with pytest.raises(PlatformEmailConfigError) as exc:
            await save_smtp_integration(
                db_session,
                settings={**SMTP_SETTINGS, "smtp_host": ""},
                credential=marker,
            )
        blob = json.dumps(exc.value.field_errors)
        assert marker not in blob
        assert str(len(marker)) not in blob


class TestCredentialHandling:
    async def test_reopen_prepopulates_non_secrets_and_marks_credential_configured(
        self, db_session
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).get_view()
        assert view.settings == SMTP_SETTINGS
        assert view.secret_configured == {"smtp_password": True}

        serialized = dataclasses.asdict(view)
        blob = json.dumps(serialized, default=str)
        assert SMTP_CREDENTIAL not in blob
        # No ciphertext envelope and no credential length anywhere in the view.
        assert "phnv1$" not in blob
        assert str(len(SMTP_CREDENTIAL)) not in json.dumps(
            serialized["settings"], default=str
        )

    async def test_update_without_credential_preserves_stored_value(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="platform@example.test",
            sender_name="Renamed sender",
            settings={**SMTP_SETTINGS, "smtp_port": "2526"},
            credential=None,
        )
        await db_session.flush()

        assert view.secret_configured["smtp_password"] is True
        assert view.sender_name == "Renamed sender"
        assert view.settings["smtp_port"] == "2526"
        plaintexts = await read_property_plaintexts(db_session)
        assert plaintexts["smtp_password"] == SMTP_CREDENTIAL

    async def test_update_with_credential_replaces_it_without_echo(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()

        replacement = "replacement-relay-password"
        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="platform@example.test",
            sender_name="Platform Mail",
            settings=SMTP_SETTINGS,
            credential=replacement,
        )
        await db_session.flush()

        assert view.secret_configured == {"smtp_password": True}
        serialized = json.dumps(dataclasses.asdict(view), default=str)
        assert replacement not in serialized
        assert SMTP_CREDENTIAL not in serialized
        plaintexts = await read_property_plaintexts(db_session)
        assert plaintexts["smtp_password"] == replacement

    async def test_credential_is_stored_only_as_envelope_ciphertext(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()

        rows = (
            await db_session.execute(select(PlatformEmailIntegrationProperty))
        ).scalars().all()
        raw_values = [row.encrypted_value for row in rows]
        assert all(value.startswith("phnv1$") for value in raw_values)
        assert all(SMTP_CREDENTIAL not in value for value in raw_values)


class TestHealthReset:
    async def _stamp_working(self, db_session) -> None:
        integration = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalar_one()
        now = datetime.now(timezone.utc)
        integration.last_tested_at = now
        integration.last_success_at = now
        integration.last_failure_at = None
        integration.last_failure_reason = None
        await db_session.flush()

    async def test_provider_family_change_resets_working_state(self, db_session):
        await save_smtp_integration(db_session)
        await self._stamp_working(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.sendgrid,
            sender_address="platform@example.test",
            sender_name="Platform Mail",
            settings={},
            credential="new-sendgrid-key",
        )
        await db_session.flush()

        assert view.availability.status is PlatformEmailAvailability.configured_unverified
        assert view.availability.last_success_at is None
        assert view.last_tested_at is None

    async def test_sender_change_resets_working_state(self, db_session):
        await save_smtp_integration(db_session)
        await self._stamp_working(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="different-sender@example.test",
            sender_name="Platform Mail",
            settings=SMTP_SETTINGS,
            credential=None,
        )
        await db_session.flush()

        assert view.availability.status is PlatformEmailAvailability.configured_unverified

    async def test_credential_replacement_resets_working_state(self, db_session):
        await save_smtp_integration(db_session)
        await self._stamp_working(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="platform@example.test",
            sender_name="Platform Mail",
            settings=SMTP_SETTINGS,
            credential="rotated-password",
        )
        await db_session.flush()

        assert view.availability.status is PlatformEmailAvailability.configured_unverified

    async def test_non_identity_edit_keeps_working_state(self, db_session):
        await save_smtp_integration(db_session)
        await self._stamp_working(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="platform@example.test",
            sender_name="Platform Mail",
            settings={**SMTP_SETTINGS, "smtp_port": "2526"},
            credential=None,
        )
        await db_session.flush()

        assert view.availability.status is PlatformEmailAvailability.working


class TestSingletonAndRemoval:
    async def test_second_save_updates_the_same_row(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()
        await save_api_integration(db_session)
        await db_session.flush()

        integrations = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalars().all()
        assert len(integrations) == 1
        assert integrations[0].provider_family is PlatformEmailProviderFamily.sendgrid

    async def test_property_rows_are_reconciled_on_save(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()
        # Same provider, settings omit use_tls -> the row is deleted.
        await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True,
            provider_family=PlatformEmailProviderFamily.smtp,
            sender_address="platform@example.test",
            sender_name="Platform Mail",
            settings={
                "smtp_host": "smtp.test.local",
                "smtp_port": "2525",
                "smtp_username": "relay-user",
            },
            credential=None,
        )
        await db_session.flush()

        keys = {
            row.key
            for row in (
                await db_session.execute(select(PlatformEmailIntegrationProperty))
            )
            .scalars()
            .all()
        }
        assert keys == {"smtp_host", "smtp_port", "smtp_username", "smtp_password"}

    async def test_disable_keeps_configuration_and_reads_not_configured(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()

        view = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=False
        )
        await db_session.flush()

        assert view.configured is True
        assert view.enabled is False
        assert view.availability.status is PlatformEmailAvailability.not_configured
        # The credential survives a disable (only removal destroys it).
        plaintexts = await read_property_plaintexts(db_session)
        assert plaintexts["smtp_password"] == SMTP_CREDENTIAL

        reenabled = await PlatformEmailIntegrationService(db_session).save_integration(
            enabled=True
        )
        await db_session.flush()
        assert reenabled.enabled is True
        assert reenabled.provider_family == "smtp"

    async def test_remove_deletes_properties_and_retains_delivery_rows(self, db_session):
        await save_smtp_integration(db_session)
        await db_session.flush()
        integration = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalar_one()

        delivery = PlatformEmailDelivery(
            integration_id=integration.id,
            consumer=PlatformEmailConsumer.test_send,
            recipient_address="operator@example.test",
            sender_address="platform@example.test",
            status=PlatformEmailDeliveryStatus.delivered,
            delivered_at=datetime.now(timezone.utc),
        )
        db_session.add(delivery)
        await db_session.flush()
        delivery_id = delivery.id

        view = await PlatformEmailIntegrationService(db_session).remove_integration()
        await db_session.flush()

        assert view.configured is False
        assert view.availability.status is PlatformEmailAvailability.not_configured
        assert (await _counts(db_session)) == (0, 0)
        surviving = (
            await db_session.execute(
                select(PlatformEmailDelivery).where(PlatformEmailDelivery.id == delivery_id)
            )
        ).scalar_one()
        assert surviving.recipient_address == "operator@example.test"

        # A brand-new integration can be configured again (true removal).
        recreated = await save_api_integration(db_session)
        await db_session.flush()
        assert recreated.configured is True
        assert recreated.provider_family == "sendgrid"

    async def test_remove_when_absent_is_a_no_op(self, db_session):
        view = await PlatformEmailIntegrationService(db_session).remove_integration()
        assert view.configured is False


class TestAudit:
    async def test_lifecycle_events_written_without_credential_material(
        self, db_session
    ):
        actor = uuid.uuid4()
        await save_smtp_integration(db_session)
        await db_session.flush()
        service = PlatformEmailIntegrationService(db_session)
        await service.save_integration(
            enabled=False, actor_id=actor
        )
        await db_session.flush()
        await service.save_integration(enabled=True, actor_id=actor)
        await db_session.flush()
        await service.remove_integration(actor_id=actor)
        await db_session.flush()

        events = (
            await db_session.execute(select(TenantAuditEvent))
        ).scalars().all()
        types = {event.event_type for event in events}
        assert TenantAuditEventType.platform_email_integration_created in types
        assert TenantAuditEventType.platform_email_integration_disabled in types
        assert TenantAuditEventType.platform_email_integration_removed in types

        for event in events:
            blob = json.dumps(event.detail, default=str)
            assert SMTP_CREDENTIAL not in blob
            assert "phnv1$" not in blob
            assert str(len(SMTP_CREDENTIAL)) not in blob
