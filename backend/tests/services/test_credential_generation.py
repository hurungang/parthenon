"""Credential-generation session invalidation.

The account-wide ``credential_version`` is the single invalidation point:

* a platform token stamps the generation it was minted at;
* validation compares that claim with the stored generation and refuses a
  stale token on its very next request (no validity cache);
* a token predating the claim reads as generation ``0`` (legacy sessions are
  not force-logged-out at deploy);
* reset kills **every** session including the requester's; change kills every
  other session while the re-minted acting token keeps validating;
* the Control Center platform tier of ``JWTAuthMiddleware`` enforces it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.db.models.password_reset_request import (
    PasswordResetRequest,
    PasswordResetSource,
    PasswordResetStatus,
)
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant
from app.services.tenancy.platform_account_auth_service import (
    create_platform_account_token,
    hash_password,
    platform_token_credential_generation,
    validate_platform_account_token,
    validate_platform_token_with_generation,
)
from app.services.tenancy.platform_account_mail_service import (
    PasswordMailOutcome,
    PasswordMailResult,
)
from app.services.tenancy.platform_password_lifecycle_service import (
    PlatformPasswordLifecycleService,
    generate_reset_token,
    hash_reset_token,
)

pytestmark = pytest.mark.asyncio


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class _FakeMail:
    def __init__(self) -> None:
        self.result = PasswordMailResult(outcome=PasswordMailOutcome.sent)

    async def send_reset_link(self, db, **kwargs):  # noqa: ANN001
        return self.result

    async def send_change_notice(self, db, **kwargs):  # noqa: ANN001
        return self.result


async def _account(db, *, credential_version: int = 0) -> PlatformUser:
    account = PlatformUser(
        sub=f"platform_account:{uuid.uuid4()}",
        email=f"generation-{uuid.uuid4().hex[:10]}@example.test",
        display_name="Generation User",
        password_credential=hash_password("OldPassword1"),
        email_status=EmailStatus.verified,
        email_verified_at=_utcnow(),
        credential_version=credential_version,
    )
    db.add(account)
    await db.flush()
    return account


async def _root_tenant(db) -> Tenant:
    tenant = (
        await db.execute(select(Tenant).where(Tenant.is_system_tenant.is_(True)))
    ).scalar_one_or_none()
    if tenant is None:
        tenant = Tenant(name="Root", slug="root", is_system_tenant=True)
        db.add(tenant)
        await db.flush()
    return tenant


async def _token(db, account: PlatformUser) -> str:
    tenant = await _root_tenant(db)
    return create_platform_account_token(user=account, tenant=tenant)


# ── Claim stamping / reading ─────────────────────────────────────────────────


class TestCredentialClaim:
    async def test_token_stamps_current_generation(self, db_session):
        account = await _account(db_session, credential_version=5)
        token = await _token(db_session, account)
        claims = validate_platform_account_token(token)
        assert claims is not None
        assert platform_token_credential_generation(claims) == 5

    def test_missing_claim_reads_as_generation_zero(self):
        assert platform_token_credential_generation({"sub": "x"}) == 0
        assert (
            platform_token_credential_generation({"sub": "x", "credential_version": None})
            == 0
        )

    @pytest.mark.parametrize("malformed", [True, False, -1, "abc", 1.5, [], {}])
    def test_malformed_claim_is_none(self, malformed):
        assert (
            platform_token_credential_generation(
                {"sub": "x", "credential_version": malformed}
            )
            is None
        )

    def test_numeric_string_claim_is_accepted(self):
        assert (
            platform_token_credential_generation(
                {"sub": "x", "credential_version": "3"}
            )
            == 3
        )


# ── DB-aware validation ──────────────────────────────────────────────────────


class TestGenerationValidation:
    async def test_current_generation_validates(self, db_session):
        account = await _account(db_session, credential_version=2)
        token = await _token(db_session, account)
        claims = validate_platform_account_token(token)
        assert await validate_platform_token_with_generation(db_session, claims) is True

    async def test_stale_generation_is_rejected(self, db_session):
        account = await _account(db_session, credential_version=0)
        token = await _token(db_session, account)
        claims = validate_platform_account_token(token)
        # Bump the stored generation (a reset/change happened elsewhere).
        await db_session.execute(
            update(PlatformUser)
            .where(PlatformUser.id == account.id)
            .values(credential_version=1)
        )
        assert await validate_platform_token_with_generation(db_session, claims) is False

    async def test_legacy_token_without_claim_reads_generation_zero(self, db_session):
        account = await _account(db_session, credential_version=0)
        claims = {
            "sub": account.sub,
            "platform_account": True,
            "tenant": "root",
            # no credential_version — a token minted before the claim existed
        }
        assert await validate_platform_token_with_generation(db_session, claims) is True

    async def test_legacy_token_rejected_once_generation_advanced(self, db_session):
        account = await _account(db_session, credential_version=3)
        claims = {"sub": account.sub, "platform_account": True, "tenant": "root"}
        assert await validate_platform_token_with_generation(db_session, claims) is False

    async def test_missing_account_is_rejected(self, db_session):
        claims = {
            "sub": f"platform_account:{uuid.uuid4()}",
            "platform_account": True,
            "tenant": "root",
            "credential_version": 0,
        }
        assert await validate_platform_token_with_generation(db_session, claims) is False


# ── Reset / change invalidation end to end (service level) ───────────────────


class TestResetInvalidatesAllSessions:
    async def test_token_minted_before_reset_is_rejected(self, db_session):
        account = await _account(db_session, credential_version=0)
        old_token = await _token(db_session, account)
        old_claims = validate_platform_account_token(old_token)
        assert await validate_platform_token_with_generation(db_session, old_claims)

        service = PlatformPasswordLifecycleService(mail_service=_FakeMail())
        raw = generate_reset_token()
        db_session.add(
            PasswordResetRequest(
                platform_user_id=account.id,
                token_reference=hash_reset_token(raw),
                status=PasswordResetStatus.pending,
                request_source=PasswordResetSource.sign_in_self_service,
                expires_at=_utcnow() + timedelta(minutes=30),
            )
        )
        await db_session.flush()
        outcome = await service.redeem_reset(
            db_session, raw_token=raw, new_password="NewPassword1"
        )
        assert outcome.status.value == "completed"

        # The requester's own pre-reset token is now stale.
        assert (
            await validate_platform_token_with_generation(db_session, old_claims)
            is False
        )


class TestChangeKeepsActingSession:
    async def test_acting_token_is_reminted_and_others_rejected(self, db_session):
        account = await _account(db_session, credential_version=0)
        acting = await _token(db_session, account)
        other = await _token(db_session, account)
        other_claims = validate_platform_account_token(other)

        service = PlatformPasswordLifecycleService(mail_service=_FakeMail())
        outcome = await service.change_password(
            db_session,
            account=account,
            current_password="OldPassword1",
            new_password="NewPassword1",
        )
        assert outcome.status.value == "changed"
        assert outcome.credential_version == 1

        # Re-mint the acting session at the new generation (what the route does).
        await db_session.flush()
        await db_session.refresh(account)
        reminted = await _token(db_session, account)
        reminted_claims = validate_platform_account_token(reminted)

        assert (
            await validate_platform_token_with_generation(db_session, reminted_claims)
            is True
        )
        # Every other session (older generation) is refused.
        assert (
            await validate_platform_token_with_generation(db_session, other_claims)
            is False
        )


# ── Control Center platform tier enforcement ─────────────────────────────────


class TestControlCenterPlatformTier:
    async def test_platform_tier_accepts_current_and_rejects_stale(
        self, db_session, test_engine, monkeypatch
    ):
        from app.db import session as session_module
        from app.middleware import auth as auth_module

        # The middleware tier resolves its own session from ``AsyncSessionLocal``;
        # redirect it to the test engine.
        factory = async_sessionmaker(
            bind=test_engine, class_=AsyncSession, expire_on_commit=False
        )
        monkeypatch.setattr(session_module, "AsyncSessionLocal", factory)

        account = await _account(db_session, credential_version=0)
        await db_session.flush()
        token = await _token(db_session, account)

        claims = await auth_module._try_platform_account_token(token)
        assert claims is not None
        assert claims["sub"] == account.sub

        # Advance the stored generation; the same token no longer validates.
        await db_session.execute(
            update(PlatformUser)
            .where(PlatformUser.id == account.id)
            .values(credential_version=1)
        )
        await db_session.flush()

        assert await auth_module._try_platform_account_token(token) is None


# ── Internal validation route (the hub's answer shape) ───────────────────────


class TestInternalValidationRoute:
    async def test_valid_token_returns_claims(self, db_session):
        from app.api.v1.internal.platform_token import (
            PlatformTokenValidateRequest,
            validate_platform_token_internal,
        )

        account = await _account(db_session, credential_version=0)
        token = await _token(db_session, account)
        result = await validate_platform_token_internal(
            PlatformTokenValidateRequest(token=token), db_session
        )
        assert result.valid is True
        assert result.claims is not None
        assert result.claims["sub"] == account.sub
        assert result.reason is None

    async def test_stale_token_is_rejected_with_reason(self, db_session):
        from app.api.v1.internal.platform_token import (
            PlatformTokenValidateRequest,
            validate_platform_token_internal,
        )

        account = await _account(db_session, credential_version=0)
        token = await _token(db_session, account)
        await db_session.execute(
            update(PlatformUser)
            .where(PlatformUser.id == account.id)
            .values(credential_version=2)
        )
        await db_session.flush()
        result = await validate_platform_token_internal(
            PlatformTokenValidateRequest(token=token), db_session
        )
        assert result.valid is False
        assert result.reason == "stale_credential_generation"
        assert result.claims is None

    async def test_garbage_token_is_rejected_as_invalid(self, db_session):
        from app.api.v1.internal.platform_token import (
            PlatformTokenValidateRequest,
            validate_platform_token_internal,
        )

        result = await validate_platform_token_internal(
            PlatformTokenValidateRequest(token="not-a-jwt"), db_session
        )
        assert result.valid is False
        assert result.reason == "invalid_token"
