"""Password lifecycle for platform-issued accounts — reset and change.

This is the single owner of the credential lifecycle for platform accounts
(email + bcrypt credential).  It issues and redeems single-use, short-lived
reset tokens, replaces the credential, advances the account-wide credential
generation, applies the existing password rules and records the security audit
events.  It contains **no HTTP logic**; the public and authenticated routes call
the methods below.

Reset token handling
--------------------
* The raw token is a high-entropy URL-safe value; only its **keyed digest**
  (HMAC-SHA256 under ``settings.secret_key`` with a password-reset domain
  prefix) is stored in ``PasswordResetRequest.token_reference``.  The raw token
  exists only in memory between issuance and the mail dispatch.
* Lifetime is :data:`RESET_TOKEN_TTL_MINUTES` (30 minutes).
* Issuing a request supersedes every prior ``pending`` request for the account
  (``revoked`` + ``is_superseded``), so at most one request is redeemable.
* Redemption is a conditional ``pending -> consumed`` update.  A concurrent
  second redemption matches zero rows and is refused, so a token can never be
  consumed twice.
* Password rules are validated **before** consumption: a rejected candidate
  leaves the token usable.

Session invalidation
--------------------
``PlatformUser.credential_version`` is the account-wide invalidation point.
Both reset and change advance it and stamp ``password_changed_at`` and
``credential_invalidated_at``.  Reset mints no session; the change route
re-mints the acting session at the new generation (HTTP batch).  This module
never touches ``email_status`` / ``email_verified_at`` — reset is not
verification.

Throttling
----------
Two deliberately different layers, both derived without a counter table:

* per source (IP): an in-process sliding window (same shape as
  :func:`app.services.tenancy.tenant_registration_service._throttle_check`),
  returning a retry hint the route maps to ``429``;
* per account: derived from prior request ``created_at`` values (minimum
  interval + rolling-window cap); a throttled request is **silent** (neutral
  response, no row, no mail) so it cannot disclose account existence.  The
  suppressed attempt is audited for operators.

Transaction ownership
---------------------
Every method flushes but never commits: the route owns the transaction (the
project's ``get_db`` dependency commits once the response is built).  Mail
dispatch never raises, so a send failure can never roll back a valid credential
replacement or a created reset request.
"""
from __future__ import annotations

import enum
import hashlib
import hmac
import logging
import math
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.password_reset_request import (
    PasswordResetRequest,
    PasswordResetSource,
    PasswordResetStatus,
)
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant_audit_event import (
    TenantAuditActorType,
    TenantAuditEventType,
)
from app.services.email.platform_email_availability import (
    PlatformEmailAvailability,
    resolve_platform_email_availability,
)
from app.services.tenancy.platform_account_auth_service import (
    hash_password,
    is_valid_email,
    normalize_email,
    validate_password_rules,
    verify_password,
)
from app.services.tenancy.platform_account_mail_service import (
    PasswordMailResult,
    PlatformAccountMailService,
)
from app.services.tenancy.root_tenant import get_root_tenant_id
from app.services.tenancy.tenant_audit_service import TenantAuditService

logger = logging.getLogger(__name__)

# ── Reset token ──────────────────────────────────────────────────────────────

#: Reset-link lifetime (the value the capability probe reports).
RESET_TOKEN_TTL_MINUTES = 30
RESET_TOKEN_TTL_SECONDS = RESET_TOKEN_TTL_MINUTES * 60

#: Entropy of the raw URL-safe token (32 random bytes -> ~43 URL-safe chars).
RESET_TOKEN_ENTROPY_BYTES = 32

#: Domain-separation prefix for the keyed token digest.
_RESET_TOKEN_DIGEST_PREFIX = "parthenon:password-reset:"

# ── Per-source throttling (in-process sliding window) ────────────────────────

SOURCE_THROTTLE_MAX_REQUESTS = 5
SOURCE_THROTTLE_WINDOW_SECONDS = 3600.0  # 1 hour

# ── Per-account silent throttling (derived from request history) ─────────────

ACCOUNT_THROTTLE_MIN_INTERVAL_SECONDS = 60
ACCOUNT_THROTTLE_WINDOW_MAX = 3
ACCOUNT_THROTTLE_WINDOW_SECONDS = 3600

_source_attempts: dict[str, list[float]] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime) -> datetime:
    """Treat a naive DB timestamp as UTC (timestamptz normally returns aware)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def generate_reset_token() -> str:
    """A fresh high-entropy URL-safe reset token."""
    return secrets.token_urlsafe(RESET_TOKEN_ENTROPY_BYTES)


def hash_reset_token(raw_token: str) -> str:
    """Keyed one-way digest of the raw token — the only stored pointer form."""
    key = get_settings().secret_key.encode("utf-8")
    message = f"{_RESET_TOKEN_DIGEST_PREFIX}{raw_token}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def reset_request_throttle_check(source_key: str) -> int | None:
    """Per-source sliding window; returns a retry hint in seconds or ``None``.

    Mirrors the registration path's in-process window.  Records the attempt
    when it is allowed.  The route maps a non-``None`` hint to ``429`` — this
    refusal is independent of whether an account exists, so it is safe to show.
    """
    if not source_key:
        return None
    now = time.monotonic()
    recent = [
        stamp
        for stamp in _source_attempts.get(source_key, [])
        if now - stamp < SOURCE_THROTTLE_WINDOW_SECONDS
    ]
    if len(recent) >= SOURCE_THROTTLE_MAX_REQUESTS:
        _source_attempts[source_key] = recent
        oldest = min(recent)
        return max(1, math.ceil(SOURCE_THROTTLE_WINDOW_SECONDS - (now - oldest)))
    recent.append(now)
    _source_attempts[source_key] = recent
    return None


# ── Typed result vocabulary ──────────────────────────────────────────────────


class ResetTokenState(str, enum.Enum):
    """Why a presented reset token is (or is not) redeemable."""

    valid = "valid"
    expired = "expired"
    consumed = "consumed"
    superseded = "superseded"
    revoked = "revoked"
    unknown = "unknown"
    #: Reserved shared UI vocabulary (the email-verification flow); the reset
    #: path never produces it because a reset never verifies an address.
    already_verified = "already_verified"


class ResetRequestStatus(str, enum.Enum):
    """Outcome of a reset-request attempt."""

    #: An account existed; a request row was created and mail was attempted.
    completed = "completed"
    #: No account for the address — neutral, no row, no mail.
    no_account = "no_account"
    #: Federated-only account — the documented disclosure, no row, no mail.
    federated = "federated"
    #: Per-account silent throttle — neutral, no row, no mail.
    throttled = "throttled"
    #: Per-source throttle — the visible ``429`` refusal, no row, no mail.
    source_throttled = "source_throttled"
    #: Syntactically invalid address — caller's own input, mapped to ``422``.
    invalid_email = "invalid_email"


class ResetRedemptionStatus(str, enum.Enum):
    """Outcome of a reset-redemption attempt."""

    completed = "completed"
    expired = "expired"
    consumed = "consumed"
    superseded = "superseded"
    revoked = "revoked"
    unknown = "unknown"
    already_verified = "already_verified"  # reserved; never produced here
    weak_password = "weak_password"
    federated_account = "federated_account"


class ChangePasswordStatus(str, enum.Enum):
    """Outcome of a signed-in password change."""

    changed = "changed"
    invalid_current_password = "invalid_current_password"
    federated = "federated"
    weak_password = "weak_password"


@dataclass(frozen=True)
class ResolvedResetToken:
    """A presented token resolved against the request record."""

    state: ResetTokenState
    request: PasswordResetRequest | None = None
    account: PlatformUser | None = None


@dataclass(frozen=True)
class ResetRequestOutcome:
    """Result of issuing a reset request.

    ``mail`` is the true delivery outcome; ``request`` is the created row (or
    ``None``).  The **public** route must not echo per-account fields — it
    returns the same neutral acknowledgement for ``completed``, ``no_account``
    and ``throttled``.
    """

    status: ResetRequestStatus
    request: PasswordResetRequest | None = None
    mail: PasswordMailResult | None = None
    retry_after_seconds: int | None = None
    account_id: uuid.UUID | None = None

    @property
    def is_neutral(self) -> bool:
        """True for the non-enumerable acknowledgements."""
        return self.status in (
            ResetRequestStatus.completed,
            ResetRequestStatus.no_account,
            ResetRequestStatus.throttled,
        )


@dataclass(frozen=True)
class ResetRedemptionOutcome:
    """Result of redeeming a reset token."""

    status: ResetRedemptionStatus
    request_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    credential_version: int | None = None
    mail: PasswordMailResult | None = None
    reason: str | None = None
    #: The account's verification state, so a completion surface can state that
    #: an unverified account remains blocked (reset never verifies).
    email_status: EmailStatus | None = None

    @property
    def is_completed(self) -> bool:
        return self.status is ResetRedemptionStatus.completed


@dataclass(frozen=True)
class ChangePasswordOutcome:
    """Result of a signed-in password change."""

    status: ChangePasswordStatus
    reason: str | None = None
    credential_version: int | None = None
    mail: PasswordMailResult | None = None
    email_status: EmailStatus | None = None

    @property
    def is_changed(self) -> bool:
        return self.status is ChangePasswordStatus.changed


@dataclass(frozen=True)
class PasswordLifecycleCapability:
    """Account-free capability probe for the forgot-password surface."""

    email_available: bool
    email_status: PlatformEmailAvailability
    reset_link_ttl_minutes: int


class PlatformPasswordLifecycleService:
    """Issues, resolves and redeems reset tokens; replaces credentials."""

    def __init__(
        self,
        *,
        audit_service: TenantAuditService | None = None,
        mail_service: PlatformAccountMailService | None = None,
    ) -> None:
        self._audit = audit_service or TenantAuditService()
        self._mail = mail_service or PlatformAccountMailService()

    # ── Capability (4.5) ────────────────────────────────────────────────────

    @staticmethod
    async def describe_capability(db: AsyncSession) -> PasswordLifecycleCapability:
        """Report reset-mail availability and the link lifetime.

        Public and account-free: it derives from the platform availability
        resolver and carries no per-address behaviour.  Mail is available when
        the integration is ``working`` or ``configured_unverified``; it is
        unavailable for ``not_configured`` / ``failing``.
        """
        availability = await resolve_platform_email_availability(db)
        available = availability.status in (
            PlatformEmailAvailability.working,
            PlatformEmailAvailability.configured_unverified,
        )
        return PasswordLifecycleCapability(
            email_available=available,
            email_status=availability.status,
            reset_link_ttl_minutes=RESET_TOKEN_TTL_MINUTES,
        )

    # ── Issue (2.1) ─────────────────────────────────────────────────────────

    async def request_reset(
        self,
        db: AsyncSession,
        *,
        email: str,
        source: PasswordResetSource = PasswordResetSource.sign_in_self_service,
        request_context: str | None = None,
        source_key: str | None = None,
        actor_ip: str | None = None,
    ) -> ResetRequestOutcome:
        """Issue a reset request for a resolved account.

        ``source_key`` (the caller's IP from the route) enables the in-process
        per-source window; the route should also apply its slowapi limit.
        """
        normalized = normalize_email(email)
        if not is_valid_email(normalized):
            return ResetRequestOutcome(status=ResetRequestStatus.invalid_email)

        if request_context is not None:
            request_context = request_context.strip()[:255] or None

        # Per-source layer first: independent of account existence.
        if source_key:
            retry_after = reset_request_throttle_check(source_key)
            if retry_after is not None:
                await self._record_failed(
                    db,
                    reason="source_throttled",
                    account_id=None,
                    request=None,
                    actor_ip=actor_ip,
                )
                return ResetRequestOutcome(
                    status=ResetRequestStatus.source_throttled,
                    retry_after_seconds=retry_after,
                )

        account = (
            await db.execute(
                select(PlatformUser).where(PlatformUser.email == normalized)
            )
        ).scalar_one_or_none()

        # Non-enumerable: no account -> neutral, no row, no mail.
        if account is None:
            return ResetRequestOutcome(status=ResetRequestStatus.no_account)

        # Federated-only account: documented deliberate exception, no row.
        if not account.password_credential:
            await self._record_failed(
                db,
                reason="federated_account",
                account_id=account.id,
                request=None,
                actor_ip=actor_ip,
            )
            return ResetRequestOutcome(
                status=ResetRequestStatus.federated,
                account_id=account.id,
            )

        # Per-account silent layer (derived from request history).
        account_retry = await self._account_throttle_retry_after(db, account.id)
        if account_retry is not None:
            await self._record_failed(
                db,
                reason="account_throttled",
                account_id=account.id,
                request=None,
                actor_ip=actor_ip,
            )
            return ResetRequestOutcome(
                status=ResetRequestStatus.throttled,
                retry_after_seconds=account_retry,
                account_id=account.id,
            )

        now = _utcnow()

        # Supersede every prior pending request for this account.
        await db.execute(
            update(PasswordResetRequest)
            .where(
                PasswordResetRequest.platform_user_id == account.id,
                PasswordResetRequest.status == PasswordResetStatus.pending,
            )
            .values(
                status=PasswordResetStatus.revoked,
                is_superseded=True,
                revoked_at=now,
            )
            .execution_options(synchronize_session=False)
        )

        raw_token = generate_reset_token()
        request = PasswordResetRequest(
            platform_user_id=account.id,
            token_reference=hash_reset_token(raw_token),
            status=PasswordResetStatus.pending,
            request_source=source,
            request_context=request_context,
            is_superseded=False,
            expires_at=now + timedelta(seconds=RESET_TOKEN_TTL_SECONDS),
        )
        db.add(request)
        await db.flush()

        await self._audit.record(
            db,
            TenantAuditEventType.password_reset_requested,
            tenant_id=await get_root_tenant_id(db),
            actor_type=TenantAuditActorType.tenant_user,
            actor_id=account.id,
            actor_ip=actor_ip,
            target_resource=f"platform_user:{account.id}",
            detail={
                "source": source.value,
                "request_id": str(request.id),
                "request_context": request_context,
            },
            is_security_relevant=True,
        )

        mail = await self._mail.send_reset_link(
            db,
            account=account,
            raw_token=raw_token,
            ttl_minutes=RESET_TOKEN_TTL_MINUTES,
            request_id=request.id,
        )
        return ResetRequestOutcome(
            status=ResetRequestStatus.completed,
            request=request,
            mail=mail,
            account_id=account.id,
        )

    async def _account_throttle_retry_after(
        self, db: AsyncSession, account_id: uuid.UUID
    ) -> int | None:
        """Derived per-account throttle; ``None`` when the request is allowed."""
        now = _utcnow()
        window_start = now - timedelta(seconds=ACCOUNT_THROTTLE_WINDOW_SECONDS)
        created = list(
            (
                await db.execute(
                    select(PasswordResetRequest.created_at)
                    .where(
                        PasswordResetRequest.platform_user_id == account_id,
                        PasswordResetRequest.created_at >= window_start,
                    )
                    .order_by(PasswordResetRequest.created_at.asc())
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
        if age < ACCOUNT_THROTTLE_MIN_INTERVAL_SECONDS:
            retry_after = max(
                1, math.ceil(ACCOUNT_THROTTLE_MIN_INTERVAL_SECONDS - age)
            )

        if len(timestamps) >= ACCOUNT_THROTTLE_WINDOW_MAX:
            oldest_age = (now - min(timestamps)).total_seconds()
            window_retry = max(
                1, math.ceil(ACCOUNT_THROTTLE_WINDOW_SECONDS - oldest_age)
            )
            retry_after = (
                window_retry
                if retry_after is None
                else max(retry_after, window_retry)
            )

        return retry_after

    # ── Resolve (2.2) ───────────────────────────────────────────────────────

    async def resolve_reset_token(
        self, db: AsyncSession, raw_token: str
    ) -> ResolvedResetToken:
        """Resolve a presented token to its request and account.

        Never logs or returns the token/digest beyond the lookup.
        """
        if not raw_token:
            return ResolvedResetToken(state=ResetTokenState.unknown)

        # ``populate_existing`` bypasses a stale identity-map instance, so a
        # repeat redemption in the same session observes the committed
        # terminal status rather than the pre-transition snapshot.
        request = (
            await db.execute(
                select(PasswordResetRequest)
                .where(
                    PasswordResetRequest.token_reference
                    == hash_reset_token(raw_token)
                )
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if request is None:
            return ResolvedResetToken(state=ResetTokenState.unknown)

        account = (
            await db.execute(
                select(PlatformUser)
                .where(PlatformUser.id == request.platform_user_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

        return ResolvedResetToken(
            state=self._classify(request), request=request, account=account
        )

    @staticmethod
    def _classify(request: PasswordResetRequest) -> ResetTokenState:
        """Classify a request by recorded status first, then expiry by fact."""
        if request.status == PasswordResetStatus.consumed:
            return ResetTokenState.consumed
        if request.status == PasswordResetStatus.revoked:
            if request.is_superseded:
                return ResetTokenState.superseded
            return ResetTokenState.revoked
        if request.status == PasswordResetStatus.expired:
            return ResetTokenState.expired
        if _as_aware(request.expires_at) <= _utcnow():
            return ResetTokenState.expired
        if request.status != PasswordResetStatus.pending:
            return ResetTokenState.unknown
        return ResetTokenState.valid

    # ── Redeem (2.2 / 2.3) ──────────────────────────────────────────────────

    async def redeem_reset(
        self,
        db: AsyncSession,
        *,
        raw_token: str,
        new_password: str,
        actor_ip: str | None = None,
    ) -> ResetRedemptionOutcome:
        """Validate the candidate, consume the token and replace the credential.

        The candidate is validated **before** consumption, so a rejected
        password leaves the token usable.  Consumption is a conditional
        ``pending -> consumed`` update; a concurrent second attempt matches
        zero rows and is refused.
        """
        resolved = await self.resolve_reset_token(db, raw_token)
        if resolved.state is not ResetTokenState.valid or resolved.request is None:
            await self._record_failed(
                db,
                reason=resolved.state.value,
                account_id=(
                    resolved.account.id if resolved.account is not None else None
                ),
                request=resolved.request,
                actor_ip=actor_ip,
            )
            return ResetRedemptionOutcome(
                status=self._state_to_redemption(resolved.state),
                request_id=resolved.request.id if resolved.request else None,
                account_id=(
                    resolved.account.id if resolved.account is not None else None
                ),
            )

        request = resolved.request
        account = resolved.account
        if account is None:
            await self._record_failed(
                db,
                reason="unknown_account",
                account_id=None,
                request=request,
                actor_ip=actor_ip,
            )
            return ResetRedemptionOutcome(
                status=ResetRedemptionStatus.unknown,
                request_id=request.id,
            )

        if not account.password_credential:
            await self._record_failed(
                db,
                reason="federated_account",
                account_id=account.id,
                request=request,
                actor_ip=actor_ip,
            )
            return ResetRedemptionOutcome(
                status=ResetRedemptionStatus.federated_account,
                request_id=request.id,
                account_id=account.id,
            )

        # Rules BEFORE consumption: a weak candidate leaves the token usable.
        password_problem = validate_password_rules(new_password)
        if password_problem:
            await self._record_failed(
                db,
                reason="weak_password",
                account_id=account.id,
                request=request,
                actor_ip=actor_ip,
            )
            return ResetRedemptionOutcome(
                status=ResetRedemptionStatus.weak_password,
                reason=password_problem,
                request_id=request.id,
                account_id=account.id,
            )

        now = _utcnow()
        consumed_id = (
            await db.execute(
                update(PasswordResetRequest)
                .where(
                    PasswordResetRequest.id == request.id,
                    PasswordResetRequest.status == PasswordResetStatus.pending,
                )
                .values(
                    status=PasswordResetStatus.consumed,
                    consumed_at=now,
                )
                .returning(PasswordResetRequest.id)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one_or_none()

        if consumed_id is None:
            # A concurrent redemption won the transition (or the row became
            # terminal).  Re-resolve so the caller gets the honest reason.
            refreshed = await self.resolve_reset_token(db, raw_token)
            await self._record_failed(
                db,
                reason=refreshed.state.value,
                account_id=account.id,
                request=refreshed.request or request,
                actor_ip=actor_ip,
            )
            return ResetRedemptionOutcome(
                status=self._state_to_redemption(refreshed.state),
                request_id=request.id,
                account_id=account.id,
            )

        # Credential replacement + generation bump join the same transaction as
        # the consumption.  email_status / email_verified_at are NOT touched.
        new_version = await self._apply_new_password(
            db, account=account, new_password=new_password, now=now
        )

        await self._audit.record(
            db,
            TenantAuditEventType.password_reset_completed,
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

        mail = await self._mail.send_change_notice(db, account=account)
        return ResetRedemptionOutcome(
            status=ResetRedemptionStatus.completed,
            request_id=request.id,
            account_id=account.id,
            credential_version=new_version,
            mail=mail,
            email_status=account.email_status,
        )

    @staticmethod
    def _state_to_redemption(state: ResetTokenState) -> ResetRedemptionStatus:
        mapping = {
            ResetTokenState.expired: ResetRedemptionStatus.expired,
            ResetTokenState.consumed: ResetRedemptionStatus.consumed,
            ResetTokenState.superseded: ResetRedemptionStatus.superseded,
            ResetTokenState.revoked: ResetRedemptionStatus.revoked,
            ResetTokenState.already_verified: ResetRedemptionStatus.already_verified,
        }
        return mapping.get(state, ResetRedemptionStatus.unknown)

    # ── Change (2.3, exposed for the later route batch) ─────────────────────

    async def change_password(
        self,
        db: AsyncSession,
        *,
        account: PlatformUser,
        current_password: str,
        new_password: str,
        actor_ip: str | None = None,
    ) -> ChangePasswordOutcome:
        """Verify the current password and replace the credential.

        The caller (the change route) re-mints the acting session token at the
        returned generation; this method mints no token.
        """
        if not account.password_credential:
            return ChangePasswordOutcome(status=ChangePasswordStatus.federated)

        if not verify_password(current_password, account.password_credential):
            return ChangePasswordOutcome(
                status=ChangePasswordStatus.invalid_current_password
            )

        password_problem = validate_password_rules(new_password)
        if password_problem:
            return ChangePasswordOutcome(
                status=ChangePasswordStatus.weak_password,
                reason=password_problem,
            )

        now = _utcnow()
        new_version = await self._apply_new_password(
            db, account=account, new_password=new_password, now=now
        )

        await self._audit.record(
            db,
            TenantAuditEventType.password_changed,
            tenant_id=await get_root_tenant_id(db),
            actor_type=TenantAuditActorType.tenant_user,
            actor_id=account.id,
            actor_ip=actor_ip,
            target_resource=f"platform_user:{account.id}",
            detail={"method": "change", "credential_version": new_version},
            is_security_relevant=True,
        )

        mail = await self._mail.send_change_notice(db, account=account)
        return ChangePasswordOutcome(
            status=ChangePasswordStatus.changed,
            credential_version=new_version,
            mail=mail,
            email_status=account.email_status,
        )

    # ── Shared credential replacement ───────────────────────────────────────

    @staticmethod
    async def _apply_new_password(
        db: AsyncSession,
        *,
        account: PlatformUser,
        new_password: str,
        now: datetime,
    ) -> int:
        """Replace the credential and advance the generation atomically.

        A SQL ``credential_version + 1`` avoids a lost update if two writers
        race.  Returns the new generation.
        """
        new_version = (
            await db.execute(
                update(PlatformUser)
                .where(PlatformUser.id == account.id)
                .values(
                    password_credential=hash_password(new_password),
                    credential_version=PlatformUser.credential_version + 1,
                    password_changed_at=now,
                    credential_invalidated_at=now,
                )
                .returning(PlatformUser.credential_version)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one()
        # Keep the in-memory object coherent for the caller's response building.
        account.credential_version = new_version
        account.password_changed_at = now
        account.credential_invalidated_at = now
        return new_version

    # ── Audit helper ────────────────────────────────────────────────────────

    async def _record_failed(
        self,
        db: AsyncSession,
        *,
        reason: str,
        account_id: uuid.UUID | None,
        request: PasswordResetRequest | None,
        actor_ip: str | None,
    ) -> None:
        """Record a failed/throttled reset attempt (no token material)."""
        detail: dict[str, object] = {"reason": reason}
        if request is not None:
            detail["request_id"] = str(request.id)
            detail["source"] = request.request_source.value
        await self._audit.record_safe(
            db,
            TenantAuditEventType.password_reset_failed,
            tenant_id=await get_root_tenant_id(db),
            actor_type=(
                TenantAuditActorType.tenant_user
                if account_id is not None
                else TenantAuditActorType.system
            ),
            actor_id=account_id,
            actor_ip=actor_ip,
            target_resource=(
                f"platform_user:{account_id}" if account_id is not None else None
            ),
            detail=detail,
            is_security_relevant=True,
        )
