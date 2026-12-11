"""Sign-in admission gate API tests (unverified cannot sign in).

After the password verifies, a platform-issued account must be email-verified.
An unverified account is refused with the distinct ``email_not_verified``
outcome and **no token**; a wrong password stays generic so the gate never
widens the authentication oracle; a verified account signs in normally; and
confirmation (which issues no session) unlocks the next sign-in.
"""
from __future__ import annotations

import os
import re
import uuid
from urllib.parse import unquote

import pytest
import pytest_asyncio
from sqlalchemy import func, select

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.email_verification_request import EmailVerificationRequest  # noqa: E402
from app.db.models.notifications import NotificationLog  # noqa: E402
from app.db.models.platform_email_delivery import PlatformEmailDelivery  # noqa: E402
from app.db.models.platform_setting import PlatformSetting  # noqa: E402
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.models.tenant_membership import TenantUserMembership  # noqa: E402
from app.services.email import platform_mail_dispatcher as dispatcher_module  # noqa: E402
from app.services.notifications.providers.base import ChannelDeliveryResult  # noqa: E402
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    api_client,
    configure_smtp,
    enable_tenancy,
    registration_payload,
    session_factory,
)

pytestmark = pytest.mark.asyncio

_TOKEN_RE = re.compile(r"token=([^\s&]+)")


class CapturingProvider:
    def __init__(self, result: ChannelDeliveryResult | None = None):
        self.result = result or ChannelDeliveryResult(success=True)
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        self.calls.append({"recipients": list(recipients), "body": body})
        return self.result


@pytest.fixture(autouse=True)
def _reset_state():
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
        await db.execute(TenantUserMembership.__table__.delete())
        await db.execute(Tenant.__table__.delete().where(Tenant.is_system_tenant.is_(False)))
        await db.execute(PlatformUser.__table__.delete())
        await db.execute(PlatformSetting.__table__.delete())
        await db.commit()


async def _register(test_engine, monkeypatch, payload: dict) -> CapturingProvider:
    await enable_tenancy(test_engine)
    await configure_smtp(test_engine)
    provider = CapturingProvider()
    monkeypatch.setattr(
        dispatcher_module, "select_platform_email_provider", lambda _f: provider
    )
    async with api_client(test_engine) as client:
        response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 200, response.text
    return provider


def _token_from(provider: CapturingProvider) -> str:
    body = provider.calls[-1]["body"]
    return unquote(_TOKEN_RE.search(body).group(1))


async def _set_status(test_engine, email: str, status: EmailStatus) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        user = (
            await db.execute(select(PlatformUser).where(PlatformUser.email == email))
        ).scalar_one()
        user.email_status = status
        await db.commit()


class TestUnverifiedRefusal:
    async def test_correct_password_is_refused_with_email_not_verified_and_no_token(
        self, test_engine, monkeypatch
    ):
        payload = registration_payload()
        await _register(test_engine, monkeypatch, payload)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": payload["email"], "password": payload["password"]},
            )

        assert response.status_code == 403, response.text
        body = response.json()
        detail = body["detail"]
        assert detail["code"] == "email_not_verified"
        assert detail["next_step"] == "verify_email"
        assert detail["resend_available"] is True
        assert detail["email"] == payload["email"]
        # No session, token or workspace payload anywhere.
        assert "access_token" not in body
        assert "token_type" not in body
        assert "access_token" not in detail
        assert "tenant_slug" not in detail
        assert "your_role" not in detail

    async def test_repeated_refusals_never_mint_a_token(
        self, test_engine, monkeypatch
    ):
        payload = registration_payload()
        await _register(test_engine, monkeypatch, payload)
        async with api_client(test_engine) as client:
            responses = [
                await client.post(
                    "/api/v1/auth/login-password",
                    json={"email": payload["email"], "password": payload["password"]},
                )
                for _ in range(3)
            ]
        assert [r.status_code for r in responses] == [403, 403, 403]
        for response in responses:
            assert "access_token" not in response.json()
            assert response.json()["detail"]["code"] == "email_not_verified"

    async def test_verified_account_signs_in_normally(self, test_engine, monkeypatch):
        payload = registration_payload()
        await _register(test_engine, monkeypatch, payload)
        await _set_status(test_engine, payload["email"], EmailStatus.verified)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": payload["email"], "password": payload["password"]},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["access_token"]
        assert body["tenant_slug"] == payload["slug"]
        assert body["your_role"] == "tenant_admin"


class TestOracleStaysGeneric:
    async def test_wrong_password_on_an_unverified_account_is_generic(
        self, test_engine, monkeypatch
    ):
        payload = registration_payload()
        await _register(test_engine, monkeypatch, payload)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": payload["email"], "password": "WrongPass1"},
            )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"
        assert "email_not_verified" not in response.text.lower()
        assert "verification" not in response.text.lower()

    async def test_unknown_account_has_the_same_generic_failure(self, test_engine):
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": "nobody@example.test", "password": "WrongPass1"},
            )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"

    async def test_federated_account_does_not_use_the_password_gate(self, test_engine):
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            db.add(
                PlatformUser(
                    sub=f"oidc-{uuid.uuid4()}",
                    email="federated@example.test",
                    display_name="Federated",
                    password_credential=None,
                    email_status=EmailStatus.unverified,
                )
            )
            await db.commit()

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": "federated@example.test", "password": "Whatever1"},
            )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"


class TestConfirmationUnlocksSignIn:
    async def test_confirm_issues_no_session_then_sign_in_succeeds(
        self, test_engine, monkeypatch
    ):
        payload = registration_payload()
        provider = await _register(test_engine, monkeypatch, payload)
        token = _token_from(provider)

        async with api_client(test_engine) as client:
            confirm = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": token}
            )
        assert confirm.status_code == 200, confirm.text
        body = confirm.json()
        assert body["status"] == "verified"
        assert body["next_step"] == "sign_in"
        assert body["email_verification_required"] is False
        assert "access_token" not in body
        assert "token" not in body

        # The confirmation wrote both halves in one unit of work.
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            user = (
                await db.execute(
                    select(PlatformUser).where(PlatformUser.email == payload["email"])
                )
            ).scalar_one()
            assert user.email_status is EmailStatus.verified
            assert user.email_verified_at is not None
            request = (
                await db.execute(select(EmailVerificationRequest))
            ).scalar_one()
            assert request.status.value == "used"

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": payload["email"], "password": payload["password"]},
            )
        assert response.status_code == 200, response.text
        assert response.json()["access_token"]

    async def test_second_confirm_reports_already_verified_with_no_session(
        self, test_engine, monkeypatch
    ):
        payload = registration_payload()
        provider = await _register(test_engine, monkeypatch, payload)
        token = _token_from(provider)
        async with api_client(test_engine) as client:
            await client.post("/api/v1/auth/verification/confirm", json={"token": token})
            second = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": token}
            )
        assert second.status_code == 200
        body = second.json()
        assert body["status"] == "already_verified"
        assert body["next_step"] == "sign_in"
        assert "access_token" not in body
