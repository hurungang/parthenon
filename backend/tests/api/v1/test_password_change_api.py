"""Authenticated password-change API — refusal codes + re-minted generation.

The signed-in change surface must:

* refuse a wrong current password with a **400** (never 401 — the frontend
  interceptor treats 401 as session expiry and would sign the user out) and
  write nothing;
* refuse a weak new password with a 422;
* refuse a federated account with a dedicated 409;
* on success return a token minted at the **new** credential generation while
  every pre-change token stops validating, and state the change is account-wide;
* report the change-notice delivery outcome honestly;
* remain 401 for a genuinely unauthenticated caller.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import select

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.password_reset_request import PasswordResetRequest  # noqa: E402
from app.db.models.platform_email_delivery import PlatformEmailDelivery  # noqa: E402
from app.db.models.platform_setting import PlatformSetting  # noqa: E402
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.models.tenant_audit_event import TenantAuditEvent, TenantAuditEventType  # noqa: E402
from app.db.models.tenant_membership import TenantUserMembership  # noqa: E402
from app.services.tenancy.platform_account_auth_service import (  # noqa: E402
    create_platform_account_token,
    hash_password,
    validate_platform_account_token,
    validate_platform_token_with_generation,
    verify_password,
)
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    api_client,
    enable_tenancy,
    session_factory,
)

pytestmark = pytest.mark.asyncio


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine):
    from app.api.v1 import auth_password

    auth_password._limiter.reset()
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
    auth_password._limiter.reset()


async def _account(
    test_engine,
    *,
    password: str | None = "OldPassword1",
    status: EmailStatus = EmailStatus.verified,
    credential_version: int = 0,
) -> PlatformUser:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        account = PlatformUser(
            sub=f"platform_account:{uuid.uuid4()}",
            email=f"change-{uuid.uuid4().hex[:10]}@example.test",
            display_name="Change User",
            password_credential=hash_password(password) if password else None,
            email_status=status,
            email_verified_at=_now() if status is EmailStatus.verified else None,
            credential_version=credential_version,
        )
        db.add(account)
        await db.commit()
        await db.refresh(account)
        return account


def _identity(account: PlatformUser) -> dict:
    return {
        "sub": account.sub,
        "email": account.email,
        "tenant": "root",
        "platform_role": "tenant_admin",
        "platform_account": True,
    }


async def _fresh_account(test_engine, account_id) -> PlatformUser:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        return (
            await db.execute(select(PlatformUser).where(PlatformUser.id == account_id))
        ).scalar_one()


class TestChangeAuthentication:
    async def test_unauthenticated_is_401(self, test_engine):
        await enable_tenancy(test_engine)
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={"current_password": "whatever", "new_password": "NewPassword1"},
            )
        assert response.status_code == 401


class TestChangeRefusals:
    async def test_wrong_current_password_is_400_not_401(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine, credential_version=2)
        async with api_client(test_engine, identity=_identity(account)) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": "WrongPassword1",
                    "new_password": "NewPassword1",
                },
            )
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "invalid_current_password"
        # No write: generation and credential are unchanged.
        refreshed = await _fresh_account(test_engine, account.id)
        assert refreshed.credential_version == 2
        assert verify_password("OldPassword1", refreshed.password_credential)

    async def test_weak_new_password_is_422(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        async with api_client(test_engine, identity=_identity(account)) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={"current_password": "OldPassword1", "new_password": "weak"},
            )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "weak_password"

    async def test_federated_account_is_409(self, test_engine):
        await enable_tenancy(test_engine)
        federated = await _account(test_engine, password=None)
        async with api_client(test_engine, identity=_identity(federated)) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": "anything",
                    "new_password": "NewPassword1",
                },
            )
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "federated_account"


class TestChangeSuccess:
    async def test_success_remints_token_and_invalidates_older_tokens(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine, credential_version=0)

        # A token minted before the change (the acting tab's pre-change token).
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            root = (
                await db.execute(
                    select(Tenant).where(Tenant.is_system_tenant.is_(True))
                )
            ).scalar_one()
            pre_change_token = create_platform_account_token(user=account, tenant=root)
        pre_claims = validate_platform_account_token(pre_change_token)
        assert pre_claims["credential_version"] == 0

        async with api_client(test_engine, identity=_identity(account)) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": "OldPassword1",
                    "new_password": "NewPassword1",
                },
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "changed"
        assert body["credential_version"] == 1
        assert body["account_wide"] is True
        assert body["note"]
        assert body["access_token"]
        # Honest delivery: no integration configured -> not claimed as sent.
        assert body["delivery"]["outcome"] in ("unavailable", "failed", "not_attempted")

        # The returned token is minted at the new generation and validates.
        new_claims = validate_platform_account_token(body["access_token"])
        assert new_claims["credential_version"] == 1
        async with SessionLocal() as db:
            assert (
                await validate_platform_token_with_generation(db, new_claims)
            ) is True
            # The pre-change token now fails validation.
            assert (
                await validate_platform_token_with_generation(db, pre_claims)
            ) is False

    async def test_success_replaces_credential_and_audits(self, test_engine):
        await enable_tenancy(test_engine)
        account = await _account(test_engine)
        async with api_client(test_engine, identity=_identity(account)) as client:
            response = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": "OldPassword1",
                    "new_password": "NewPassword1",
                },
            )
        assert response.status_code == 200

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            refreshed = (
                await db.execute(select(PlatformUser).where(PlatformUser.id == account.id))
            ).scalar_one()
            assert verify_password("NewPassword1", refreshed.password_credential)
            assert not verify_password("OldPassword1", refreshed.password_credential)
            events = (
                await db.execute(
                    select(TenantAuditEvent).where(
                        TenantAuditEvent.event_type
                        == TenantAuditEventType.password_changed
                    )
                )
            ).scalars().all()
            assert len(events) == 1
            assert events[0].is_security_relevant is True
            # No password material in the audit detail.
            assert "NewPassword1" not in str(events[0].detail)
