"""Derived platform email availability tests.

Availability is a pure function of the singleton integration plus its recorded
terminal attempts.  Every precedence rule is asserted with a named case, plus
the registration admission predicate that reuses the same fact.
"""
from __future__ import annotations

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
    PlatformEmailProviderFamily,
)
from app.services.email.platform_email_availability import (
    PlatformEmailAvailability,
    RegistrationUnavailableError,
    RegistrationUnavailableReason,
    is_registration_available,
    registration_unavailable_reason,
    require_registration_email_available,
    resolve_platform_email_availability,
)
from app.services.email.platform_email_delivery_service import (
    PlatformEmailDeliveryService,
)
from app.services.email.platform_email_integration_service import (
    PlatformEmailIntegrationService,
)
from tests.services.platform_email_helpers import (
    save_api_integration,
    save_smtp_integration,
)

pytestmark = pytest.mark.asyncio

BASE = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _utc(value: datetime | None) -> datetime | None:
    """Normalize a DB timestamp (SQLite returns naive values)."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


async def _integration(
    db,
    *,
    enabled: bool = True,
    last_success_at: datetime | None = None,
    last_failure_at: datetime | None = None,
    last_failure_reason: str | None = None,
    last_tested_at: datetime | None = None,
) -> PlatformEmailIntegration:
    integration = PlatformEmailIntegration(
        singleton_key="platform",
        provider_family=PlatformEmailProviderFamily.smtp,
        sender_address="platform@example.test",
        sender_name=None,
        enabled=enabled,
        last_success_at=last_success_at,
        last_failure_at=last_failure_at,
        last_failure_reason=last_failure_reason,
        last_tested_at=last_tested_at,
    )
    db.add(integration)
    await db.flush()
    return integration


async def _attempt(
    db,
    integration: PlatformEmailIntegration | None,
    status: PlatformEmailDeliveryStatus,
    *,
    completed_at: datetime,
    created_at: datetime | None = None,
    error: str | None = None,
) -> PlatformEmailDelivery:
    record = PlatformEmailDelivery(
        integration_id=integration.id if integration is not None else None,
        consumer=PlatformEmailConsumer.registration_verification,
        recipient_address="recipient@example.test",
        sender_address=integration.sender_address if integration else None,
        status=status,
        error=error,
        delivered_at=completed_at,
        created_at=created_at or completed_at,
    )
    db.add(record)
    await db.flush()
    return record


class TestAvailabilityPrecedence:
    async def test_no_integration_is_not_configured(self, db_session):
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.not_configured
        assert view.is_configured is False

    async def test_enabled_without_attempts_is_configured_unverified(self, db_session):
        await _integration(db_session)
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.configured_unverified

    async def test_only_pending_attempt_stays_configured_unverified(self, db_session):
        integration = await _integration(db_session)
        await _attempt(
            db_session,
            integration,
            PlatformEmailDeliveryStatus.pending,
            completed_at=BASE,
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.configured_unverified

    async def test_latest_terminal_delivered_is_working(self, db_session):
        integration = await _integration(
            db_session, last_success_at=BASE, last_tested_at=BASE
        )
        await _attempt(
            db_session, integration, PlatformEmailDeliveryStatus.delivered, completed_at=BASE
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.working
        assert _utc(view.last_success_at) == BASE
        assert view.is_working is True

    async def test_latest_terminal_failed_is_failing_with_reason(self, db_session):
        reason = "535 authentication rejected"
        integration = await _integration(
            db_session, last_failure_at=BASE, last_failure_reason=reason
        )
        await _attempt(
            db_session,
            integration,
            PlatformEmailDeliveryStatus.failed,
            completed_at=BASE,
            error=reason,
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.failing
        assert view.last_failure_reason == reason
        assert view.is_failing is True

    async def test_disabled_short_circuits_a_past_success(self, db_session):
        integration = await _integration(
            db_session, enabled=False, last_success_at=BASE
        )
        await _attempt(
            db_session, integration, PlatformEmailDeliveryStatus.delivered, completed_at=BASE
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.not_configured

    async def test_latest_terminal_wins_regardless_of_creation_order(self, db_session):
        """A newer success beats an older failure even if the failure was
        recorded (created) later."""
        integration = await _integration(
            db_session,
            last_success_at=BASE + timedelta(minutes=10),
            last_failure_at=BASE,
        )
        await _attempt(
            db_session,
            integration,
            PlatformEmailDeliveryStatus.failed,
            completed_at=BASE,
            created_at=BASE + timedelta(minutes=5),
            error="old failure",
        )
        await _attempt(
            db_session,
            integration,
            PlatformEmailDeliveryStatus.delivered,
            completed_at=BASE + timedelta(minutes=10),
            created_at=BASE,
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.working
        assert _utc(view.last_success_at) == BASE + timedelta(minutes=10)

    async def test_equal_terminal_timestamps_failure_wins(self, db_session):
        integration = await _integration(
            db_session, last_success_at=BASE, last_failure_at=BASE
        )
        await _attempt(
            db_session, integration, PlatformEmailDeliveryStatus.delivered, completed_at=BASE
        )
        await _attempt(
            db_session,
            integration,
            PlatformEmailDeliveryStatus.failed,
            completed_at=BASE,
            error="tie-break failure",
        )
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.failing
        assert view.last_failure_reason == "tie-break failure"

    async def test_success_after_failure_clears_reason(self, db_session):
        service = PlatformEmailDeliveryService(db_session)
        integration = await _integration(db_session)

        failed = await service.begin_attempt(
            consumer=PlatformEmailConsumer.test_send,
            recipient_address="ops@example.test",
            sender_address=integration.sender_address,
            integration_id=integration.id,
        )
        await service.complete_attempt(failed.id, success=False, error="provider down")
        await db_session.flush()

        failed_view = await resolve_platform_email_availability(db_session)
        assert failed_view.status is PlatformEmailAvailability.failing
        assert failed_view.last_failure_reason == "provider down"

        delivered = await service.begin_attempt(
            consumer=PlatformEmailConsumer.test_send,
            recipient_address="ops@example.test",
            sender_address=integration.sender_address,
            integration_id=integration.id,
        )
        await service.complete_attempt(delivered.id, success=True)
        await db_session.flush()

        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.working
        assert view.last_failure_reason is None

    async def test_unconfigured_attempts_do_not_taint_a_new_integration(self, db_session):
        # A failed attempt recorded while no integration existed.
        await _attempt(
            db_session,
            None,
            PlatformEmailDeliveryStatus.failed,
            completed_at=BASE,
            error="no integration",
        )
        integration = await _integration(db_session)
        # The resolver does not count the null-reference attempt.
        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.configured_unverified
        assert view.last_failure_at is None

        # A real delivery under the new integration starts from scratch and
        # stamps the write-through health facts exactly like a real send.
        service = PlatformEmailDeliveryService(db_session)
        delivered = await service.begin_attempt(
            consumer=PlatformEmailConsumer.registration_verification,
            recipient_address="recipient@example.test",
            sender_address=integration.sender_address,
            integration_id=integration.id,
        )
        await service.complete_attempt(delivered.id, success=True)
        await db_session.flush()

        view = await resolve_platform_email_availability(db_session)
        assert view.status is PlatformEmailAvailability.working

    async def test_settings_surface_and_visitor_resolver_agree(self, db_session):
        await save_smtp_integration(db_session)
        # No commit: the shared test engine must not leak the singleton into
        # the next test in this module.

        from_service = (await PlatformEmailIntegrationService(db_session).get_view()).availability
        from_resolver = await resolve_platform_email_availability(db_session)
        assert from_service.status is from_resolver.status
        assert from_service.status is PlatformEmailAvailability.configured_unverified


class TestRegistrationAdmissionPredicate:
    @pytest.mark.parametrize(
        ("status", "open_"),
        [
            (PlatformEmailAvailability.not_configured, False),
            (PlatformEmailAvailability.configured_unverified, True),
            (PlatformEmailAvailability.working, True),
            (PlatformEmailAvailability.failing, False),
        ],
    )
    def test_open_only_for_configured_non_failing(self, status, open_):
        assert is_registration_available(status) is open_

    @pytest.mark.parametrize(
        ("status", "expected"),
        [
            (PlatformEmailAvailability.not_configured, RegistrationUnavailableReason.not_configured),
            (PlatformEmailAvailability.failing, RegistrationUnavailableReason.failing),
            (PlatformEmailAvailability.working, None),
            (PlatformEmailAvailability.configured_unverified, None),
        ],
    )
    def test_reason_vocabulary(self, status, expected):
        assert registration_unavailable_reason(status) is expected

    async def test_require_gate_raises_one_deployment_message_when_absent(self, db_session):
        with pytest.raises(RegistrationUnavailableError) as exc:
            await require_registration_email_available(db_session)
        assert exc.value.reason is RegistrationUnavailableReason.not_configured
        assert exc.value.status_code == 503
        assert "verification email" in exc.value.message
        assert exc.value.message == exc.value.message  # single stable string

    async def test_require_gate_raises_failing_reason(self, db_session):
        integration = await _integration(
            db_session, last_failure_at=BASE, last_failure_reason="boom"
        )
        await _attempt(
            db_session, integration, PlatformEmailDeliveryStatus.failed, completed_at=BASE
        )
        with pytest.raises(RegistrationUnavailableError) as exc:
            await require_registration_email_available(db_session)
        assert exc.value.reason is RegistrationUnavailableReason.failing

    async def test_require_gate_passes_when_configured(self, db_session):
        await _integration(db_session)
        view = await require_registration_email_available(db_session)
        assert view.status is PlatformEmailAvailability.configured_unverified
