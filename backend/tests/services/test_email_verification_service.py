"""Email verification service tests (token lifecycle, throttle, admission data).

Verification is the sign-in admission gate's only redeemable artefact.  The
service must:

* store only a unique keyed digest (never the raw token);
* supersede older pending requests so at most one is redeemable;
* redeem once in a transaction that also sets ``email_status = verified``;
* refuse expired / used / superseded / unknown tokens with distinct reasons;
* answer public resends neutrally and throttle them from request history;
* issue no session or token on any path;
* report federated accounts as provider-owned.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import re
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models.email_verification_request import (
    EmailVerificationRequest,
    EmailVerificationRequestSource,
    EmailVerificationRequestStatus,
)
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.db.models.tenant_audit_event import TenantAuditEvent, TenantAuditEventType
from app.services.tenancy.email_verification_service import (
    VERIFICATION_RESEND_INTERVAL_SECONDS,
    VERIFICATION_RESEND_WINDOW_MAX,
    VERIFICATION_RESEND_WINDOW_SECONDS,
    VERIFICATION_TOKEN_TTL_HOURS,
    EmailVerificationService,
    VerificationIssueStatus,
    VerificationResendStatus,
    VerificationTokenState,
    build_verification_link,
    compose_verification_message,
    generate_verification_token,
    hash_verification_token,
)
from app.services.tenancy.platform_account_auth_service import hash_password
from tests.services.platform_email_helpers import (
    FakeDispatcherFactory,
    save_smtp_integration,
    unique_email,
)

pytestmark = pytest.mark.asyncio

_TOKEN_RE = re.compile(r"token=([^\s&]+)")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _account(
    db,
    *,
    email: str | None = None,
    password: str | None = "Password1",
    status: EmailStatus = EmailStatus.unverified,
) -> PlatformUser:
    account = PlatformUser(
        sub=f"platform_account:{uuid.uuid4()}",
        email=email or unique_email(),
        display_name="Test Account",
        password_credential=hash_password(password) if password else None,
        email_status=status,
        email_verified_at=_utcnow() if status is EmailStatus.verified else None,
    )
    db.add(account)
    await db.flush()
    return account


async def _configured(db) -> None:
    await save_smtp_integration(db)
    await db.flush()


async def _requests(db) -> list[EmailVerificationRequest]:
    return list(
        (
            await db.execute(
                select(EmailVerificationRequest)
                .order_by(EmailVerificationRequest.created_at)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _workspace(
    db, *, name: str | None = None, slug: str | None = None
) -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(
        name=name or f"Workspace {suffix}",
        slug=slug or f"workspace-{suffix}",
    )
    db.add(tenant)
    await db.flush()
    return tenant


async def _member(
    db,
    account: PlatformUser,
    tenant: Tenant,
    *,
    is_default: bool = False,
) -> TenantUserMembership:
    membership = TenantUserMembership(
        tenant_id=tenant.id,
        user_id=account.id,
        tenant_role="member",
        status=TenantUserMembershipStatus.active,
        is_default=is_default,
    )
    db.add(membership)
    await db.flush()
    return membership


def _raw_from(factory: FakeDispatcherFactory, index: int = 0) -> str:
    return unquote(_TOKEN_RE.search(factory.dispatcher.calls[index]["body"]).group(1))


class TestTokenDigest:
    def test_digest_is_deterministic_and_different_per_token(self):
        raw = generate_verification_token()
        assert hash_verification_token(raw) == hash_verification_token(raw)
        assert hash_verification_token(raw) != hash_verification_token(
            generate_verification_token()
        )
        assert len(hash_verification_token(raw)) == 64

    def test_digest_is_keyed_and_purpose_separated_from_plain_and_reset(self):
        raw = generate_verification_token()
        digest = hash_verification_token(raw)
        plain = hashlib.sha256(raw.encode()).hexdigest()
        assert digest != plain
        # A reset-purpose HMAC (different domain prefix) must differ.
        key = get_settings().secret_key.encode()
        reset_digest = hmac.new(
            key, f"parthenon:password-reset:{raw}".encode(), hashlib.sha256
        ).hexdigest()
        assert digest != reset_digest

    def test_generated_tokens_are_high_entropy_urlsafe(self):
        tokens = {generate_verification_token() for _ in range(20)}
        assert len(tokens) == 20
        assert all(len(token) >= 40 for token in tokens)

    def test_link_and_message_carry_the_token_but_no_account_detail(self):
        raw = generate_verification_token()
        link = build_verification_link(raw)
        assert "/verify-email?token=" in link
        subject, body = compose_verification_message(
            recipient_email="user@example.test", raw_token=raw
        )
        assert raw in body
        assert "verify-email" in body
        assert "workspace" not in body.lower()
        assert "role" not in body.lower()
        assert subject


class TestIssueAndSupersede:
    async def test_issue_stores_only_a_unique_digest(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        service = EmailVerificationService(dispatcher_factory=factory)

        outcome = await service.issue_verification(db_session, account=account)
        await db_session.flush()
        assert outcome.status is VerificationIssueStatus.sent
        assert outcome.request_id is not None

        body = factory.dispatcher.calls[0]["body"]
        raw = unquote(_TOKEN_RE.search(body).group(1))
        rows = await _requests(db_session)
        assert len(rows) == 1
        request = rows[0]
        assert request.token_digest == hash_verification_token(raw)
        assert request.token_digest != raw
        assert raw not in request.email

    async def test_no_raw_token_column_or_field_anywhere(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        await EmailVerificationService(dispatcher_factory=factory).issue_verification(
            db_session, account=account
        )
        await db_session.flush()
        request = (await _requests(db_session))[0]
        raw = unquote(
            _TOKEN_RE.search(factory.dispatcher.calls[0]["body"]).group(1)
        )
        columns = {column.name for column in EmailVerificationRequest.__table__.columns}
        assert "token" not in columns
        assert "raw_token" not in columns
        for column in EmailVerificationRequest.__table__.columns:
            value = getattr(request, column.key, None)
            assert value != raw

    async def test_issue_supersedes_every_prior_pending_request(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        service = EmailVerificationService(dispatcher_factory=factory)

        await service.issue_verification(db_session, account=account)
        await service.issue_verification(
            db_session, account=account, source=EmailVerificationRequestSource.resend
        )
        await db_session.flush()

        rows = await _requests(db_session)
        assert len(rows) == 2
        assert rows[0].status is EmailVerificationRequestStatus.superseded
        assert rows[1].status is EmailVerificationRequestStatus.pending
        pending = [r for r in rows if r.status is EmailVerificationRequestStatus.pending]
        assert len(pending) == 1

    async def test_issue_sets_24_hour_expiry(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        await EmailVerificationService(dispatcher_factory=factory).issue_verification(
            db_session, account=account
        )
        await db_session.flush()
        request = (await _requests(db_session))[0]
        expires = request.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        delta = expires - _utcnow()
        assert timedelta(hours=VERIFICATION_TOKEN_TTL_HOURS - 1) < delta <= timedelta(
            hours=VERIFICATION_TOKEN_TTL_HOURS
        )

    async def test_issue_outcome_carries_no_session_artefact(self, db_session):
        account = await _account(db_session)
        outcome = await EmailVerificationService(
            dispatcher_factory=FakeDispatcherFactory()
        ).issue_verification(db_session, account=account)
        field_names = {f.name for f in dataclasses.fields(outcome)}
        assert "token" not in field_names
        assert "access_token" not in field_names
        assert "session" not in field_names
        assert not hasattr(outcome, "raw_token")


class TestConsume:
    async def _issued(self, db_session, factory=None):
        factory = factory or FakeDispatcherFactory()
        account = await _account(db_session)
        await EmailVerificationService(dispatcher_factory=factory).issue_verification(
            db_session, account=account
        )
        await db_session.flush()
        request = (await _requests(db_session))[0]
        raw = unquote(_TOKEN_RE.search(factory.dispatcher.calls[0]["body"]).group(1))
        return account, request, raw

    async def test_consume_marks_request_used_and_account_verified_together(
        self, db_session
    ):
        account, request, raw = await self._issued(db_session)
        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )
        await db_session.flush()

        assert outcome.status is VerificationTokenState.verified
        assert outcome.admitted is True
        assert outcome.email_status is EmailStatus.verified
        await db_session.refresh(request)
        await db_session.refresh(account)
        assert request.status is EmailVerificationRequestStatus.used
        assert request.consumed_at is not None
        assert account.email_status is EmailStatus.verified
        assert account.email_verified_at is not None

    async def test_consume_outcome_carries_no_session(self, db_session):
        _, _, raw = await self._issued(db_session)
        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )
        field_names = {f.name for f in dataclasses.fields(outcome)}
        assert "token" not in field_names
        assert "access_token" not in field_names
        assert "refresh_token" not in field_names

    async def test_second_consume_is_consumed_and_does_not_readmit(self, db_session):
        account, request, raw = await self._issued(db_session)
        service = EmailVerificationService()
        first = await service.consume_verification(db_session, raw_token=raw)
        await db_session.flush()
        second = await service.consume_verification(db_session, raw_token=raw)
        await db_session.flush()

        assert first.status is VerificationTokenState.verified
        # The account is now verified, so a re-presented link reports that
        # state without a second write.
        assert second.status is VerificationTokenState.already_verified
        await db_session.refresh(request)
        assert request.status is EmailVerificationRequestStatus.used

    async def test_already_verified_repeat_writes_no_new_completion_audit(
        self, db_session
    ):
        _, _, raw = await self._issued(db_session)
        service = EmailVerificationService()
        await service.consume_verification(db_session, raw_token=raw)
        await db_session.flush()
        count_after_first = (
            await db_session.execute(
                select(func.count()).select_from(TenantAuditEvent).where(
                    TenantAuditEvent.event_type
                    == TenantAuditEventType.platform_email_verification_completed
                )
            )
        ).scalar_one()
        await service.consume_verification(db_session, raw_token=raw)
        await db_session.flush()
        count_after_second = (
            await db_session.execute(
                select(func.count()).select_from(TenantAuditEvent).where(
                    TenantAuditEvent.event_type
                    == TenantAuditEventType.platform_email_verification_completed
                )
            )
        ).scalar_one()
        assert count_after_second == count_after_first == 1

    async def test_expired_token_is_refused(self, db_session):
        account = await _account(db_session)
        raw = generate_verification_token()
        db_session.add(
            EmailVerificationRequest(
                platform_user_id=account.id,
                email=account.email,
                token_digest=hash_verification_token(raw),
                status=EmailVerificationRequestStatus.pending,
                request_source=EmailVerificationRequestSource.registration,
                expires_at=_utcnow() - timedelta(seconds=1),
            )
        )
        await db_session.flush()

        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )
        assert outcome.status is VerificationTokenState.expired
        assert outcome.admitted is False
        await db_session.refresh(account)
        assert account.email_status is EmailStatus.unverified

    async def test_boundary_just_inside_expiry_succeeds_and_just_after_fails(
        self, db_session
    ):
        for delta, expected in (
            (timedelta(seconds=30), VerificationTokenState.verified),
            (timedelta(seconds=-1), VerificationTokenState.expired),
        ):
            account = await _account(db_session)
            raw = generate_verification_token()
            db_session.add(
                EmailVerificationRequest(
                    platform_user_id=account.id,
                    email=account.email,
                    token_digest=hash_verification_token(raw),
                    status=EmailVerificationRequestStatus.pending,
                    request_source=EmailVerificationRequestSource.registration,
                    expires_at=_utcnow() + delta,
                )
            )
            await db_session.flush()
            outcome = await EmailVerificationService().consume_verification(
                db_session, raw_token=raw
            )
            assert outcome.status is expected

    async def test_superseded_token_is_refused_with_its_reason(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        service = EmailVerificationService(dispatcher_factory=factory)
        await service.issue_verification(db_session, account=account)
        await db_session.flush()
        first_raw = unquote(
            _TOKEN_RE.search(factory.dispatcher.calls[0]["body"]).group(1)
        )
        await service.issue_verification(
            db_session, account=account, source=EmailVerificationRequestSource.resend
        )
        await db_session.flush()

        outcome = await service.consume_verification(
            db_session, raw_token=first_raw
        )
        assert outcome.status is VerificationTokenState.superseded

    async def test_unknown_token_is_refused_without_disclosure(self, db_session):
        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=generate_verification_token()
        )
        assert outcome.status is VerificationTokenState.unknown
        assert outcome.account_id is None

    async def test_empty_token_is_unknown(self, db_session):
        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token="   "
        )
        assert outcome.status is VerificationTokenState.unknown

    async def test_rollback_leaves_the_token_redeemable(self, db_session):
        """Neither the request transition nor the account verification commits
        alone: rolling back the unit of work restores both."""
        account, request, raw = await self._issued(db_session)
        service = EmailVerificationService()
        request_id = request.id
        account_id = account.id

        # A savepoint stands in for the caller's unit of work: the issuance
        # stays in the outer transaction while the redemption is rolled back.
        with pytest.raises(RuntimeError):
            async with db_session.begin_nested():
                outcome = await service.consume_verification(
                    db_session, raw_token=raw
                )
                assert outcome.status is VerificationTokenState.verified
                await db_session.flush()
                raise RuntimeError("simulated failure after the writes")

        db_session.expire_all()
        refreshed = (
            await db_session.execute(
                select(EmailVerificationRequest).where(
                    EmailVerificationRequest.id == request_id
                )
            )
        ).scalar_one()
        refreshed_account = (
            await db_session.execute(
                select(PlatformUser).where(PlatformUser.id == account_id)
            )
        ).scalar_one()
        assert refreshed.status is EmailVerificationRequestStatus.pending
        assert refreshed_account.email_status is EmailStatus.unverified

        retried = await service.consume_verification(db_session, raw_token=raw)
        assert retried.status is VerificationTokenState.verified
        await db_session.flush()
        await db_session.refresh(refreshed_account)
        assert refreshed_account.email_status is EmailStatus.verified


class TestResend:
    async def test_resend_creates_a_new_request_and_supersedes_the_old(
        self, db_session
    ):
        await _configured(db_session)
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        service = EmailVerificationService(dispatcher_factory=factory)
        await service.issue_verification(db_session, account=account)
        await db_session.flush()
        # Move the initial registration request outside the minimum interval so
        # the resend is permitted (the throttle itself is tested separately).
        first = (await _requests(db_session))[0]
        first.created_at = _utcnow() - timedelta(minutes=5)
        await db_session.flush()

        outcome = await service.resend_verification(
            db_session, email=account.email
        )
        await db_session.flush()
        assert outcome.status is VerificationResendStatus.acknowledged
        rows = await _requests(db_session)
        assert [r.status for r in rows] == [
            EmailVerificationRequestStatus.superseded,
            EmailVerificationRequestStatus.pending,
        ]

    async def test_resend_inside_interval_is_throttled_and_sends_nothing(
        self, db_session
    ):
        await _configured(db_session)
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        service = EmailVerificationService(dispatcher_factory=factory)
        await service.issue_verification(db_session, account=account)
        await db_session.flush()
        sends_before = len(factory.dispatcher.calls)

        outcome = await service.resend_verification(
            db_session, email=account.email
        )
        await db_session.flush()
        assert outcome.status is VerificationResendStatus.throttled
        assert outcome.retry_after_seconds is not None
        assert 0 < outcome.retry_after_seconds <= VERIFICATION_RESEND_INTERVAL_SECONDS
        assert len(factory.dispatcher.calls) == sends_before
        assert len(await _requests(db_session)) == 1

    async def test_resend_window_cap_is_throttled(self, db_session):
        await _configured(db_session)
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        now = _utcnow()
        for index in range(VERIFICATION_RESEND_WINDOW_MAX):
            db_session.add(
                EmailVerificationRequest(
                    platform_user_id=account.id,
                    email=account.email,
                    token_digest=hash_verification_token(f"old-{index}"),
                    status=EmailVerificationRequestStatus.superseded,
                    request_source=EmailVerificationRequestSource.resend,
                    expires_at=now + timedelta(hours=1),
                    created_at=now - timedelta(minutes=2),
                )
            )
        await db_session.flush()

        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(db_session, email=account.email)
        assert outcome.status is VerificationResendStatus.throttled
        assert outcome.retry_after_seconds is not None
        assert outcome.retry_after_seconds > VERIFICATION_RESEND_INTERVAL_SECONDS
        assert outcome.retry_after_seconds <= VERIFICATION_RESEND_WINDOW_SECONDS
        assert factory.dispatcher.calls == []

    async def test_neutral_resend_is_identical_for_unknown_federated_and_verified(
        self, db_session
    ):
        await _configured(db_session)
        factory = FakeDispatcherFactory()
        service = EmailVerificationService(dispatcher_factory=factory)
        unverified = await _account(db_session)
        federated = await _account(db_session, password=None)
        verified = await _account(db_session, status=EmailStatus.verified)

        shapes = []
        for email in (
            unique_email("nobody"),
            federated.email,
            verified.email,
        ):
            outcome = await service.resend_verification(db_session, email=email)
            shapes.append(
                (
                    outcome.status,
                    outcome.neutral_outcome,
                    outcome.email_available,
                    outcome.retry_after_seconds,
                )
            )
            assert outcome.request_id is None
        assert shapes[0] == shapes[1] == shapes[2]
        # No account was created, no request issued and no mail sent for the
        # neutral addresses.
        assert factory.dispatcher.calls == []
        assert await _requests(db_session) == []

    async def test_resend_reports_unavailable_deployment_honestly(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(db_session, email=account.email)
        assert outcome.email_available is False
        assert outcome.neutral_outcome == "unavailable"

    async def test_resend_for_federated_account_sends_nothing(self, db_session):
        await _configured(db_session)
        factory = FakeDispatcherFactory()
        federated = await _account(db_session, password=None)
        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(db_session, email=federated.email)
        assert outcome.status is VerificationResendStatus.acknowledged
        assert outcome.request_id is None
        assert factory.dispatcher.calls == []

    async def test_invalid_email_is_reported(self, db_session):
        outcome = await EmailVerificationService().resend_verification(
            db_session, email="not-an-email"
        )
        assert outcome.status is VerificationResendStatus.invalid_email


class TestStatus:
    async def test_unverified_status_reports_live_request_and_retry_hint(
        self, db_session
    ):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        await EmailVerificationService(dispatcher_factory=factory).issue_verification(
            db_session, account=account
        )
        await db_session.flush()

        status = await EmailVerificationService().get_status(
            db_session, account=account
        )
        assert status.provider_owned is False
        assert status.email_status is EmailStatus.unverified
        assert status.has_live_request is True
        assert status.retry_after_seconds is not None

    async def test_verified_status_has_no_retry_hint(self, db_session):
        account = await _account(db_session, status=EmailStatus.verified)
        status = await EmailVerificationService().get_status(
            db_session, account=account
        )
        assert status.email_status is EmailStatus.verified
        assert status.has_live_request is False
        assert status.retry_after_seconds is None

    async def test_federated_account_is_provider_owned(self, db_session):
        account = await _account(db_session, password=None)
        status = await EmailVerificationService().get_status(
            db_session, account=account
        )
        assert status.provider_owned is True
        assert status.email_status is None


class TestWorkspaceContext:
    """The workspace is optional context — named, never proof.

    The request stores it when known; the link appends ``&workspace=<slug>``;
    the message names it; confirmation returns it.  A request without a
    workspace (pre-change / workspace-less) still confirms and derives the
    workspace from the account's active membership.
    """

    async def test_issue_stores_workspace_and_names_it_in_link_and_message(
        self, db_session
    ):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        workspace = await _workspace(db_session, name="Acme Labs")

        await EmailVerificationService(
            dispatcher_factory=factory
        ).issue_verification(db_session, account=account, tenant=workspace)
        await db_session.flush()

        request = (await _requests(db_session))[0]
        assert request.tenant_id == workspace.id

        body = factory.dispatcher.calls[0]["body"]
        assert f"workspace={workspace.slug}" in body
        assert "Acme Labs" in body
        # The raw token still travels (sole authority) and is not stored.
        assert _raw_from(factory) in unquote(body)
        assert hash_verification_token(_raw_from(factory)) == request.token_digest

    async def test_issue_without_workspace_stays_workspace_free(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)

        await EmailVerificationService(
            dispatcher_factory=factory
        ).issue_verification(db_session, account=account)
        await db_session.flush()

        assert (await _requests(db_session))[0].tenant_id is None
        body = factory.dispatcher.calls[0]["body"]
        assert "workspace=" not in body
        assert "workspace" not in body.lower()

    async def test_confirm_returns_the_stored_workspace(self, db_session):
        factory = FakeDispatcherFactory()
        account = await _account(db_session)
        workspace = await _workspace(db_session, name="Stored Workspace")
        service = EmailVerificationService(dispatcher_factory=factory)
        await service.issue_verification(
            db_session, account=account, tenant=workspace
        )
        await db_session.flush()

        outcome = await service.consume_verification(
            db_session, raw_token=_raw_from(factory)
        )
        assert outcome.status is VerificationTokenState.verified
        assert outcome.workspace_slug == workspace.slug
        assert outcome.workspace_name == "Stored Workspace"

    async def test_legacy_request_derives_workspace_from_the_account(self, db_session):
        """A pre-change request (no stored workspace) still confirms; the
        workspace is derived from the account's default-first membership."""
        account = await _account(db_session)
        other = await _workspace(db_session, name="Other Workspace")
        default = await _workspace(db_session, name="Default Workspace")
        await _member(db_session, account, other)
        await _member(db_session, account, default, is_default=True)
        raw = generate_verification_token()
        db_session.add(
            EmailVerificationRequest(
                platform_user_id=account.id,
                tenant_id=None,
                email=account.email,
                token_digest=hash_verification_token(raw),
                status=EmailVerificationRequestStatus.pending,
                request_source=EmailVerificationRequestSource.registration,
                expires_at=_utcnow() + timedelta(hours=1),
            )
        )
        await db_session.flush()

        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )

        assert outcome.status is VerificationTokenState.verified
        assert outcome.workspace_slug == default.slug
        assert outcome.workspace_name == "Default Workspace"

    async def test_legacy_request_without_any_workspace_still_confirms(
        self, db_session
    ):
        account = await _account(db_session)
        raw = generate_verification_token()
        db_session.add(
            EmailVerificationRequest(
                platform_user_id=account.id,
                tenant_id=None,
                email=account.email,
                token_digest=hash_verification_token(raw),
                status=EmailVerificationRequestStatus.pending,
                request_source=EmailVerificationRequestSource.registration,
                expires_at=_utcnow() + timedelta(hours=1),
            )
        )
        await db_session.flush()

        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )

        assert outcome.status is VerificationTokenState.verified
        assert outcome.workspace_slug is None
        assert outcome.workspace_name is None

    async def test_refusals_carry_the_workspace_too(self, db_session):
        account = await _account(db_session)
        workspace = await _workspace(db_session, name="Expired Workspace")
        raw = generate_verification_token()
        db_session.add(
            EmailVerificationRequest(
                platform_user_id=account.id,
                tenant_id=workspace.id,
                email=account.email,
                token_digest=hash_verification_token(raw),
                status=EmailVerificationRequestStatus.pending,
                request_source=EmailVerificationRequestSource.registration,
                expires_at=_utcnow() - timedelta(seconds=1),
            )
        )
        await db_session.flush()

        outcome = await EmailVerificationService().consume_verification(
            db_session, raw_token=raw
        )
        assert outcome.status is VerificationTokenState.expired
        assert outcome.workspace_slug == workspace.slug
        assert outcome.workspace_name == "Expired Workspace"


class TestResendWorkspaceContext:
    async def _aged_initial_request(self, db_session, account):
        factory = FakeDispatcherFactory()
        await EmailVerificationService(
            dispatcher_factory=factory
        ).issue_verification(db_session, account=account)
        await db_session.flush()
        first = (await _requests(db_session))[0]
        first.created_at = _utcnow() - timedelta(minutes=5)
        await db_session.flush()
        return factory

    async def test_resend_targets_the_requested_workspace(self, db_session):
        await _configured(db_session)
        account = await _account(db_session)
        default = await _workspace(db_session, name="Default W")
        targeted = await _workspace(db_session, name="Targeted Workspace")
        await _member(db_session, account, default, is_default=True)
        await _member(db_session, account, targeted)
        factory = await self._aged_initial_request(db_session, account)

        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(
            db_session, email=account.email, workspace=targeted.slug
        )
        await db_session.flush()

        assert outcome.status is VerificationResendStatus.acknowledged
        pending = [
            row
            for row in await _requests(db_session)
            if row.status is EmailVerificationRequestStatus.pending
        ]
        assert len(pending) == 1
        assert pending[0].tenant_id == targeted.id
        assert f"workspace={targeted.slug}" in factory.dispatcher.calls[-1]["body"]
        assert "Targeted Workspace" in factory.dispatcher.calls[-1]["body"]

    async def test_resend_without_workspace_uses_the_default_membership(
        self, db_session
    ):
        await _configured(db_session)
        account = await _account(db_session)
        other = await _workspace(db_session, name="Other W")
        default = await _workspace(db_session, name="Default W")
        await _member(db_session, account, other)
        await _member(db_session, account, default, is_default=True)
        factory = await self._aged_initial_request(db_session, account)

        await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(db_session, email=account.email)
        await db_session.flush()

        pending = [
            row
            for row in await _requests(db_session)
            if row.status is EmailVerificationRequestStatus.pending
        ]
        assert pending[0].tenant_id == default.id

    async def test_resend_with_unknown_workspace_does_not_fail(self, db_session):
        await _configured(db_session)
        account = await _account(db_session)
        default = await _workspace(db_session, name="Default W")
        await _member(db_session, account, default, is_default=True)
        factory = await self._aged_initial_request(db_session, account)

        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(
            db_session, email=account.email, workspace="does-not-exist"
        )
        await db_session.flush()

        assert outcome.status is VerificationResendStatus.acknowledged
        pending = [
            row
            for row in await _requests(db_session)
            if row.status is EmailVerificationRequestStatus.pending
        ]
        assert pending[0].tenant_id == default.id

    async def test_resend_without_any_workspace_still_sends(self, db_session):
        await _configured(db_session)
        account = await _account(db_session)
        factory = await self._aged_initial_request(db_session, account)

        outcome = await EmailVerificationService(
            dispatcher_factory=factory
        ).resend_verification(db_session, email=account.email, workspace=None)
        await db_session.flush()

        assert outcome.status is VerificationResendStatus.acknowledged
        pending = [
            row
            for row in await _requests(db_session)
            if row.status is EmailVerificationRequestStatus.pending
        ]
        assert pending[0].tenant_id is None
