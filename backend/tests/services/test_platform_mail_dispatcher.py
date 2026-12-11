"""Platform mail dispatcher tests (provider reuse seam + delivery evidence).

The dispatcher is the single outbound path for platform mail.  These tests
replace the provider at its boundary and prove:

* each family selects the existing, unchanged provider class and maps the
  property names the provider reads (sender identity injected);
* exactly one message per attempt to exactly one recipient;
* exactly one ``PlatformEmailDelivery`` row opened and closed;
* **no** tenant notification tables are touched;
* every failure mode returns a typed outcome and never raises;
* attempts made while no usable integration existed carry a null integration
  reference and cannot taint a new integration;
* logs never carry the credential or the message body.
"""
from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.db.models.notifications import (
    ChannelProperty,
    GroupChannelMapping,
    NotificationChannel,
    NotificationLog,
    RecipientGroup,
)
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
from app.services.email import platform_mail_dispatcher as dispatcher_module
from app.services.email.platform_email_providers import (
    UnsupportedPlatformEmailProviderError,
    build_provider_properties,
    select_platform_email_provider,
)
from app.services.email.platform_mail_dispatcher import (
    PlatformMailDispatcher,
    PlatformMailOutcomeStatus,
)
from app.services.notifications.providers.base import ChannelDeliveryResult
from app.services.notifications.providers.resend import ResendChannelProvider
from app.services.notifications.providers.sendgrid import SendGridChannelProvider
from app.services.notifications.providers.smtp import SMTPChannelProvider
from tests.services.platform_email_helpers import (
    SMTP_CREDENTIAL,
    SMTP_SETTINGS,
    save_api_integration,
    save_smtp_integration,
)

pytestmark = pytest.mark.asyncio


class FakeProvider:
    """Boundary double: records calls and returns a scripted result."""

    def __init__(self, result: ChannelDeliveryResult | None = None, raises: Exception | None = None):
        self.result = result or ChannelDeliveryResult(success=True)
        self.raises = raises
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        self.calls.append(
            {
                "recipients": list(recipients),
                "subject": subject,
                "body": body,
                "properties": dict(properties),
            }
        )
        if self.raises is not None:
            raise self.raises
        return self.result


async def _delivery_rows(db) -> list[PlatformEmailDelivery]:
    return list(
        (
            await db.execute(
                select(PlatformEmailDelivery)
                .order_by(PlatformEmailDelivery.created_at)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _tenant_notification_counts(db) -> dict[str, int]:
    counts: dict[str, int] = {}
    for model in (
        NotificationChannel,
        ChannelProperty,
        RecipientGroup,
        GroupChannelMapping,
        NotificationLog,
    ):
        counts[model.__tablename__] = (
            await db.execute(select(func.count()).select_from(model))
        ).scalar_one()
    return counts


class TestProviderSeam:
    @pytest.mark.parametrize(
        ("family", "expected"),
        [
            (PlatformEmailProviderFamily.smtp, SMTPChannelProvider),
            (PlatformEmailProviderFamily.sendgrid, SendGridChannelProvider),
            (PlatformEmailProviderFamily.resend, ResendChannelProvider),
        ],
    )
    def test_family_selects_the_existing_provider_class(self, family, expected):
        assert isinstance(select_platform_email_provider(family), expected)

    def test_unknown_family_fails_before_a_network_call(self):
        with pytest.raises(UnsupportedPlatformEmailProviderError):
            select_platform_email_provider("postmark")

    def test_smtp_properties_use_the_existing_names_and_injected_sender(self):
        props = build_provider_properties(
            PlatformEmailProviderFamily.smtp,
            {**SMTP_SETTINGS, "smtp_password": SMTP_CREDENTIAL, "from_name": "ignored"},
            sender_address="sender@example.test",
            sender_name="Sender",
        )
        assert props["smtp_host"] == "smtp.test.local"
        assert props["smtp_port"] == "2525"
        assert props["smtp_username"] == "relay-user"
        assert props["smtp_password"] == SMTP_CREDENTIAL
        assert props["use_tls"] == "true"
        assert props["from_address"] == "sender@example.test"
        assert "from_name" not in props

    def test_sendgrid_injects_optional_sender_name(self):
        props = build_provider_properties(
            PlatformEmailProviderFamily.sendgrid,
            {"api_key": "k"},
            sender_address="sender@example.test",
            sender_name="Named Sender",
        )
        assert props == {
            "api_key": "k",
            "from_address": "sender@example.test",
            "from_name": "Named Sender",
        }

    def test_resend_has_no_sender_name_property(self):
        props = build_provider_properties(
            PlatformEmailProviderFamily.resend,
            {"api_key": "k"},
            sender_address="sender@example.test",
            sender_name="Named Sender",
        )
        assert props == {"api_key": "k", "from_address": "sender@example.test"}


class TestDispatch:
    async def test_success_writes_one_delivery_and_no_tenant_rows(
        self, db_session, monkeypatch, caplog
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )

        caplog.set_level(logging.DEBUG)
        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.test_send,
            recipient="Operator@Test.Example",
            subject="Test subject",
            body="Secret body with token=abc123",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.sent
        assert outcome.sent is True
        assert len(fake.calls) == 1
        call = fake.calls[0]
        assert call["recipients"] == ["operator@test.example"]  # one, normalized
        assert call["subject"] == "Test subject"
        assert call["properties"]["from_address"] == "platform@example.test"
        assert call["properties"]["smtp_password"] == SMTP_CREDENTIAL

        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].consumer is PlatformEmailConsumer.test_send
        assert rows[0].status is PlatformEmailDeliveryStatus.delivered
        assert rows[0].delivered_at is not None
        assert rows[0].recipient_address == "operator@test.example"
        assert rows[0].integration_id is not None

        integration = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalar_one()
        assert integration.last_success_at is not None
        assert integration.last_tested_at is not None

        counts = await _tenant_notification_counts(db_session)
        assert all(value == 0 for value in counts.values()), counts

        # Logs carry only consumer + delivery id — never the credential/body.
        log_blob = "\n".join(record.getMessage() for record in caplog.records)
        assert SMTP_CREDENTIAL not in log_blob
        assert "abc123" not in log_blob
        assert "Secret body" not in log_blob

    async def test_lifecycle_send_does_not_stamp_last_tested(self, db_session, monkeypatch):
        await save_smtp_integration(db_session)
        await db_session.flush()
        monkeypatch.setattr(
            dispatcher_module,
            "select_platform_email_provider",
            lambda _family: FakeProvider(),
        )
        await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.registration_verification,
            recipient="user@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()
        integration = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalar_one()
        assert integration.last_success_at is not None
        assert integration.last_tested_at is None

    async def test_provider_rejection_records_failure_and_reason(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()
        fake = FakeProvider(
            result=ChannelDeliveryResult(
                success=False, error="550 mailbox unavailable (api_key=abc)"
            )
        )
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )

        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.registration_verification,
            recipient="user@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.failed
        assert outcome.sent is False
        assert "550 mailbox unavailable" in (outcome.error or "")
        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].status is PlatformEmailDeliveryStatus.failed
        assert rows[0].error and "550" in rows[0].error
        integration = (
            await db_session.execute(select(PlatformEmailIntegration))
        ).scalar_one()
        assert integration.last_failure_at is not None
        assert integration.last_failure_reason and "550" in integration.last_failure_reason

    async def test_provider_exception_never_raises_and_closes_the_row(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()
        fake = FakeProvider(raises=RuntimeError("socket exploded"))
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )

        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.password_reset,
            recipient="user@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.failed
        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].status is PlatformEmailDeliveryStatus.failed

    async def test_decryption_failure_is_typed_and_recorded(self, db_session, monkeypatch):
        await save_smtp_integration(db_session)
        await db_session.flush()
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )
        row = (
            await db_session.execute(
                select(PlatformEmailIntegrationProperty).where(
                    PlatformEmailIntegrationProperty.key == "smtp_password"
                )
            )
        ).scalar_one()
        row.encrypted_value = "phnv1$p:not-a-real-envelope"
        await db_session.flush()

        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.test_send,
            recipient="operator@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.failed
        assert fake.calls == []  # no network call after decrypt failure
        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].status is PlatformEmailDeliveryStatus.failed
        assert "credential could not be read" in (rows[0].error or "")

    async def test_unsupported_family_returns_failed_without_raising(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()

        def _boom(_family):
            raise UnsupportedPlatformEmailProviderError("postmark")

        monkeypatch.setattr(dispatcher_module, "select_platform_email_provider", _boom)
        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.test_send,
            recipient="operator@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()
        assert outcome.status is PlatformMailOutcomeStatus.failed
        assert (await _delivery_rows(db_session))[0].status is PlatformEmailDeliveryStatus.failed

    async def test_no_integration_records_null_reference_unavailable(
        self, db_session, monkeypatch
    ):
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )
        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.password_reset,
            recipient="somebody@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.unavailable
        assert fake.calls == []
        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].integration_id is None
        assert rows[0].status is PlatformEmailDeliveryStatus.failed
        assert "not configured" in (rows[0].error or "")

    async def test_disabled_integration_records_null_reference_unavailable(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session, enabled=False)
        await db_session.flush()
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )
        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.password_reset,
            recipient="somebody@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()

        assert outcome.status is PlatformMailOutcomeStatus.unavailable
        assert fake.calls == []
        rows = await _delivery_rows(db_session)
        assert len(rows) == 1
        assert rows[0].integration_id is None
        assert "disabled" in (rows[0].error or "")

    async def test_invalid_recipient_is_recorded_without_a_dispatch(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        await db_session.flush()
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )
        outcome = await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.test_send,
            recipient="   ",  # no usable recipient
            subject="s",
            body="b",
        )
        await db_session.flush()
        assert outcome.status is PlatformMailOutcomeStatus.unavailable
        assert fake.calls == []
        assert (await _delivery_rows(db_session))[0].integration_id is None

    async def test_one_message_per_call_for_each_api_family(self, db_session, monkeypatch):
        await save_api_integration(db_session, provider_family=PlatformEmailProviderFamily.sendgrid)
        await db_session.flush()
        fake = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: fake
        )
        await PlatformMailDispatcher(db_session).send(
            consumer=PlatformEmailConsumer.password_changed,
            recipient="user@example.test",
            subject="s",
            body="b",
        )
        await db_session.flush()
        assert len(fake.calls) == 1
        assert fake.calls[0]["recipients"] == ["user@example.test"]
        assert len(await _delivery_rows(db_session)) == 1
