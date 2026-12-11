"""Registration admission gate API tests (refuse before any write).

Self-serve registration is open only when the platform email integration is
configured, enabled and not derivably failing.  A closed gate must refuse
**before any write** with one deployment-level message that is identical for
every visitor; an open gate must create the account/workspace/membership but
return **no session or token**, and a post-commit send failure must stay honest.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.email_verification_request import (  # noqa: E402
    EmailVerificationRequest,
    EmailVerificationRequestStatus,
)
from app.db.models.notifications import NotificationLog  # noqa: E402
from app.db.models.platform_email_delivery import (  # noqa: E402
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_setting import PlatformSetting  # noqa: E402
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.models.tenant_membership import TenantUserMembership  # noqa: E402
from app.services.email import platform_mail_dispatcher as dispatcher_module  # noqa: E402
from app.services.notifications.providers.base import ChannelDeliveryResult  # noqa: E402
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    api_client,
    configure_integration_failure,
    configure_smtp,
    disable_tenancy,
    enable_tenancy,
    registration_payload,
    remove_integration,
    session_factory,
)

pytestmark = pytest.mark.asyncio


class StubProvider:
    def __init__(self, result: ChannelDeliveryResult | None = None):
        self.result = result or ChannelDeliveryResult(success=True)
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        self.calls.append(
            {"recipients": list(recipients), "body": body, "properties": dict(properties)}
        )
        return self.result


@pytest.fixture(autouse=True)
def _reset_user_state():
    from app.services.tenancy import tenant_registration_service as reg_module
    from app.api.v1 import auth_tenant

    reg_module._attempts.clear()
    auth_tenant._limiter.reset()
    yield
    reg_module._attempts.clear()
    auth_tenant._limiter.reset()
    import app.services.tenancy.platform_settings_service as settings_module

    settings_module._service = None


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine):
    yield
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await db.execute(NotificationLog.__table__.delete())
        await db.execute(PlatformEmailDelivery.__table__.delete())
        from app.db.models.platform_email_integration import (
            PlatformEmailIntegration,
            PlatformEmailIntegrationProperty,
        )

        await db.execute(PlatformEmailIntegrationProperty.__table__.delete())
        await db.execute(PlatformEmailIntegration.__table__.delete())
        await db.execute(EmailVerificationRequest.__table__.delete())
        await db.execute(
            TenantUserMembership.__table__.delete().where(
                TenantUserMembership.is_root.is_(True)
            )
        )
        await db.execute(Tenant.__table__.delete().where(Tenant.is_system_tenant.is_(False)))
        await db.execute(PlatformUser.__table__.delete())
        await db.execute(PlatformSetting.__table__.delete())
        await db.commit()


async def _counts(test_engine) -> dict[str, int]:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        return {
            "users": (await db.execute(select(func.count()).select_from(PlatformUser))).scalar_one(),
            "tenants": (
                await db.execute(
                    select(func.count()).select_from(Tenant).where(
                        Tenant.is_system_tenant.is_(False)
                    )
                )
            ).scalar_one(),
            "memberships": (
                await db.execute(select(func.count()).select_from(TenantUserMembership))
            ).scalar_one(),
            "requests": (
                await db.execute(select(func.count()).select_from(EmailVerificationRequest))
            ).scalar_one(),
            "deliveries": (
                await db.execute(select(func.count()).select_from(PlatformEmailDelivery))
            ).scalar_one(),
        }


async def _deliveries(test_engine):
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        return list(
            (
                await db.execute(
                    select(PlatformEmailDelivery).execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )


class TestOpenGate:
    async def test_register_creates_unverified_account_with_no_session(
        self, test_engine, monkeypatch
    ):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        provider = StubProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        payload = registration_payload()

        async with api_client(test_engine) as client:
            response = await client.post("/api/v1/auth/register", json=payload)

        assert response.status_code == 200, response.text
        body = response.json()
        # Verification-required result — no token/session artefact anywhere.
        assert "access_token" not in body
        assert "token_type" not in body
        assert body["email_status"] == "unverified"
        assert body["verification_required"] is True
        assert body["next_step"] == "check_email"
        assert body["verification"]["outcome"] == "sent"
        assert body["email"] == payload["email"]
        assert body["tenant_id"]

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            user = (
                await db.execute(
                    select(PlatformUser).where(PlatformUser.email == payload["email"])
                )
            ).scalar_one()
            assert user.email_status is EmailStatus.unverified
            assert user.email_verified_at is None
            requests = (
                await db.execute(select(EmailVerificationRequest))
            ).scalars().all()
            assert len(requests) == 1
            assert requests[0].status is EmailVerificationRequestStatus.pending
            assert requests[0].request_source.value == "registration"
            deliveries = (
                await db.execute(select(PlatformEmailDelivery).execution_options(populate_existing=True))
            ).scalars().all()
            assert len(deliveries) == 1
            assert deliveries[0].consumer is PlatformEmailConsumer.registration_verification
            assert deliveries[0].status is PlatformEmailDeliveryStatus.delivered
            # No tenant delivery log row was created.
            assert (
                await db.execute(select(func.count()).select_from(NotificationLog))
            ).scalar_one() == 0

        assert len(provider.calls) == 1
        assert provider.calls[0]["recipients"] == [payload["email"]]
        # The message carries the single-use link but no workspace detail.
        assert "/verify-email?token=" in provider.calls[0]["body"]

    async def test_post_commit_send_failure_is_honest_and_retains_account(
        self, test_engine, monkeypatch
    ):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        provider = StubProvider(
            ChannelDeliveryResult(success=False, error="provider down")
        )
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        payload = registration_payload()

        async with api_client(test_engine) as client:
            response = await client.post("/api/v1/auth/register", json=payload)

        assert response.status_code == 200, response.text
        body = response.json()
        assert "access_token" not in body
        assert body["verification"]["outcome"] == "unavailable"
        assert body["verification"]["detail"]
        assert body["next_step"] == "check_email"

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            user = (
                await db.execute(
                    select(PlatformUser).where(PlatformUser.email == payload["email"])
                )
            ).scalar_one()
            assert user.email_status is EmailStatus.unverified
            rows = (
                await db.execute(
                    select(PlatformEmailDelivery).execution_options(populate_existing=True)
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].status is PlatformEmailDeliveryStatus.failed
            # The pending request remains valid for a later resend.
            assert (
                await db.execute(select(func.count()).select_from(EmailVerificationRequest))
            ).scalar_one() == 1


class TestClosedGate:
    async def test_not_configured_refuses_before_any_write(
        self, test_engine, monkeypatch
    ):
        await enable_tenancy(test_engine)
        provider = StubProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        before = await _counts(test_engine)

        async with api_client(test_engine) as client:
            first = await client.post("/api/v1/auth/register", json=registration_payload())
            second = await client.post("/api/v1/auth/register", json=registration_payload())

        assert first.status_code == 503
        assert second.status_code == 503
        # One deployment-level message, identical for every visitor.
        assert first.json()["detail"] == second.json()["detail"]
        detail = first.json()["detail"]
        assert detail["code"] == "registration_unavailable"
        assert detail["reason"] == "not_configured"
        assert detail["message"]
        assert "verification email" in detail["message"]
        assert provider.calls == []
        assert await _counts(test_engine) == before

    async def test_disabled_refuses_before_write(self, test_engine, monkeypatch):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine, enabled=False)
        provider = StubProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        before = await _counts(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/register", json=registration_payload()
            )
        assert response.status_code == 503
        assert response.json()["detail"]["reason"] == "not_configured"
        assert provider.calls == []
        assert await _counts(test_engine) == before

    async def test_failing_refuses_before_write_with_its_own_reason(
        self, test_engine, monkeypatch
    ):
        await enable_tenancy(test_engine)
        await configure_integration_failure(test_engine)
        provider = StubProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        before = await _counts(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/register", json=registration_payload()
            )
        assert response.status_code == 503
        assert response.json()["detail"]["reason"] == "failing"
        assert provider.calls == []
        assert await _counts(test_engine) == before

    async def test_removed_integration_closes_the_gate_again(self, test_engine, monkeypatch):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        await remove_integration(test_engine)
        provider = StubProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: provider
        )
        before = await _counts(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/register", json=registration_payload()
            )
        assert response.status_code == 503
        assert await _counts(test_engine) == before

    async def test_public_probe_reports_the_same_closed_fact(self, test_engine):
        await enable_tenancy(test_engine)
        async with api_client(test_engine) as client:
            response = await client.get("/api/v1/auth/registration/availability")
        assert response.status_code == 200
        body = response.json()
        assert body["registration_open"] is False
        assert body["email_status"] == "not_configured"
        assert body["reason"] == "not_configured"
        assert body["message"]

    async def test_public_probe_opens_when_configured(self, test_engine):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        async with api_client(test_engine) as client:
            response = await client.get("/api/v1/auth/registration/availability")
        body = response.json()
        assert body["registration_open"] is True
        assert body["email_status"] == "configured_unverified"
        assert body["reason"] is None
        assert body["message"] is None
