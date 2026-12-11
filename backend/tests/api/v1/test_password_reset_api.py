"""Public password-reset API — capability, request, redemption.

Proves the security-facing HTTP contract of ``/auth/password-reset/*``:

* the capability probe is account-free and reflects derived mail availability;
* the request acknowledgement is **byte-identical** for a known account, an
  unknown address and a silently account-throttled request (no enumeration);
* a federated-only address is the single deliberate disclosure and writes no row;
* per-source bursts are a visible 429; an invalid address is a 422;
* redemption succeeds **once** and returns no session/token, refusing
  expired/used/superseded/revoked tokens as 410 and an unknown token as 400;
* a weak candidate is a 422 that leaves the token usable; a federated account
  is a 409.
"""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.password_reset_request import (  # noqa: E402
    PasswordResetRequest,
    PasswordResetSource,
    PasswordResetStatus,
)
from app.db.models.platform_email_delivery import (  # noqa: E402
    PlatformEmailConsumer,
    PlatformEmailDelivery,
)
from app.db.models.platform_setting import PlatformSetting  # noqa: E402
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.models.tenant_audit_event import TenantAuditEvent  # noqa: E402
from app.db.models.tenant_membership import TenantUserMembership  # noqa: E402
from app.services.tenancy.platform_account_auth_service import hash_password  # noqa: E402
from app.services.tenancy.platform_password_lifecycle_service import (  # noqa: E402
    _source_attempts,
    hash_reset_token,
)
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    api_client,
    configure_smtp,
    enable_tenancy,
    session_factory,
)

pytestmark = pytest.mark.asyncio

_CLIENT_IP = "127.0.0.1"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _reset_throttle_state():
    from app.api.v1 import auth_password

    _source_attempts.clear()
    auth_password._limiter.reset()
    yield
    _source_attempts.clear()
    auth_password._limiter.reset()


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine):
    yield
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await db.execute(PasswordResetRequest.__table__.delete())
        await db.execute(TenantAuditEvent.__table__.delete())
        await db.execute(PlatformEmailDelivery.__table__.delete())
        from app.db.models.platform_email_integration import (
            PlatformEmailIntegration,
            PlatformEmailIntegrationProperty,
        )

        await db.execute(PlatformEmailIntegrationProperty.__table__.delete())
        await db.execute(PlatformEmailIntegration.__table__.delete())
        await db.execute(TenantUserMembership.__table__.delete())
        await db.execute(
            Tenant.__table__.delete().where(Tenant.is_system_tenant.is_(False))
        )
        await db.execute(PlatformUser.__table__.delete())
        await db.execute(PlatformSetting.__table__.delete())
        await db.commit()


async def _account(
    test_engine,
    *,
    status: EmailStatus = EmailStatus.verified,
    password: str | None = "OldPassword1",
    credential_version: int = 0,
) -> PlatformUser:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        account = PlatformUser(
            sub=f"platform_account:{uuid.uuid4()}",
            email=f"reset-{uuid.uuid4().hex[:10]}@example.test",
            display_name="Reset User",
            password_credential=hash_password(password) if password else None,
            email_status=status,
            email_verified_at=_now() if status is EmailStatus.verified else None,
            credential_version=credential_version,
        )
        db.add(account)
        await db.commit()
        await db.refresh(account)
        return account


async def _seed_request(
    test_engine,
    account: PlatformUser,
    raw_token: str,
    *,
    status: PasswordResetStatus = PasswordResetStatus.pending,
    expires_in: timedelta = timedelta(minutes=30),
    is_superseded: bool = False,
    created_at: datetime | None = None,
) -> PasswordResetRequest:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        request = PasswordResetRequest(
            platform_user_id=account.id,
            token_reference=hash_reset_token(raw_token),
            status=status,
            request_source=PasswordResetSource.sign_in_self_service,
            is_superseded=is_superseded,
            expires_at=_now() + expires_in,
            created_at=created_at or _now(),
        )
        db.add(request)
        await db.commit()
        await db.refresh(request)
        return request


async def _request_count(test_engine) -> int:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        return (
            await db.execute(select(func.count()).select_from(PasswordResetRequest))
        ).scalar_one()


# ── Capability probe ─────────────────────────────────────────────────────────


class TestCapabilityProbe:
    async def test_probe_shape_when_email_unconfigured(self, test_engine):
        await enable_tenancy(test_engine)
        async with api_client(test_engine) as client:
            response = await client.get("/api/v1/auth/password-reset/capability")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["email_available"] is False
        assert body["email_status"] == "not_configured"
        assert body["reset_link_ttl_minutes"] == 30
        assert body["unavailable_message"]
        # Account-free: no address, no per-account detail.
        assert "email" not in body
        assert "account" not in body

    async def test_probe_reports_available_when_configured(self, test_engine):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        async with api_client(test_engine) as client:
            response = await client.get("/api/v1/auth/password-reset/capability")
        body = response.json()
        assert body["email_available"] is True
        assert body["email_status"] == "configured_unverified"
        assert body["unavailable_message"] is None


# ── Request non-enumerability ────────────────────────────────────────────────


class TestRequestNonEnumerability:
    async def test_known_and_unknown_are_byte_identical(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        async with api_client(test_engine) as client:
            known = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": account.email}
            )
            unknown = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"email": "nobody-e2e@example.test"},
            )
        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json()
        body = known.json()
        assert body["status"] == "acknowledged"
        assert body["next_step"] == "check_inbox"
        assert "access_token" not in body

    async def test_account_throttle_is_silent_and_identical(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        # Three recent requests exhaust the per-account rolling window.
        for i in range(3):
            await _seed_request(
                test_engine,
                account,
                f"recent-{i}",
                created_at=_now(),
            )
        before = await _request_count(test_engine)
        async with api_client(test_engine) as client:
            throttled = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": account.email}
            )
            unknown = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"email": "fresh-unknown@example.test"},
            )
        assert throttled.status_code == unknown.status_code == 200
        # Byte-identical: a silent account throttle cannot be distinguished.
        assert throttled.json() == unknown.json()
        assert await _request_count(test_engine) == before

    async def test_federated_address_is_the_documented_exception(self, test_engine):
        await enable_tenancy(test_engine)
        federated = await _account(test_engine, password=None)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": federated.email}
            )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "use_identity_provider"
        assert body["next_step"] == "use_identity_provider"
        assert "identity provider" in body["message"].lower()
        # No reset row and no delivery attempt.
        assert await _request_count(test_engine) == 0
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            deliveries = (
                await db.execute(
                    select(func.count()).select_from(PlatformEmailDelivery)
                )
            ).scalar_one()
        assert deliveries == 0

    async def test_invalid_email_is_422(self, test_engine):
        await enable_tenancy(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": "not-an-email"}
            )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_email"

    async def test_per_source_burst_is_429(self, test_engine):
        await enable_tenancy(test_engine)
        _source_attempts[_CLIENT_IP] = [time.monotonic()] * 5
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"email": "nobody@example.test"},
            )
        assert response.status_code == 429
        detail = response.json()["detail"]
        assert detail["code"] == "source_throttled"
        assert detail["retry_after_seconds"] > 0
        assert response.headers.get("retry-after")

    async def test_known_account_creates_one_digest_row(self, test_engine, monkeypatch):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)

        from app.services.email import platform_mail_dispatcher as dispatcher_module
        from app.services.notifications.providers.base import ChannelDeliveryResult

        class _Provider:
            async def send(self, recipients, subject, body, properties):  # noqa: ANN001
                return ChannelDeliveryResult(success=True)

        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: _Provider()
        )
        await configure_smtp(test_engine)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": account.email}
            )
        assert response.status_code == 200
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            row = (
                await db.execute(
                    select(PasswordResetRequest).where(
                        PasswordResetRequest.platform_user_id == account.id
                    )
                )
            ).scalar_one()
            assert row.status == PasswordResetStatus.pending
            # The row stores a digest, not a token.
            assert len(row.token_reference) == 64

    async def test_no_provider_secret_leaks_into_response(self, test_engine, monkeypatch):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        from app.services.email import platform_mail_dispatcher as dispatcher_module
        from app.services.notifications.providers.base import ChannelDeliveryResult

        class _Failing:
            async def send(self, recipients, subject, body, properties):  # noqa: ANN001
                return ChannelDeliveryResult(success=False, error="smtp down secret=abc")

        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: _Failing()
        )
        await configure_smtp(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": account.email}
            )
        # The neutral acknowledgement never carries a per-address send outcome.
        assert response.status_code == 200
        assert "smtp down" not in response.text
        assert "secret=abc" not in response.text


# ── Redemption ───────────────────────────────────────────────────────────────


class TestRedeem:
    async def test_success_returns_no_session_and_carries_state(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine, status=EmailStatus.unverified)
        raw = "valid-reset-token"
        await _seed_request(test_engine, account, raw)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "completed"
        assert body["credential_version"] == 1
        assert body["email_status"] == "unverified"
        assert body["email_verification_required"] is True
        assert body["next_step"] == "verify_email"
        # Deliberately no session / token.
        assert "access_token" not in body
        assert "token" not in body

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            user = (
                await db.execute(select(PlatformUser).where(PlatformUser.id == account.id))
            ).scalar_one()
            assert user.credential_version == 1
            # Reset never verifies the address.
            assert user.email_status is EmailStatus.unverified
            request = (
                await db.execute(select(PasswordResetRequest))
            ).scalar_one()
            assert request.status is PasswordResetStatus.consumed

    @pytest.mark.parametrize(
        ("status", "expires_in", "is_superseded", "http", "code"),
        [
            (PasswordResetStatus.consumed, timedelta(minutes=30), False, 410, "reset_link_used"),
            (PasswordResetStatus.revoked, timedelta(minutes=30), True, 410, "reset_link_superseded"),
            (PasswordResetStatus.revoked, timedelta(minutes=30), False, 410, "reset_link_revoked"),
            (PasswordResetStatus.pending, timedelta(seconds=-1), False, 410, "reset_link_expired"),
        ],
    )
    async def test_refusal_reason_codes(
        self, test_engine, status, expires_in, is_superseded, http, code
    ):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        raw = f"token-{code}"
        await _seed_request(
            test_engine,
            account,
            raw,
            status=status,
            expires_in=expires_in,
            is_superseded=is_superseded,
        )
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
        assert response.status_code == http
        assert response.json()["detail"]["code"] == code
        assert "access_token" not in response.text

    async def test_unknown_token_is_400(self, test_engine):
        await enable_tenancy(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": "totally-unknown", "new_password": "NewPassword1"},
            )
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "reset_link_invalid"

    async def test_weak_password_is_422_and_token_stays_usable(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        raw = "weak-then-strong"
        await _seed_request(test_engine, account, raw)

        async with api_client(test_engine) as client:
            weak = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "short"},
            )
            assert weak.status_code == 422
            assert weak.json()["detail"]["code"] == "weak_password"
            assert weak.json()["detail"]["reason"]

            strong = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
        assert strong.status_code == 200
        assert strong.json()["status"] == "completed"

    async def test_federated_account_is_409(self, test_engine):
        await enable_tenancy(test_engine)
        federated = await _account(test_engine, password=None)
        raw = "federated-token"
        await _seed_request(test_engine, federated, raw)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "federated_account"

    async def test_second_redeem_is_refused_as_used(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        raw = "single-use-e2e"
        await _seed_request(test_engine, account, raw)
        async with api_client(test_engine) as client:
            first = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
            second = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "Another1"},
            )
        assert first.status_code == 200
        assert second.status_code == 410
        assert second.json()["detail"]["code"] == "reset_link_used"

    async def test_delivery_outcome_is_reported_honestly(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        raw = "delivery-outcome-token"
        await _seed_request(test_engine, account, raw)
        # No platform email integration configured -> truthful "unavailable".
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw, "new_password": "NewPassword1"},
            )
        body = response.json()
        assert body["delivery"]["outcome"] == "unavailable"
        # The password change itself still succeeded.
        assert body["status"] == "completed"
