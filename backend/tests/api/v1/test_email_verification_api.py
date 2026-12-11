"""Email verification API tests (public confirm/resend, authenticated status).

The public confirmation path must work without a session or tenant header and
must never issue a session; resend must be neutral and identical for every
visitor; status is authenticated and reports only live facts.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import pytest
import pytest_asyncio
from sqlalchemy import func, select

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.email_verification_request import (  # noqa: E402
    EmailVerificationRequest,
    EmailVerificationRequestSource,
    EmailVerificationRequestStatus,
)
from app.db.models.platform_email_delivery import PlatformEmailDelivery  # noqa: E402
from app.db.models.platform_setting import PlatformSetting  # noqa: E402
from app.db.models.platform_user import EmailStatus, PlatformUser  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.models.tenant_membership import (  # noqa: E402
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.services.tenancy.email_verification_service import (  # noqa: E402
    hash_verification_token,
)
from app.services.tenancy.platform_account_auth_service import hash_password  # noqa: E402
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    api_client,
    configure_smtp,
    enable_tenancy,
    session_factory,
)

pytestmark = pytest.mark.asyncio


def _now() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _reset_limiter():
    from app.api.v1 import auth_verification

    auth_verification._limiter.reset()
    yield
    auth_verification._limiter.reset()


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine):
    yield
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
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


async def _account(
    test_engine,
    *,
    status: EmailStatus = EmailStatus.unverified,
    password: str | None = "Password1",
) -> PlatformUser:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        account = PlatformUser(
            sub=f"platform_account:{uuid.uuid4()}",
            email=f"user-{uuid.uuid4().hex[:8]}@example.test",
            display_name="Verification User",
            password_credential=hash_password(password) if password else None,
            email_status=status,
            email_verified_at=_now() if status is EmailStatus.verified else None,
        )
        db.add(account)
        await db.commit()
        await db.refresh(account)
        return account


async def _request(
    test_engine,
    account: PlatformUser,
    raw_token: str,
    *,
    status: EmailVerificationRequestStatus = EmailVerificationRequestStatus.pending,
    expires_at: datetime | None = None,
    tenant_id: uuid.UUID | None = None,
) -> EmailVerificationRequest:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        request = EmailVerificationRequest(
            platform_user_id=account.id,
            tenant_id=tenant_id,
            email=account.email,
            token_digest=hash_verification_token(raw_token),
            status=status,
            request_source=EmailVerificationRequestSource.registration,
            expires_at=expires_at or (_now() + timedelta(hours=24)),
        )
        db.add(request)
        await db.commit()
        await db.refresh(request)
        return request


async def _request_count(test_engine) -> int:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        return (
            await db.execute(select(func.count()).select_from(EmailVerificationRequest))
        ).scalar_one()


class TestAuthenticationBoundary:
    async def test_status_requires_authentication(self, test_engine):
        async with api_client(test_engine) as client:
            response = await client.get("/api/v1/auth/verification/status")
        assert response.status_code == 401

    async def test_resend_and_confirm_are_public(self, test_engine):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        async with api_client(test_engine) as client:
            resend = await client.post(
                "/api/v1/auth/verification/resend",
                json={"email": "nobody@example.test"},
            )
            confirm = await client.post(
                "/api/v1/auth/verification/confirm",
                json={"token": "garbage-token"},
            )
        assert resend.status_code == 200, resend.text
        assert confirm.status_code == 200, confirm.text
        assert confirm.json()["status"] == "unknown"


class TestStatus:
    async def test_unverified_status_reports_required_and_live_request(
        self, test_engine
    ):
        account = await _account(test_engine)
        await _request(test_engine, account, "token-live")
        async with api_client(
            test_engine, identity={"sub": account.sub}
        ) as client:
            response = await client.get("/api/v1/auth/verification/status")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["provider_owned"] is False
        assert body["email_status"] == "unverified"
        assert body["verification_required"] is True
        assert body["has_pending_request"] is True
        assert body["resend_available"] is True
        assert body["retry_after_seconds"] is not None
        # No request history or token material is exposed.
        assert "token" not in body
        assert "requests" not in body

    async def test_verified_status_is_not_actionable(self, test_engine):
        account = await _account(test_engine, status=EmailStatus.verified)
        async with api_client(
            test_engine, identity={"sub": account.sub}
        ) as client:
            response = await client.get("/api/v1/auth/verification/status")
        body = response.json()
        assert body["email_status"] == "verified"
        assert body["verification_required"] is False
        assert body["resend_available"] is False
        assert body["email_verified_at"]

    async def test_federated_status_is_provider_owned(self, test_engine):
        account = await _account(test_engine, password=None)
        async with api_client(
            test_engine, identity={"sub": account.sub}
        ) as client:
            response = await client.get("/api/v1/auth/verification/status")
        body = response.json()
        assert body["provider_owned"] is True
        assert body["email_status"] == "provider_owned"
        assert body["verification_required"] is False
        assert body["resend_available"] is False


class TestPublicResend:
    async def test_known_and_unknown_addresses_get_identical_neutral_answers(
        self, test_engine, monkeypatch
    ):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        account = await _account(test_engine)

        class _Provider:
            async def send(self, recipients, subject, body, properties):  # noqa: ANN001
                from app.services.notifications.providers.base import (
                    ChannelDeliveryResult,
                )

                return ChannelDeliveryResult(success=True)

        from app.services.email import platform_mail_dispatcher as dispatcher_module

        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _f: _Provider()
        )

        async with api_client(test_engine) as client:
            known = await client.post(
                "/api/v1/auth/verification/resend", json={"email": account.email}
            )
            unknown = await client.post(
                "/api/v1/auth/verification/resend",
                json={"email": "nobody-else@example.test"},
            )
        assert known.status_code == unknown.status_code == 200
        k, u = known.json(), unknown.json()
        assert (k["status"], k["message"], k["outcome"], k["next_step"]) == (
            u["status"],
            u["message"],
            u["outcome"],
            u["next_step"],
        )
        assert k["outcome"] in ("unconfirmed", "unavailable")
        assert "access_token" not in k
        # No per-address "sent" claim.
        assert "sent" not in k["message"].lower()

    async def test_throttled_resend_sends_nothing_and_names_the_next_step(
        self, test_engine
    ):
        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        account = await _account(test_engine)
        await _request(test_engine, account, "recent-request")
        before = await _request_count(test_engine)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/resend", json={"email": account.email}
            )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "throttled"
        assert body["retry_after_seconds"] is not None
        assert body["message"]
        assert body["next_step"] == "check_inbox"
        assert await _request_count(test_engine) == before

    async def test_invalid_address_is_rejected(self, test_engine):
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/resend", json={"email": "bad"}
            )
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_email"


class TestPublicConfirm:
    async def test_confirm_without_session_or_tenant_header_works(
        self, test_engine
    ):
        account = await _account(test_engine)
        raw = "valid-single-use-token"
        await _request(test_engine, account, raw)

        async with api_client(test_engine) as client:  # no identity, no X-Tenant
            response = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": raw}
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "verified"
        assert body["email_status"] == "verified"
        assert body["email_verification_required"] is False
        assert body["next_step"] == "sign_in"
        assert "access_token" not in body

    @pytest.mark.parametrize(
        ("status", "expires_delta", "expected"),
        [
            (EmailVerificationRequestStatus.used, None, "consumed"),
            (EmailVerificationRequestStatus.superseded, None, "superseded"),
            (EmailVerificationRequestStatus.revoked, None, "revoked"),
            (
                EmailVerificationRequestStatus.pending,
                timedelta(seconds=-1),
                "expired",
            ),
        ],
    )
    async def test_distinct_refusal_reasons_and_no_session(
        self, test_engine, status, expires_delta, expected
    ):
        account = await _account(test_engine)
        raw = f"token-{expected}"
        await _request(
            test_engine,
            account,
            raw,
            status=status,
            expires_at=(_now() + expires_delta) if expires_delta else None,
        )
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": raw}
            )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == expected
        assert body["next_step"] == "request_new_link"
        assert body["email_verification_required"] is True
        assert "access_token" not in body

    async def test_unknown_token_is_refused_without_disclosure(self, test_engine):
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/confirm",
                json={"token": "totally-unknown"},
            )
        body = response.json()
        assert body["status"] == "unknown"
        assert body["next_step"] == "request_new_link"
        assert "access_token" not in body

    async def test_confirm_never_creates_a_second_account_or_request(
        self, test_engine
    ):
        account = await _account(test_engine)
        raw = "only-one-account"
        await _request(test_engine, account, raw)
        async with api_client(test_engine) as client:
            await client.post("/api/v1/auth/verification/confirm", json={"token": raw})
            await client.post("/api/v1/auth/verification/confirm", json={"token": raw})

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            users = (
                await db.execute(
                    select(PlatformUser).where(PlatformUser.email == account.email)
                )
            ).scalars().all()
            assert len(users) == 1
            request = (
                await db.execute(
                    select(EmailVerificationRequest).where(
                        EmailVerificationRequest.platform_user_id == account.id
                    )
                )
            ).scalar_one()
            assert request.status is EmailVerificationRequestStatus.used


# ── Workspace context (workspace-signin-and-config-clarity) ─────────────────


class _CapturingProvider:
    """Captures the verification mail so the link/message can be asserted."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        from app.services.notifications.providers.base import ChannelDeliveryResult

        self.calls.append(
            {
                "recipients": recipients,
                "subject": subject,
                "body": body,
            }
        )
        return ChannelDeliveryResult(success=True)


async def _tenant(test_engine, *, name: str, slug: str) -> Tenant:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        tenant = Tenant(name=name, slug=slug)
        db.add(tenant)
        await db.commit()
        await db.refresh(tenant)
        return tenant


async def _membership(
    test_engine,
    account: PlatformUser,
    tenant: Tenant,
    *,
    is_default: bool = True,
) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        db.add(
            TenantUserMembership(
                tenant_id=tenant.id,
                user_id=account.id,
                tenant_role="member",
                status=TenantUserMembershipStatus.active,
                is_default=is_default,
            )
        )
        await db.commit()


def _workspace_in(body: str) -> str | None:
    match = re.search(r"[?&]workspace=([^\s&]+)", body)
    return unquote(match.group(1)) if match else None


class TestWorkspaceContextApi:
    @pytest.fixture(autouse=True)
    def _reset_public_limiters(self):
        from app.api.v1 import auth_tenant

        auth_tenant._limiter.reset()
        from app.services.tenancy import tenant_registration_service as reg_module

        reg_module._attempts.clear()
        yield
        auth_tenant._limiter.reset()
        reg_module._attempts.clear()

    async def test_registration_verification_names_the_registered_workspace(
        self, test_engine, monkeypatch
    ):
        from app.services.email import platform_mail_dispatcher as dispatcher_module
        from tests.api.v1.platform_email_api_helpers import registration_payload

        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        provider = _CapturingProvider()
        monkeypatch.setattr(
            dispatcher_module,
            "select_platform_email_provider",
            lambda _f: provider,
        )

        payload = registration_payload()
        async with api_client(test_engine) as client:
            response = await client.post("/api/v1/auth/register", json=payload)
        assert response.status_code == 200, response.text
        body = response.json()

        assert provider.calls, "no verification mail was attempted"
        text = provider.calls[-1]["body"]
        assert _workspace_in(text) == payload["slug"]
        assert payload["organization_name"] in text

        # The request row stores the workspace server-side (never a trusted
        # query parameter).
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            request = (
                await db.execute(
                    select(EmailVerificationRequest).where(
                        EmailVerificationRequest.email == payload["email"].lower()
                    )
                )
            ).scalars().first()
        assert request is not None
        assert str(request.tenant_id) == body["tenant_id"]

    async def test_resend_targets_the_requested_workspace(
        self, test_engine, monkeypatch
    ):
        from app.services.email import platform_mail_dispatcher as dispatcher_module

        await enable_tenancy(test_engine)
        await configure_smtp(test_engine)
        provider = _CapturingProvider()
        monkeypatch.setattr(
            dispatcher_module,
            "select_platform_email_provider",
            lambda _f: provider,
        )

        account = await _account(test_engine)
        default = await _tenant(
            test_engine,
            name=f"Default {uuid.uuid4().hex[:6]}",
            slug=f"default-{uuid.uuid4().hex[:8]}",
        )
        targeted = await _tenant(
            test_engine,
            name=f"Targeted {uuid.uuid4().hex[:6]}",
            slug=f"targeted-{uuid.uuid4().hex[:8]}",
        )
        await _membership(test_engine, account, default, is_default=True)
        await _membership(test_engine, account, targeted, is_default=False)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/resend",
                json={"email": account.email, "workspace": targeted.slug},
            )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "acknowledged"

        text = provider.calls[-1]["body"]
        assert _workspace_in(text) == targeted.slug

        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            pending = (
                await db.execute(
                    select(EmailVerificationRequest).where(
                        EmailVerificationRequest.platform_user_id == account.id,
                        EmailVerificationRequest.status
                        == EmailVerificationRequestStatus.pending,
                    )
                )
            ).scalars().all()
        assert len(pending) == 1
        assert pending[0].tenant_id == targeted.id

    async def test_confirm_returns_the_workspace_for_the_landing_page(
        self, test_engine
    ):
        account = await _account(test_engine)
        tenant = await _tenant(
            test_engine,
            name=f"Confirm {uuid.uuid4().hex[:6]}",
            slug=f"confirm-{uuid.uuid4().hex[:8]}",
        )
        raw = "workspace-bound-token"
        await _request(test_engine, account, raw, tenant_id=tenant.id)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": raw}
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "verified"
        assert body["workspace_slug"] == tenant.slug
        assert body["workspace_name"] == tenant.name
        assert "access_token" not in body

    async def test_legacy_token_only_link_confirms_and_derives_the_workspace(
        self, test_engine
    ):
        """Already-sent emails carry no workspace: confirmation must still
        succeed and report the account's default workspace."""
        account = await _account(test_engine)
        tenant = await _tenant(
            test_engine,
            name=f"Legacy {uuid.uuid4().hex[:6]}",
            slug=f"legacy-{uuid.uuid4().hex[:8]}",
        )
        await _membership(test_engine, account, tenant, is_default=True)
        raw = "legacy-token-only"
        request = await _request(test_engine, account, raw)
        assert request.tenant_id is None

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": raw}
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "verified"
        assert body["workspace_slug"] == tenant.slug
        assert body["workspace_name"] == tenant.name

    async def test_confirm_without_any_known_workspace_still_succeeds(
        self, test_engine
    ):
        account = await _account(test_engine)
        raw = "no-workspace-token"
        await _request(test_engine, account, raw)

        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/verification/confirm", json={"token": raw}
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "verified"
        assert body["workspace_slug"] is None
        assert body["workspace_name"] is None
