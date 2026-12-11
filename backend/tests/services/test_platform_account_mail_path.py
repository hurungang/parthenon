"""Reset / password-changed mail carriage through the platform dispatcher.

The predecessor owns the reset/change flows; this change supplies the mail
path.  These tests prove reset and password-changed attempts are recorded with
their consumers, the outbound message carries the link while no record does, no
tenant notification table is touched, the capability probe reflects the derived
availability, and mail never writes the account's verification state.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.db.models.notifications import (
    ChannelProperty,
    GroupChannelMapping,
    NotificationChannel,
    NotificationLog,
)
from app.db.models.platform_email_delivery import (
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.services.email import platform_mail_dispatcher as dispatcher_module
from app.services.email.platform_email_availability import PlatformEmailAvailability
from app.services.notifications.providers.base import ChannelDeliveryResult
from app.services.tenancy.platform_account_mail_service import (
    PasswordMailOutcome,
    PlatformAccountMailService,
    compose_change_notice,
    compose_reset_message,
)
from app.services.tenancy.platform_password_lifecycle_service import (
    PlatformPasswordLifecycleService,
)
from tests.services.platform_email_helpers import (
    save_smtp_integration,
    unique_email,
)

pytestmark = pytest.mark.asyncio


class FakeProvider:
    def __init__(self, result: ChannelDeliveryResult | None = None):
        self.result = result or ChannelDeliveryResult(success=True)
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        self.calls.append(
            {"recipients": list(recipients), "subject": subject, "body": body}
        )
        return self.result


async def _account(db, *, status: EmailStatus = EmailStatus.unverified) -> PlatformUser:
    account = PlatformUser(
        sub=f"platform_account:{uuid.uuid4()}",
        email=unique_email(),
        display_name="Mail User",
        password_credential="$2b$fake-hash",
        email_status=status,
    )
    db.add(account)
    await db.flush()
    return account


async def _deliveries(db) -> list[PlatformEmailDelivery]:
    return list(
        (
            await db.execute(
                select(PlatformEmailDelivery).execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


class TestResetMail:
    async def test_reset_link_is_delivered_with_password_reset_consumer(
        self, db_session, monkeypatch, caplog
    ):
        await save_smtp_integration(db_session)
        account = await _account(db_session)
        provider = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )

        raw = "reset-token-value"
        result = await PlatformAccountMailService().send_reset_link(
            db_session,
            account=account,
            raw_token=raw,
            ttl_minutes=30,
            request_id=uuid.uuid4(),
        )
        await db_session.flush()

        assert result.outcome is PasswordMailOutcome.sent
        assert len(provider.calls) == 1
        assert provider.calls[0]["recipients"] == [account.email]
        assert "/reset-password?token=" in provider.calls[0]["body"]
        assert raw in provider.calls[0]["body"]

        rows = await _deliveries(db_session)
        assert len(rows) == 1
        assert rows[0].consumer is PlatformEmailConsumer.password_reset
        assert rows[0].status is PlatformEmailDeliveryStatus.delivered
        # No record carries the body/link/token.
        blob = " ".join(
            str(getattr(rows[0], column.key, ""))
            for column in PlatformEmailDelivery.__table__.columns
        )
        assert raw not in blob
        assert "/reset-password" not in blob
        assert "reset-token-value" not in blob
        log_blob = "\n".join(record.getMessage() for record in caplog.records)
        assert raw not in log_blob

    async def test_reset_mail_never_writes_verification_state(self, db_session, monkeypatch):
        await save_smtp_integration(db_session)
        account = await _account(db_session)
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: FakeProvider()
        )
        await PlatformAccountMailService().send_reset_link(
            db_session, account=account, raw_token="t", ttl_minutes=30
        )
        await db_session.flush()
        await db_session.refresh(account)
        assert account.email_status is EmailStatus.unverified
        assert account.email_verified_at is None

    async def test_reset_mail_touches_no_tenant_notification_table(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        account = await _account(db_session)
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: FakeProvider()
        )
        await PlatformAccountMailService().send_reset_link(
            db_session, account=account, raw_token="t", ttl_minutes=30
        )
        await db_session.flush()
        for model in (
            NotificationChannel,
            ChannelProperty,
            GroupChannelMapping,
            NotificationLog,
        ):
            count = (
                await db_session.execute(select(func.count()).select_from(model))
            ).scalar_one()
            assert count == 0, model.__tablename__

    def test_reset_message_has_no_workspace_detail(self):
        subject, body = compose_reset_message(
            recipient_email="user@example.test", raw_token="abc", ttl_minutes=30
        )
        assert subject
        assert "workspace" not in body.lower()
        assert "tenant" not in body.lower()
        assert "user@example.test" in body


class TestPasswordChangedMail:
    async def test_change_notice_is_recorded_without_a_link(self, db_session, monkeypatch):
        await save_smtp_integration(db_session)
        account = await _account(db_session, status=EmailStatus.verified)
        provider = FakeProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )

        result = await PlatformAccountMailService().send_change_notice(
            db_session, account=account
        )
        await db_session.flush()

        assert result.outcome is PasswordMailOutcome.sent
        body = provider.calls[0]["body"]
        assert "http" not in body
        assert "token" not in body.lower()
        rows = await _deliveries(db_session)
        assert len(rows) == 1
        assert rows[0].consumer is PlatformEmailConsumer.password_changed
        assert rows[0].status is PlatformEmailDeliveryStatus.delivered

    async def test_delivery_failure_is_reported_and_does_not_raise(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        account = await _account(db_session)
        monkeypatch.setattr(
            dispatcher_module,
            "select_platform_email_provider",
            lambda _f: FakeProvider(
                ChannelDeliveryResult(success=False, error="provider down")
            ),
        )
        result = await PlatformAccountMailService().send_change_notice(
            db_session, account=account
        )
        await db_session.flush()
        assert result.outcome is PasswordMailOutcome.failed
        assert result.is_failure is True
        rows = await _deliveries(db_session)
        assert rows[0].status is PlatformEmailDeliveryStatus.failed

    def test_change_notice_contains_no_link_or_credential(self):
        _, body = compose_change_notice(recipient_email="user@example.test")
        assert "http" not in body
        assert "password for" in body.lower()


    async def test_change_mail_touches_no_tenant_notification_table(
        self, db_session, monkeypatch
    ):
        await save_smtp_integration(db_session)
        account = await _account(db_session, status=EmailStatus.verified)
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: FakeProvider()
        )
        await PlatformAccountMailService().send_change_notice(
            db_session, account=account
        )
        await db_session.flush()
        for model in (
            NotificationChannel,
            ChannelProperty,
            GroupChannelMapping,
            NotificationLog,
        ):
            count = (
                await db_session.execute(select(func.count()).select_from(model))
            ).scalar_one()
            assert count == 0, model.__tablename__

    async def test_mail_failure_never_blocks_a_password_change(
        self, db_session, monkeypatch
    ):
        # A failing provider must not roll back or block the credential change:
        # the true outcome is reported while the password is still replaced.
        from app.services.tenancy.platform_password_lifecycle_service import (
            ChangePasswordStatus,
            PlatformPasswordLifecycleService,
        )
        from app.services.tenancy.platform_account_auth_service import (
            hash_password,
            verify_password,
        )

        await save_smtp_integration(db_session)
        account = PlatformUser(
            sub=f"platform_account:{uuid.uuid4()}",
            email=unique_email(),
            display_name="Change User",
            password_credential=hash_password("OldPassword1"),
            email_status=EmailStatus.verified,
        )
        db_session.add(account)
        await db_session.flush()
        monkeypatch.setattr(
            dispatcher_module,
            "select_platform_email_provider",
            lambda _f: FakeProvider(
                ChannelDeliveryResult(success=False, error="provider down")
            ),
        )

        outcome = await PlatformPasswordLifecycleService().change_password(
            db_session,
            account=account,
            current_password="OldPassword1",
            new_password="NewPassword1",
        )
        await db_session.flush()
        assert outcome.status is ChangePasswordStatus.changed
        assert outcome.mail is not None
        assert outcome.mail.is_failure is True
        await db_session.refresh(account)
        assert verify_password("NewPassword1", account.password_credential)
        assert account.credential_version == 1


class TestCapabilityProbe:
    async def test_probe_reflects_each_availability_state(self, db_session):
        # not configured
        capability = await PlatformPasswordLifecycleService.describe_capability(
            db_session
        )
        assert capability.email_status is PlatformEmailAvailability.not_configured
        assert capability.email_available is False

        # configured but unproven -> available
        await save_smtp_integration(db_session)
        await db_session.flush()
        capability = await PlatformPasswordLifecycleService.describe_capability(
            db_session
        )
        assert capability.email_status is PlatformEmailAvailability.configured_unverified
        assert capability.email_available is True

    async def test_probe_maps_failing_to_unavailable(self, db_session):
        from datetime import datetime, timezone

        from app.db.models.platform_email_integration import PlatformEmailIntegration
        from app.services.email.platform_email_delivery_service import (
            PlatformEmailDeliveryService,
        )
        from app.services.email.platform_email_repository import (
            PlatformEmailIntegrationRepository,
        )

        await save_smtp_integration(db_session)
        integration = await PlatformEmailIntegrationRepository(db_session).get_integration()
        service = PlatformEmailDeliveryService(db_session)
        record = await service.begin_attempt(
            consumer=PlatformEmailConsumer.password_reset,
            recipient_address="user@example.test",
            sender_address=integration.sender_address,
            integration_id=integration.id,
        )
        await service.complete_attempt(record.id, success=False, error="provider down")
        await db_session.flush()

        capability = await PlatformPasswordLifecycleService.describe_capability(
            db_session
        )
        assert capability.email_status is PlatformEmailAvailability.failing
        assert capability.email_available is False
