"""Email verification for platform-issued accounts.

This service owns the **sign-in admission gate's** one redeemable artefact:
a single-use, 24-hour verification request bound to a platform account and the
address it registered with.  The request is account-scoped: its optional
``tenant_id`` records the workspace it was issued for as **context only** (so
the email, landing page and follow-on login can name and target it), while the
token remains the sole authority.  It issues **no session** on any of its
paths (issue, resend, confirm).  Admission is proven afterwards by a normal
sign-in.

Token handling
--------------
* The raw token is a high-entropy URL-safe value; only a **keyed one-way
  digest** is stored in ``EmailVerificationRequest.token_digest``.  The digest
  uses ``settings.secret_key`` with a verification-specific domain prefix, so a
  verification digest can never equal a password-reset digest for the same raw
  value.
* The raw token exists only in memory between issuance and the outbound link.
  It is never logged, persisted in a record, or returned by a route.
* Lifetime is :data:`VERIFICATION_TOKEN_TTL_HOURS` (24 hours).
* Issuing (registration *or* resend) supersedes every prior ``pending`` request
  for the same account + address, so at most one request is redeemable.
* Redemption is a conditional ``pending -> used`` update **in the same
  transaction** that sets ``PlatformUser.email_status = verified`` and stamps
  ``email_verified_at``.  A concurrent second redemption matches zero rows and
  is refused as already used; neither half can commit alone.

Delivery
--------
Issuance composes the verification link from ``settings.frontend_base_url``
(``<base>/verify-email?token=...``; the public frontend route is
``/verify-email``) and delivers it through
:class:`~app.services.email.platform_mail_dispatcher.PlatformMailDispatcher`
with consumer ``registration_verification`` and the request id as the delivery
correlation.  When the workspace is known it is appended to the link
(``&workspace=<slug>``) and named in the message; the token stays the sole
authority.  The dispatcher never raises: every failure is a typed outcome,
and a failed send leaves the account unverified (the request stays valid for a
later resend).

Resend
------
Resend is **public** because an unverified user has no session.  It takes the
caller's own address, never creates a second account/workspace, and answers
neutrally and identically whether or not an account or live request exists.  An
optional ``workspace`` targets the resent link; when it is absent (or not a
workspace the account belongs to) the account's default-first active workspace
is used, and no workspace knowledge is ever required to resend.  A
neutral response reports only a deployment-level outcome
(``unconfirmed`` / ``unavailable``) — never a per-address "sent" claim that
could disclose account existence; the true per-attempt evidence lives in the
platform delivery record.  Throttling is derived from prior request timestamps
(minimum interval + rolling-window cap); no counter table is added.

Transaction ownership
---------------------
Every method flushes but never commits: the route owns the transaction (the
project's ``get_db`` dependency commits once the response is built).  Mail
dispatch never raises, so a send failure can never roll back an account or
verify an address it should not.
"""
from __future__ import annotations

import enum
import hashlib
import hmac
import logging
import math
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.email_verification_request import (
    EmailVerificationRequest,
    EmailVerificationRequestSource,
    EmailVerificationRequestStatus,
)
from app.db.models.platform_email_delivery import PlatformEmailConsumer
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant
from app.db.models.tenant_audit_event import (
    TenantAuditActorType,
    TenantAuditEventType,
)
from app.db.tenant_scoping import execute_unscoped
from app.services.email.platform_email_availability import (
    PlatformEmailAvailability,
    PlatformEmailAvailabilityView,
    resolve_platform_email_availability,
)
from app.services.email.platform_mail_dispatcher import (
    PlatformMailDispatcher,
    PlatformMailOutcome,
    PlatformMailOutcomeStatus,
)
from app.services.tenancy.platform_account_auth_service import (
    is_valid_email,
    list_active_memberships,
    normalize_email,
    normalize_workspace,
    select_workspace_membership,
)
from app.services.tenancy.root_tenant import get_root_tenant_id
from app.services.tenancy.tenant_audit_service import TenantAuditService

logger = logging.getLogger(__name__)

# ── Token / link ─────────────────────────────────────────────────────────────

#: Verification-link lifetime (the value the check-email screen reports).
VERIFICATION_TOKEN_TTL_HOURS = 24
VERIFICATION_TOKEN_TTL_SECONDS = VERIFICATION_TOKEN_TTL_HOURS * 60 * 60

#: Entropy of the raw URL-safe token (32 random bytes -> ~43 URL-safe chars).
VERIFICATION_TOKEN_ENTROPY_BYTES = 32

#: Domain-separation prefix for the keyed token digest.  Deliberately distinct
#: from the password-reset purpose so the two token families never collide.
_VERIFICATION_TOKEN_DIGEST_PREFIX = "parthenon:email-verification:"

#: Public frontend route that redeems a verification token (query below).
VERIFICATION_LINK_PATH = "/verify-email"

#: Query-string parameter carrying the raw token on the verification page.
VERIFICATION_LINK_TOKEN_PARAM = "token"

#: Query-string parameter carrying the workspace address (slug) the
#: verification was issued for — added only when a workspace is known.
VERIFICATION_LINK_WORKSPACE_PARAM = "workspace"

VERIFICATION_EMAIL_SUBJECT = "Verify your Parthenon email address"

# ── Resend throttling (derived from request history, no counter table) ───────

#: Minimum interval between permitted resends for one account + address.
VERIFICATION_RESEND_INTERVAL_SECONDS = 60

#: Rolling-window cap and window for permitted resends.
VERIFICATION_RESEND_WINDOW_MAX = 3
VERIFICATION_RESEND_WINDOW_SECONDS = 3600


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime) -> datetime:
    """Treat a naive DB timestamp as UTC (timestamptz normally returns aware)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# ── Workspace context (optional, never proof) ───────────────────────────────


async def _load_tenant(
    db: AsyncSession, tenant_id: uuid.UUID | None
) -> Tenant | None:
    """Load a workspace row by id (identity-plane; no scope narrowing)."""
    if tenant_id is None:
        return None
    return (
        await execute_unscoped(db, select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()


async def resolve_workspace_tenant(
    db: AsyncSession,
    *,
    account: PlatformUser,
    workspace: str | None = None,
) -> Tenant | None:
    """Resolve the workspace context for a verification/confirmation.

    Returns the addressed ACTIVE workspace when the account is an active
    member of it; otherwise the account's default-first active workspace
    (``is_default`` then name).  ``None`` when the account has no active
    workspace — no verification path may fail because of a missing workspace.
    The workspace is signage only; the token remains the sole authority.
    """
    memberships = await list_active_memberships(db, user=account)
    if not memberships:
        return None
    requested = normalize_workspace(workspace)
    chosen = select_workspace_membership(memberships, requested) or memberships[0]
    return await _load_tenant(db, chosen.tenant_id)


# ── Token helpers (5.1) ──────────────────────────────────────────────────────


def generate_verification_token() -> str:
    """A fresh high-entropy URL-safe verification token."""
    return secrets.token_urlsafe(VERIFICATION_TOKEN_ENTROPY_BYTES)


def hash_verification_token(raw_token: str) -> str:
    """Keyed one-way digest of the raw token — the only stored pointer form.

    Deterministic for the same token, different for different tokens, and
    domain-separated from the password-reset digest purpose.
    """
    key = get_settings().secret_key.encode("utf-8")
    message = f"{_VERIFICATION_TOKEN_DIGEST_PREFIX}{raw_token}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def frontend_base_url() -> str:
    """The configured browser-facing origin, without a trailing slash."""
    return (get_settings().frontend_base_url or "").rstrip("/")


def build_verification_link(
    raw_token: str, *, workspace: str | None = None
) -> str:
    """Build the absolute single-use verification link handed to the provider.

    The public frontend route is ``/verify-email`` and the token travels as the
    ``token`` query parameter.  When the workspace is known its address (slug)
    is appended as ``workspace`` so the landing page can name it and continue
    into it.  The raw token is URL-quoted and never logged; the workspace is
    context only — the token remains the sole authority.
    """
    token = quote(raw_token, safe="")
    link = (
        f"{frontend_base_url()}{VERIFICATION_LINK_PATH}"
        f"?{VERIFICATION_LINK_TOKEN_PARAM}={token}"
    )
    workspace_slug = (workspace or "").strip().lower()
    if workspace_slug:
        link = (
            f"{link}&{VERIFICATION_LINK_WORKSPACE_PARAM}"
            f"={quote(workspace_slug, safe='')}"
        )
    return link


def compose_verification_message(
    *,
    recipient_email: str,
    raw_token: str,
    workspace_name: str | None = None,
    workspace_slug: str | None = None,
) -> tuple[str, str]:
    """Return ``(subject, body)`` for the verification mail.

    Plain text; exposes only what the recipient needs to verify.  When the
    workspace is known it is named explicitly so the recipient knows where
    they are being signed in; otherwise the message stays workspace-free (the
    workspace is context, never proof).  No token material beyond the link.
    """
    link = build_verification_link(raw_token, workspace=workspace_slug)
    destination = (
        f" the {workspace_name.strip()} workspace in Parthenon"
        if (workspace_name or "").strip()
        else " your Parthenon account"
    )
    body = (
        f"Confirm the email address {recipient_email} and continue to"
        f"{destination} by opening this link:\n\n"
        f"{link}\n\n"
        f"This link can be used once and expires in {VERIFICATION_TOKEN_TTL_HOURS} "
        "hours.\n\n"
        "If you did not create a Parthenon account, you can ignore this email.\n\n"
        "Parthenon"
    )
    return VERIFICATION_EMAIL_SUBJECT, body


# ── Typed result vocabulary ──────────────────────────────────────────────────


class VerificationIssueStatus(str, enum.Enum):
    """Outcome of issuing a verification request and attempting delivery."""

    sent = "sent"
    #: Provider-accepted but not confirmable (integration not yet proven).
    unconfirmed = "unconfirmed"
    #: No usable integration, decryption failure or provider failure.
    unavailable = "unavailable"
    #: Resend refused by the derived throttle — nothing was sent.
    throttled = "throttled"


class VerificationResendStatus(str, enum.Enum):
    """Outcome of the public resend acknowledgement."""

    acknowledged = "acknowledged"
    throttled = "throttled"
    invalid_email = "invalid_email"


class VerificationTokenState(str, enum.Enum):
    """Why a presented verification token is (or is not) redeemable."""

    verified = "verified"
    already_verified = "already_verified"
    expired = "expired"
    consumed = "consumed"
    superseded = "superseded"
    revoked = "revoked"
    unknown = "unknown"


@dataclass(frozen=True)
class VerificationIssueOutcome:
    """Result of issuing one verification request and attempting delivery.

    Carries **no** raw token or digest: the raw token exists only inside the
    outbound message.
    """

    status: VerificationIssueStatus
    request_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    detail: str | None = None
    retry_after_seconds: int | None = None

    @property
    def public_label(self) -> str:
        """The registration-facing label (sent / unconfirmed / unavailable)."""
        if self.status is VerificationIssueStatus.sent:
            return "sent"
        if self.status is VerificationIssueStatus.unconfirmed:
            return "unconfirmed"
        return "unavailable"


@dataclass(frozen=True)
class VerificationResendOutcome:
    """Neutral public-resend result.

    ``neutral_outcome`` is a **deployment-level** label
    (``unconfirmed`` / ``unavailable``) — identical for every visitor, so it
    cannot disclose whether an account exists.
    """

    status: VerificationResendStatus
    availability: PlatformEmailAvailability
    email_available: bool
    neutral_outcome: str
    request_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    retry_after_seconds: int | None = None


@dataclass(frozen=True)
class VerificationConsumeOutcome:
    """Result of redeeming a presented token; carries no session.

    ``workspace_slug`` / ``workspace_name`` are the verification's workspace
    context (from the request when it stored one, otherwise derived from the
    account's active membership).  They are signage only — never proof — and
    are ``None`` when no workspace is known.
    """

    status: VerificationTokenState
    account_id: uuid.UUID | None = None
    request_id: uuid.UUID | None = None
    email_status: EmailStatus | None = None
    email_verified_at: datetime | None = None
    workspace_slug: str | None = None
    workspace_name: str | None = None

    @property
    def admitted(self) -> bool:
        return self.status in (
            VerificationTokenState.verified,
            VerificationTokenState.already_verified,
        )


@dataclass(frozen=True)
class VerificationStatus:
    """Authenticated account verification status (live facts only)."""

    provider_owned: bool
    email: str | None = None
    email_status: EmailStatus | None = None
    email_verified_at: datetime | None = None
    has_live_request: bool = False
    retry_after_seconds: int | None = None


#: Dispatcher outcome -> registration-facing issue outcome.
_DISPATCHER_TO_ISSUE: dict[PlatformMailOutcomeStatus, VerificationIssueStatus] = {
    PlatformMailOutcomeStatus.sent: VerificationIssueStatus.sent,
    PlatformMailOutcomeStatus.unconfirmed: VerificationIssueStatus.unconfirmed,
    PlatformMailOutcomeStatus.unavailable: VerificationIssueStatus.unavailable,
    # A provider failure is not an honest "sent": report it as unavailable so
    # the registration response never claims delivery.
    PlatformMailOutcomeStatus.failed: VerificationIssueStatus.unavailable,
}


def _neutral_outcome(availability: PlatformEmailAvailability) -> str:
    """Deployment-level neutral label for a public resend.

    Never ``sent``: for an arbitrary public address the server cannot confirm a
    per-address send, and a per-address claim would be an enumeration oracle.
    """
    if availability in (
        PlatformEmailAvailability.not_configured,
        PlatformEmailAvailability.failing,
    ):
        return "unavailable"
    return "unconfirmed"


def _is_email_available(availability: PlatformEmailAvailability) -> bool:
    return availability in (
        PlatformEmailAvailability.configured_unverified,
        PlatformEmailAvailability.working,
    )


class EmailVerificationService:
    """Issues, supersedes, throttles and consumes verification requests."""

    def __init__(
        self,
        *,
        audit_service: TenantAuditService | None = None,
        dispatcher_factory: (
            Callable[[AsyncSession], PlatformMailDispatcher] | None
        ) = None,
    ) -> None:
        # Injection seams for focused tests; production resolves both against
        # the caller's session.
        self._audit = audit_service or TenantAuditService()
        self._dispatcher_factory = dispatcher_factory or PlatformMailDispatcher

    def _dispatcher(self, db: AsyncSession) -> PlatformMailDispatcher:
        return self._dispatcher_factory(db)

    # ── Issue / supersede (5.2) ─────────────────────────────────────────────

    async def issue_verification(
        self,
        db: AsyncSession,
        *,
        account: PlatformUser,
        tenant: Tenant | None = None,
        source: EmailVerificationRequestSource = (
            EmailVerificationRequestSource.registration
        ),
        actor_ip: str | None = None,
    ) -> VerificationIssueOutcome:
        """Supersede prior pending requests, create one, and attempt delivery.

        The account is **not** modified.  When the workspace is known it is
        stored on the request (``tenant_id``) and named in the link and the
        message — context only: the token remains the sole authority and a
        request without a workspace still confirms.  Returns a typed outcome;
        a delivery failure is recorded and reported, never raised.
        """
        now = _utcnow()
        recipient = normalize_email(account.email)

        # At most one pending request may remain redeemable per account+address.
        await db.execute(
            update(EmailVerificationRequest)
            .where(
                EmailVerificationRequest.platform_user_id == account.id,
                EmailVerificationRequest.email == recipient,
                EmailVerificationRequest.status
                == EmailVerificationRequestStatus.pending,
            )
            .values(status=EmailVerificationRequestStatus.superseded)
            .execution_options(synchronize_session=False)
        )

        raw_token = generate_verification_token()
        request = EmailVerificationRequest(
            platform_user_id=account.id,
            tenant_id=tenant.id if tenant is not None else None,
            email=recipient,
            token_digest=hash_verification_token(raw_token),
            status=EmailVerificationRequestStatus.pending,
            request_source=source,
            expires_at=now + timedelta(seconds=VERIFICATION_TOKEN_TTL_SECONDS),
        )
        db.add(request)
        await db.flush()

        await self._audit.record(
            db,
            TenantAuditEventType.platform_email_verification_requested,
            tenant_id=await get_root_tenant_id(db),
            actor_type=TenantAuditActorType.tenant_user,
            actor_id=account.id,
            actor_ip=actor_ip,
            target_resource=f"platform_user:{account.id}",
            detail={
                "source": source.value,
                "request_id": str(request.id),
            },
            is_security_relevant=True,
        )

        subject, body = compose_verification_message(
            recipient_email=recipient,
            raw_token=raw_token,
            workspace_name=tenant.name if tenant is not None else None,
            workspace_slug=tenant.slug if tenant is not None else None,
        )
        outcome: PlatformMailOutcome = await self._dispatcher(db).send(
            consumer=PlatformEmailConsumer.registration_verification,
            recipient=recipient,
            subject=subject,
            body=body,
            platform_user_id=account.id,
            correlation_id=request.id,
        )
        status = _DISPATCHER_TO_ISSUE.get(
            outcome.status, VerificationIssueStatus.unavailable
        )
        # Never log the token, digest, link or body — only the account+request.
        logger.info(
            "verification issued account_id=%s request_id=%s source=%s outcome=%s",
            account.id,
            request.id,
            source.value,
            status.value,
        )
        return VerificationIssueOutcome(
            status=status,
            request_id=request.id,
            delivery_id=outcome.delivery_id,
            detail=outcome.error,
        )

    # ── Public resend (5.4) ─────────────────────────────────────────────────

    async def resend_verification(
        self,
        db: AsyncSession,
        *,
        email: str,
        workspace: str | None = None,
        actor_ip: str | None = None,
    ) -> VerificationResendOutcome:
        """Public, throttled, neutral resend.

        ``workspace`` optionally targets the resent link at a workspace; when
        absent (or not one the account belongs to) the account's default-first
        active workspace is used.  No workspace knowledge is ever required —
        resend never fails because of it.

        Never creates an account/workspace and never invalidates the existing
        one.  The acknowledgement is identical for a known account, an unknown
        address, a federated account and an already-verified account.
        """
        availability_view: PlatformEmailAvailabilityView = (
            await resolve_platform_email_availability(db)
        )
        availability = availability_view.status
        neutral = _neutral_outcome(availability)
        available = _is_email_available(availability)

        normalized = normalize_email(email)
        if not is_valid_email(normalized):
            return VerificationResendOutcome(
                status=VerificationResendStatus.invalid_email,
                availability=availability,
                email_available=available,
                neutral_outcome=neutral,
            )

        account = (
            await execute_unscoped(
                db, select(PlatformUser).where(PlatformUser.email == normalized)
            )
        ).scalar_one_or_none()

        # No account / federated / already verified -> neutral, no request, no
        # mail.  The response shape does not change.
        if (
            account is None
            or not account.password_credential
            or account.email_status is EmailStatus.verified
        ):
            return VerificationResendOutcome(
                status=VerificationResendStatus.acknowledged,
                availability=availability,
                email_available=available,
                neutral_outcome=neutral,
            )

        retry_after = await self._resend_retry_after(db, account.id, normalized)
        if retry_after is not None:
            return VerificationResendOutcome(
                status=VerificationResendStatus.throttled,
                availability=availability,
                email_available=available,
                neutral_outcome=neutral,
                retry_after_seconds=retry_after,
            )

        issued = await self.issue_verification(
            db,
            account=account,
            tenant=await resolve_workspace_tenant(
                db, account=account, workspace=workspace
            ),
            source=EmailVerificationRequestSource.resend,
            actor_ip=actor_ip,
        )
        return VerificationResendOutcome(
            status=VerificationResendStatus.acknowledged,
            availability=availability,
            email_available=available,
            neutral_outcome=neutral,
            request_id=issued.request_id,
            delivery_id=issued.delivery_id,
        )

    async def _resend_retry_after(
        self, db: AsyncSession, account_id: uuid.UUID, email: str
    ) -> int | None:
        """Derived throttle; ``None`` when a resend is permitted now."""
        now = _utcnow()
        window_start = now - timedelta(seconds=VERIFICATION_RESEND_WINDOW_SECONDS)
        created = list(
            (
                await execute_unscoped(
                    db,
                    select(EmailVerificationRequest.created_at)
                    .where(
                        EmailVerificationRequest.platform_user_id == account_id,
                        EmailVerificationRequest.email == email,
                        EmailVerificationRequest.created_at >= window_start,
                    )
                    .order_by(EmailVerificationRequest.created_at.asc()),
                )
            )
            .scalars()
            .all()
        )
        if not created:
            return None

        timestamps = [_as_aware(value) for value in created]
        latest = max(timestamps)
        retry_after: int | None = None

        age = (now - latest).total_seconds()
        if age < VERIFICATION_RESEND_INTERVAL_SECONDS:
            retry_after = max(
                1, math.ceil(VERIFICATION_RESEND_INTERVAL_SECONDS - age)
            )

        if len(timestamps) >= VERIFICATION_RESEND_WINDOW_MAX:
            oldest_age = (now - min(timestamps)).total_seconds()
            window_retry = max(
                1, math.ceil(VERIFICATION_RESEND_WINDOW_SECONDS - oldest_age)
            )
            retry_after = (
                window_retry
                if retry_after is None
                else max(retry_after, window_retry)
            )

        return retry_after

    # ── Confirmation (5.3) ──────────────────────────────────────────────────

    async def consume_verification(
        self,
        db: AsyncSession,
        *,
        raw_token: str,
        actor_ip: str | None = None,
    ) -> VerificationConsumeOutcome:
        """Redeem a presented token once; issues no session and no token."""
        if not raw_token:
            return VerificationConsumeOutcome(
                status=VerificationTokenState.unknown
            )

        request = (
            await db.execute(
                select(EmailVerificationRequest)
                .where(
                    EmailVerificationRequest.token_digest
                    == hash_verification_token(raw_token)
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if request is None:
            return VerificationConsumeOutcome(
                status=VerificationTokenState.unknown
            )

        account = (
            await execute_unscoped(
                db,
                select(PlatformUser)
                .where(PlatformUser.id == request.platform_user_id)
                .execution_options(populate_existing=True),
            )
        ).scalar_one_or_none()
        if account is None:
            return VerificationConsumeOutcome(
                status=VerificationTokenState.unknown,
                request_id=request.id,
            )

        # Workspace context for the landing page: the stored workspace when the
        # request carries one, otherwise the account's default-first active
        # workspace.  Missing on both sides is fine — confirmation never fails
        # for lack of a workspace.
        workspace_tenant = await _load_tenant(db, request.tenant_id)
        if workspace_tenant is None:
            workspace_tenant = await resolve_workspace_tenant(db, account=account)
        workspace_slug = (
            workspace_tenant.slug if workspace_tenant is not None else None
        )
        workspace_name = (
            workspace_tenant.name if workspace_tenant is not None else None
        )

        # Re-presenting any link for an already-verified account is a no-op.
        if account.email_status is EmailStatus.verified:
            return VerificationConsumeOutcome(
                status=VerificationTokenState.already_verified,
                account_id=account.id,
                request_id=request.id,
                email_status=EmailStatus.verified,
                email_verified_at=account.email_verified_at,
                workspace_slug=workspace_slug,
                workspace_name=workspace_name,
            )

        now = _utcnow()
        refusal = self._classify(request, now)
        if refusal is not None:
            return VerificationConsumeOutcome(
                status=refusal,
                account_id=account.id,
                request_id=request.id,
                email_status=account.email_status,
                workspace_slug=workspace_slug,
                workspace_name=workspace_name,
            )

        # Conditional single-use transition: one winner under concurrency.
        transitioned = (
            await db.execute(
                update(EmailVerificationRequest)
                .where(
                    EmailVerificationRequest.id == request.id,
                    EmailVerificationRequest.status
                    == EmailVerificationRequestStatus.pending,
                )
                .values(
                    status=EmailVerificationRequestStatus.used,
                    consumed_at=now,
                )
                .returning(EmailVerificationRequest.id)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one_or_none()

        if transitioned is None:
            # A concurrent redemption won the transition (or the row became
            # terminal between resolution and update).  Re-resolve honestly.
            refreshed = (
                await db.execute(
                    select(EmailVerificationRequest)
                    .where(EmailVerificationRequest.id == request.id)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            refreshed_account = (
                await execute_unscoped(
                    db,
                    select(PlatformUser)
                    .where(PlatformUser.id == account.id)
                    .execution_options(populate_existing=True),
                )
            ).scalar_one_or_none()
            if (
                refreshed_account is not None
                and refreshed_account.email_status is EmailStatus.verified
            ):
                return VerificationConsumeOutcome(
                    status=VerificationTokenState.already_verified,
                    account_id=account.id,
                    request_id=request.id,
                    email_status=EmailStatus.verified,
                    email_verified_at=refreshed_account.email_verified_at,
                    workspace_slug=workspace_slug,
                    workspace_name=workspace_name,
                )
            state = (
                self._classify(refreshed, _utcnow())
                if refreshed is not None
                else VerificationTokenState.unknown
            )
            return VerificationConsumeOutcome(
                status=state or VerificationTokenState.consumed,
                account_id=account.id,
                request_id=request.id,
                email_status=(
                    refreshed_account.email_status
                    if refreshed_account is not None
                    else account.email_status
                ),
                workspace_slug=workspace_slug,
                workspace_name=workspace_name,
            )

        # Same transaction: admit the account and stamp the verified time.
        await db.execute(
            update(PlatformUser)
            .where(PlatformUser.id == account.id)
            .values(
                email_status=EmailStatus.verified,
                email_verified_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        account.email_status = EmailStatus.verified
        account.email_verified_at = now

        await self._audit.record(
            db,
            TenantAuditEventType.platform_email_verification_completed,
            tenant_id=await get_root_tenant_id(db),
            actor_type=TenantAuditActorType.tenant_user,
            actor_id=account.id,
            actor_ip=actor_ip,
            target_resource=f"platform_user:{account.id}",
            detail={
                "source": request.request_source.value,
                "request_id": str(request.id),
            },
            is_security_relevant=True,
        )
        logger.info(
            "verification completed account_id=%s request_id=%s",
            account.id,
            request.id,
        )
        return VerificationConsumeOutcome(
            status=VerificationTokenState.verified,
            account_id=account.id,
            request_id=request.id,
            email_status=EmailStatus.verified,
            email_verified_at=now,
            workspace_slug=workspace_slug,
            workspace_name=workspace_name,
        )

    @staticmethod
    def _classify(
        request: EmailVerificationRequest, now: datetime
    ) -> VerificationTokenState | None:
        """Classify a request; ``None`` means pending-and-redeemable."""
        if request.status is EmailVerificationRequestStatus.used:
            return VerificationTokenState.consumed
        if request.status is EmailVerificationRequestStatus.superseded:
            return VerificationTokenState.superseded
        if request.status is EmailVerificationRequestStatus.revoked:
            return VerificationTokenState.revoked
        if request.status is EmailVerificationRequestStatus.expired:
            return VerificationTokenState.expired
        if _as_aware(request.expires_at) <= now:
            return VerificationTokenState.expired
        if request.status is not EmailVerificationRequestStatus.pending:
            return VerificationTokenState.unknown
        return None

    # ── Authenticated status read (5.4) ─────────────────────────────────────

    async def get_status(
        self, db: AsyncSession, *, account: PlatformUser
    ) -> VerificationStatus:
        """Account verification status, live-request flag and retry hint.

        Reveals no request history beyond whether a live pending request exists.
        A federated account (no platform credential) resolves provider-owned.
        """
        if not account.password_credential:
            return VerificationStatus(
                provider_owned=True,
                email=account.email,
            )

        now = _utcnow()
        live_request = (
            await execute_unscoped(
                db,
                select(EmailVerificationRequest.id)
                .where(
                    EmailVerificationRequest.platform_user_id == account.id,
                    EmailVerificationRequest.email == normalize_email(account.email),
                    EmailVerificationRequest.status
                    == EmailVerificationRequestStatus.pending,
                    EmailVerificationRequest.expires_at > now,
                )
                .limit(1),
            )
        ).scalar_one_or_none()

        retry_after: int | None = None
        if account.email_status is EmailStatus.unverified:
            retry_after = await self._resend_retry_after(
                db, account.id, normalize_email(account.email)
            )

        return VerificationStatus(
            provider_owned=False,
            email=account.email,
            email_status=account.email_status,
            email_verified_at=account.email_verified_at,
            has_live_request=live_request is not None,
            retry_after_seconds=retry_after,
        )
