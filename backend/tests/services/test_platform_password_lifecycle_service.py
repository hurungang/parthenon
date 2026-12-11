"""Password lifecycle service — token issuing, expiry, supersede, rules, throttle.

Covers the security-critical promises of ``PlatformPasswordLifecycleService``
(``platform-user-password-reset``):

* the raw reset token is never persisted — only a keyed digest;
* the 30-minute lifetime is enforced by fact at redemption;
* a newer request supersedes every older pending one;
* consumption is a conditional ``pending -> consumed`` write (single-use);
* password rules are applied **before** consumption (a weak candidate leaves
  the token usable);
* per-source throttling is visible and account-independent while per-account
  throttling is silent (neutral response, no row, no mail);
* reset and change advance ``credential_version`` by exactly one and never
  write ``email_status``;
* the four audit events are written, security-relevant, with no token material.

The mail service is a boundary double here (its real dispatcher path is covered
by ``test_platform_account_mail_path.py``); the audit writer is the real one.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.db.models.password_reset_request import (
    PasswordResetRequest,
    PasswordResetSource,
    PasswordResetStatus,
)
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant_audit_event import TenantAuditEvent, TenantAuditEventType
from app.services.tenancy.platform_account_auth_service import (
    hash_password,
    verify_password,
)
from app.services.tenancy.platform_account_mail_service import (
    PasswordMailOutcome,
    PasswordMailResult,
)
from app.services.tenancy.platform_password_lifecycle_service import (
    ACCOUNT_THROTTLE_WINDOW_MAX,
    RESET_TOKEN_TTL_MINUTES,
    RESET_TOKEN_TTL_SECONDS,
    SOURCE_THROTTLE_MAX_REQUESTS,
    ChangePasswordStatus,
    PlatformPasswordLifecycleService,
    ResetRedemptionStatus,
    ResetRequestStatus,
    ResetTokenState,
    _source_attempts,
    generate_reset_token,
    hash_reset_token,
    reset_request_throttle_check,
)

pytestmark = pytest.mark.asyncio


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class FakeMailService:
    """Boundary double for ``PlatformAccountMailService`` (records calls)."""

    def __init__(self) -> None:
        self.reset_calls: list[dict] = []
        self.change_calls: list[dict] = []
        self.result = PasswordMailResult(outcome=PasswordMailOutcome.sent)

    async def send_reset_link(self, db, *, account, raw_token, ttl_minutes, request_id=None):  # noqa: ANN001
        self.reset_calls.append(
            {
                "account_id": account.id,
                "raw_token": raw_token,
                "ttl_minutes": ttl_minutes,
                "request_id": request_id,
            }
        )
        return self.result

    async def send_change_notice(self, db, *, account):  # noqa: ANN001
        self.change_calls.append({"account_id": account.id})
        return self.result


@pytest.fixture(autouse=True)
def _clear_source_throttle():
    _source_attempts.clear()
    yield
    _source_attempts.clear()


def _service() -> tuple[PlatformPasswordLifecycleService, FakeMailService]:
    mail = FakeMailService()
    return PlatformPasswordLifecycleService(mail_service=mail), mail


async def _account(
    db,
    *,
    password: str | None = "OldPassword1",
    status: EmailStatus = EmailStatus.verified,
    credential_version: int = 0,
) -> PlatformUser:
    account = PlatformUser(
        sub=f"platform_account:{uuid.uuid4()}",
        email=f"lifecycle-{uuid.uuid4().hex[:10]}@example.test",
        display_name="Lifecycle User",
        password_credential=hash_password(password) if password else None,
        email_status=status,
        email_verified_at=_utcnow() if status is EmailStatus.verified else None,
        credential_version=credential_version,
    )
    db.add(account)
    await db.flush()
    return account


async def _issue_request(
    db,
    account: PlatformUser,
    *,
    raw_token: str | None = None,
    status: PasswordResetStatus = PasswordResetStatus.pending,
    expires_in: timedelta = timedelta(minutes=RESET_TOKEN_TTL_MINUTES),
    created_at: datetime | None = None,
) -> tuple[PasswordResetRequest, str]:
    raw = raw_token or generate_reset_token()
    request = PasswordResetRequest(
        platform_user_id=account.id,
        token_reference=hash_reset_token(raw),
        status=status,
        request_source=PasswordResetSource.sign_in_self_service,
        expires_at=_utcnow() + expires_in,
        created_at=created_at or _utcnow(),
    )
    db.add(request)
    await db.flush()
    return request, raw


async def _audit_events(db, event_type: TenantAuditEventType) -> list[TenantAuditEvent]:
    return list(
        (
            await db.execute(
                select(TenantAuditEvent)
                .where(TenantAuditEvent.event_type == event_type)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


# ── Token generation / digest ────────────────────────────────────────────────


class TestTokenGeneration:
    def test_tokens_are_high_entropy_and_distinct(self):
        tokens = {generate_reset_token() for _ in range(50)}
        assert len(tokens) == 50
        assert all(len(token) >= 40 for token in tokens)

    def test_digest_is_deterministic_and_one_way(self):
        raw = generate_reset_token()
        digest = hash_reset_token(raw)
        assert digest == hash_reset_token(raw)
        assert digest != hash_reset_token(generate_reset_token())
        assert raw not in digest
        assert len(digest) == 64

    async def test_raw_token_is_not_persisted_only_the_digest(self, db_session):
        service, mail = _service()
        account = await _account(db_session)

        outcome = await service.request_reset(db_session, email=account.email)
        assert outcome.status is ResetRequestStatus.completed
        assert outcome.request is not None

        raw_token = mail.reset_calls[0]["raw_token"]
        row = (
            await db_session.execute(
                select(PasswordResetRequest).execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert row.token_reference == hash_reset_token(raw_token)
        # No persisted column carries the raw token.
        blob = " ".join(
            str(getattr(row, column.key, ""))
            for column in PasswordResetRequest.__table__.columns
        )
        assert raw_token not in blob
        assert raw_token != row.token_reference


# ── Expiry ───────────────────────────────────────────────────────────────────


class TestExpiry:
    def test_ttl_is_thirty_minutes(self):
        assert RESET_TOKEN_TTL_MINUTES == 30
        assert RESET_TOKEN_TTL_SECONDS == 1800

    def test_classify_boundary(self):
        now = _utcnow()
        just_inside = PasswordResetRequest(
            token_reference="x",
            request_source=PasswordResetSource.sign_in_self_service,
            status=PasswordResetStatus.pending,
            expires_at=now + timedelta(seconds=5),
        )
        just_after = PasswordResetRequest(
            token_reference="y",
            request_source=PasswordResetSource.sign_in_self_service,
            status=PasswordResetStatus.pending,
            expires_at=now - timedelta(seconds=1),
        )
        assert (
            PlatformPasswordLifecycleService._classify(just_inside)
            is ResetTokenState.valid
        )
        assert (
            PlatformPasswordLifecycleService._classify(just_after)
            is ResetTokenState.expired
        )

    async def test_expired_token_is_refused_as_expired(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        _, raw = await _issue_request(
            db_session, account, expires_in=timedelta(seconds=-1)
        )
        outcome = await service.redeem_reset(
            db_session, raw_token=raw, new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.expired

    async def test_just_inside_token_is_redeemable(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        _, raw = await _issue_request(
            db_session, account, expires_in=timedelta(seconds=30)
        )
        outcome = await service.redeem_reset(
            db_session, raw_token=raw, new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.completed


# ── Supersede ────────────────────────────────────────────────────────────────


class TestSupersede:
    async def test_new_request_supersedes_prior_pending(self, db_session):
        service, mail = _service()
        account = await _account(db_session)

        # A prior request issued outside the per-account cooldown window.
        _, first_raw = await _issue_request(
            db_session,
            account,
            raw_token="first-old-link",
            created_at=_utcnow() - timedelta(minutes=5),
        )

        second = await service.request_reset(db_session, email=account.email)
        assert second.status is ResetRequestStatus.completed

        rows = list(
            (
                await db_session.execute(
                    select(PasswordResetRequest)
                    .where(PasswordResetRequest.platform_user_id == account.id)
                    .order_by(PasswordResetRequest.created_at)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        superseded = [r for r in rows if r.is_superseded]
        assert len(superseded) == 1
        assert superseded[0].status is PasswordResetStatus.revoked
        assert superseded[0].revoked_at is not None
        pending = [r for r in rows if r.status is PasswordResetStatus.pending]
        assert len(pending) == 1

        # The older link is refused as superseded.
        outcome = await service.redeem_reset(
            db_session, raw_token=first_raw, new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.superseded


# ── Single use ───────────────────────────────────────────────────────────────


class TestSingleUse:
    async def test_redeem_consumes_once_then_refuses_second_attempt(self, db_session):
        service, mail = _service()
        account = await _account(db_session)
        await _issue_request(db_session, account, raw_token="single-use-token")

        first = await service.redeem_reset(
            db_session, raw_token="single-use-token", new_password="NewPassword1"
        )
        assert first.status is ResetRedemptionStatus.completed
        assert len(mail.change_calls) == 1

        second = await service.redeem_reset(
            db_session, raw_token="single-use-token", new_password="Another1"
        )
        assert second.status is ResetRedemptionStatus.consumed
        # The second attempt did not send another change notice.
        assert len(mail.change_calls) == 1

    async def test_unknown_token_is_refused_without_disclosure(self, db_session):
        service, _ = _service()
        outcome = await service.redeem_reset(
            db_session, raw_token="never-issued-token", new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.unknown

    async def test_revoked_token_is_refused(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        await _issue_request(
            db_session,
            account,
            raw_token="revoked-token",
            status=PasswordResetStatus.revoked,
        )
        outcome = await service.redeem_reset(
            db_session, raw_token="revoked-token", new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.revoked


# ── Password rules ───────────────────────────────────────────────────────────


class TestPasswordRules:
    @pytest.mark.parametrize(
        "candidate",
        ["short1", "allletters", "12345678", ""],
    )
    async def test_weak_password_is_rejected_before_consumption(
        self, db_session, candidate
    ):
        service, mail = _service()
        account = await _account(db_session)
        await _issue_request(db_session, account, raw_token="weak-candidate-token")

        outcome = await service.redeem_reset(
            db_session, raw_token="weak-candidate-token", new_password=candidate
        )
        assert outcome.status is ResetRedemptionStatus.weak_password
        assert outcome.reason
        assert len(mail.change_calls) == 0

        # The token is still usable with a compliant password.
        ok = await service.redeem_reset(
            db_session, raw_token="weak-candidate-token", new_password="Compliant1"
        )
        assert ok.status is ResetRedemptionStatus.completed

    async def test_successful_redeem_hashes_with_existing_scheme_and_bumps_once(
        self, db_session
    ):
        service, _ = _service()
        account = await _account(db_session, credential_version=4)
        await _issue_request(db_session, account, raw_token="bump-token")

        outcome = await service.redeem_reset(
            db_session, raw_token="bump-token", new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.completed
        assert outcome.credential_version == 5

        await db_session.refresh(account)
        assert account.credential_version == 5
        assert account.password_changed_at is not None
        assert account.credential_invalidated_at is not None
        assert verify_password("NewPassword1", account.password_credential)
        assert not verify_password("OldPassword1", account.password_credential)

    async def test_redeem_never_writes_email_status(self, db_session):
        service, _ = _service()
        account = await _account(db_session, status=EmailStatus.unverified)
        await _issue_request(db_session, account, raw_token="verify-token")

        outcome = await service.redeem_reset(
            db_session, raw_token="verify-token", new_password="NewPassword1"
        )
        assert outcome.status is ResetRedemptionStatus.completed
        assert outcome.email_status is EmailStatus.unverified
        await db_session.refresh(account)
        assert account.email_status is EmailStatus.unverified
        assert account.email_verified_at is None


# ── Request non-enumerability / throttle ─────────────────────────────────────


class TestRequestOutcomes:
    async def test_unknown_address_creates_no_row_and_sends_no_mail(self, db_session):
        service, mail = _service()
        outcome = await service.request_reset(db_session, email="nobody@example.test")
        assert outcome.status is ResetRequestStatus.no_account
        count = (
            await db_session.execute(select(func.count()).select_from(PasswordResetRequest))
        ).scalar_one()
        assert count == 0
        assert mail.reset_calls == []

    async def test_federated_account_creates_no_row(self, db_session):
        service, mail = _service()
        federated = await _account(db_session, password=None)
        outcome = await service.request_reset(db_session, email=federated.email)
        assert outcome.status is ResetRequestStatus.federated
        count = (
            await db_session.execute(select(func.count()).select_from(PasswordResetRequest))
        ).scalar_one()
        assert count == 0
        assert mail.reset_calls == []

    async def test_invalid_email_is_reported(self, db_session):
        service, _ = _service()
        outcome = await service.request_reset(db_session, email="not-an-email")
        assert outcome.status is ResetRequestStatus.invalid_email

    async def test_per_source_throttle_is_account_independent(self, db_session):
        service, _ = _service()
        source = "203.0.113.7"
        # Unknown address still trips the source window first.
        for _ in range(SOURCE_THROTTLE_MAX_REQUESTS):
            assert reset_request_throttle_check(source) is None
        outcome = await service.request_reset(
            db_session, email="nobody@example.test", source_key=source
        )
        assert outcome.status is ResetRequestStatus.source_throttled
        assert outcome.retry_after_seconds and outcome.retry_after_seconds > 0

    async def test_per_account_throttle_is_silent(self, db_session):
        service, mail = _service()
        account = await _account(db_session)
        # Seed enough prior requests to exceed the rolling-window cap.
        for _ in range(ACCOUNT_THROTTLE_WINDOW_MAX):
            await _issue_request(db_session, account)
        before_count = (
            await db_session.execute(select(func.count()).select_from(PasswordResetRequest))
        ).scalar_one()

        outcome = await service.request_reset(db_session, email=account.email)
        assert outcome.status is ResetRequestStatus.throttled
        assert outcome.is_neutral is True
        # No new row and no mail — the throttle cannot leak account existence.
        after_count = (
            await db_session.execute(select(func.count()).select_from(PasswordResetRequest))
        ).scalar_one()
        assert after_count == before_count
        assert mail.reset_calls == []

    async def test_completed_request_sends_reset_link_with_ttl(self, db_session):
        service, mail = _service()
        account = await _account(db_session)
        outcome = await service.request_reset(db_session, email=account.email)
        assert outcome.status is ResetRequestStatus.completed
        assert len(mail.reset_calls) == 1
        assert mail.reset_calls[0]["ttl_minutes"] == RESET_TOKEN_TTL_MINUTES
        assert mail.reset_calls[0]["account_id"] == account.id


# ── Change password ──────────────────────────────────────────────────────────


class TestChangePassword:
    async def test_wrong_current_password_is_refused_without_write(self, db_session):
        service, mail = _service()
        account = await _account(db_session, credential_version=2)
        outcome = await service.change_password(
            db_session,
            account=account,
            current_password="WrongPassword1",
            new_password="NewPassword1",
        )
        assert outcome.status is ChangePasswordStatus.invalid_current_password
        await db_session.refresh(account)
        assert account.credential_version == 2
        assert verify_password("OldPassword1", account.password_credential)
        assert mail.change_calls == []

    async def test_weak_new_password_is_refused(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        outcome = await service.change_password(
            db_session,
            account=account,
            current_password="OldPassword1",
            new_password="weak",
        )
        assert outcome.status is ChangePasswordStatus.weak_password
        assert outcome.reason

    async def test_federated_account_is_refused(self, db_session):
        service, _ = _service()
        federated = await _account(db_session, password=None)
        outcome = await service.change_password(
            db_session,
            account=federated,
            current_password="anything",
            new_password="NewPassword1",
        )
        assert outcome.status is ChangePasswordStatus.federated

    async def test_successful_change_bumps_generation_and_sends_notice(self, db_session):
        service, mail = _service()
        account = await _account(db_session, credential_version=7)
        outcome = await service.change_password(
            db_session,
            account=account,
            current_password="OldPassword1",
            new_password="NewPassword1",
        )
        assert outcome.status is ChangePasswordStatus.changed
        assert outcome.credential_version == 8
        await db_session.refresh(account)
        assert account.credential_version == 8
        assert verify_password("NewPassword1", account.password_credential)
        assert len(mail.change_calls) == 1


# ── Audit ────────────────────────────────────────────────────────────────────


class TestAudit:
    async def test_reset_requested_and_completed_are_security_relevant(self, db_session):
        service, mail = _service()
        account = await _account(db_session)
        await service.request_reset(db_session, email=account.email)
        raw = mail.reset_calls[0]["raw_token"]
        await service.redeem_reset(
            db_session, raw_token=raw, new_password="NewPassword1"
        )

        requested = await _audit_events(
            db_session, TenantAuditEventType.password_reset_requested
        )
        completed = await _audit_events(
            db_session, TenantAuditEventType.password_reset_completed
        )
        assert len(requested) == 1
        assert len(completed) == 1
        assert requested[0].is_security_relevant is True
        assert completed[0].is_security_relevant is True

    async def test_failed_redeem_is_audited_without_token_material(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        await _issue_request(db_session, account, raw_token="expired-audit-token", expires_in=timedelta(seconds=-1))
        await service.redeem_reset(
            db_session, raw_token="expired-audit-token", new_password="NewPassword1"
        )
        failed = await _audit_events(
            db_session, TenantAuditEventType.password_reset_failed
        )
        assert len(failed) == 1
        assert failed[0].is_security_relevant is True
        detail = str(failed[0].detail)
        assert "expired-audit-token" not in detail
        assert hash_reset_token("expired-audit-token") not in detail

    async def test_change_event_has_no_password_or_digest(self, db_session):
        service, _ = _service()
        account = await _account(db_session)
        await service.change_password(
            db_session,
            account=account,
            current_password="OldPassword1",
            new_password="NewPassword1",
        )
        events = await _audit_events(db_session, TenantAuditEventType.password_changed)
        assert len(events) == 1
        assert events[0].is_security_relevant is True
        detail = str(events[0].detail)
        assert "NewPassword1" not in detail
        assert "OldPassword1" not in detail
