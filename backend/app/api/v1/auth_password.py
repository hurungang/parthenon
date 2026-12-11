"""Password recovery (public) and signed-in password change routes.

Four account-scoped surfaces, all under the existing ``/auth`` prefix:

- ``GET  /auth/password-reset/capability`` — PUBLIC, account-free: whether
  account-lifecycle email is currently available plus the reset-link lifetime.
  Carries no per-address behaviour, so it cannot enumerate accounts.
- ``POST /auth/password-reset/request`` — PUBLIC, per-IP limited,
  **non-enumerable**: an unknown address, an existing account and a silently
  account-throttled request all return the *same* neutral acknowledgement.  The
  one deliberate exception is a federated-only account (an account with no
  password credential), which returns the documented
  ``use_identity_provider`` status and creates no reset request row.
- ``POST /auth/password-reset/redeem`` — PUBLIC: single-use token redemption.
  Success mints **no session** — the credential-generation bump signs the
  account out everywhere, including the browser that performed the reset — and
  returns the new generation plus the account's ``email_status`` so the UI can
  state that an unverified account remains blocked.
- ``POST /auth/password/change`` — AUTHENTICATED platform-issued session:
  verifies the current password, replaces the credential and re-mints **this**
  session at the new generation (every other device's token stops validating).

Conventions:
- These routes are pre-auth and account-scoped: they never resolve or require a
  tenant header.  The account is resolved unscoped (identity plane).
- Audit events are written by
  :class:`~app.services.tenancy.platform_password_lifecycle_service.PlatformPasswordLifecycleService`
  (reset requested / completed / failed, password changed) and each route
  commits before leaving, so a rejection-path audit survives the HTTP error
  rollback.
- No route logs a token, a reset link, a password or a digest.  Client IPs are
  passed to the service for coarse audit context only.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import select

from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant, TenantStatus
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.db.session import DbSession
from app.services.tenancy.platform_account_auth_service import (
    create_platform_account_token,
)
from app.services.tenancy.platform_account_mail_service import PasswordMailResult
from app.services.tenancy.platform_password_lifecycle_service import (
    ChangePasswordStatus,
    PlatformPasswordLifecycleService,
    ResetRedemptionStatus,
    ResetRequestStatus,
)

logger = logging.getLogger(__name__)

AuthPasswordRouter = APIRouter(prefix="/auth", tags=["Auth: Password"])

#: Per-IP limiter for the public/authenticated password surfaces.  The
#: app-level handler turns ``RateLimitExceeded`` into a 429.  The lifecycle
#: service keeps its own per-source window (5/hour) which trips first on the
#: request path and yields the structured ``source_throttled`` body with a
#: retry hint; this limiter is the coarse outer guard.
_limiter = Limiter(key_func=get_remote_address)


# ── Copy (deployment-level, never per-address) ───────────────────────────────

#: Neutral acknowledgement — identical for a known account, an unknown address
#: and a silently account-throttled request.  It deliberately makes no
#: per-address delivery claim ("if an account exists"), and the paired
#: ``email_available`` flag lets the UI render the honest unavailable state.
NEUTRAL_ACK_MESSAGE = (
    "If an account exists for this address, a password reset link will be sent. "
    "Check your inbox and spam folder."
)
NEUTRAL_ACK_NEXT_STEP: Literal["check_inbox"] = "check_inbox"

#: Deployment-level guidance when account-lifecycle email is unavailable.
RESET_EMAIL_UNAVAILABLE_MESSAGE = (
    "Password reset email is not available in this deployment. "
    "Contact your administrator to have your password reset."
)

#: The one documented disclosure: the address belongs to a provider-owned
#: (federated-only) account, so no reset link can be issued.
FEDERATED_IDENTITY_PROVIDER_MESSAGE = (
    "This account is managed by an identity provider. "
    "Continue with your identity provider to reset your password."
)

REDEEM_SUCCESS_MESSAGE = (
    "Your password has been reset. Every session was signed out, including this "
    "one — sign in again with your new password."
)
REDEEM_UNVERIFIED_NEXT_STEP_MESSAGE = (
    "Your email address is not verified yet, so sign-in remains blocked until "
    "you complete email verification."
)

CHANGE_SUCCESS_NOTE = (
    "This change applies to your account everywhere. Other sessions were signed "
    "out; this device stays signed in with a new session token."
)


# ── Schemas ──────────────────────────────────────────────────────────────────


class PasswordResetCapabilityResponse(BaseModel):
    """Account-free availability probe for the forgot-password surface."""

    email_available: bool
    email_status: str
    reset_link_ttl_minutes: int
    unavailable_message: str | None = None


class PasswordResetRequestInput(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)


class PasswordResetRequestResponse(BaseModel):
    """Acknowledgement / documented federated disclosure.

    ``acknowledged`` is byte-identical for a completed request, an unknown
    address and a silently throttled account: no per-account mail outcome is
    exposed.  ``use_identity_provider`` is the single deliberate disclosure
    (federated-only address, no reset row created).
    """

    status: Literal["acknowledged", "use_identity_provider"]
    message: str
    next_step: Literal["check_inbox", "use_identity_provider"]
    email_available: bool
    unavailable_message: str | None = None
    reset_link_ttl_minutes: int


class PasswordDeliveryOutcome(BaseModel):
    """True delivery outcome of the lifecycle mail (never assumed success)."""

    outcome: Literal["sent", "unconfirmed", "unavailable", "failed", "not_attempted"]
    detail: str | None = None
    delivery_id: str | None = None


class PasswordResetRedeemInput(BaseModel):
    token: str = Field(..., min_length=1, max_length=512)
    new_password: str = Field(..., min_length=1, max_length=128)


class PasswordResetRedeemResponse(BaseModel):
    """Redemption success — deliberately carries NO session and NO token."""

    status: Literal["completed"] = "completed"
    credential_version: int
    email_status: EmailStatus
    email_verification_required: bool
    next_step: Literal["sign_in", "verify_email"]
    message: str
    delivery: PasswordDeliveryOutcome | None = None


class ChangePasswordInput(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordResponse(BaseModel):
    """Change success — the acting session is re-minted at the new generation."""

    status: Literal["changed"] = "changed"
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    credential_version: int
    account_wide: bool = True
    note: str
    delivery: PasswordDeliveryOutcome | None = None
    email_status: EmailStatus
    email_verification_required: bool


# ── Helpers ──────────────────────────────────────────────────────────────────


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _delivery_payload(result: PasswordMailResult | None) -> PasswordDeliveryOutcome | None:
    if result is None:
        return None
    return PasswordDeliveryOutcome(
        outcome=result.outcome.value,
        detail=result.detail,
        delivery_id=str(result.delivery_id) if result.delivery_id else None,
    )


def _error_detail(code: str, message: str) -> dict[str, Any]:
    """Structured error body used for every lifecycle refusal."""
    return {"code": code, "message": message}


def _reset_request_error(
    *,
    status: ResetRequestStatus,
    retry_after_seconds: int | None,
) -> HTTPException:
    if status is ResetRequestStatus.invalid_email:
        return HTTPException(
            status_code=422,
            detail=_error_detail(
                "invalid_email", "Enter a valid email address."
            ),
        )
    # ResetRequestStatus.source_throttled — visible, account-independent.
    retry = retry_after_seconds or 60
    return HTTPException(
        status_code=429,
        detail={
            "code": "source_throttled",
            "retry_after_seconds": retry,
            "message": (
                "Too many password reset requests from this location. "
                "Please try again later."
            ),
        },
        headers={"Retry-After": str(retry)},
    )


#: Redemption failure → (HTTP status, stable machine code, human message).
_REDEEM_FAILURES: dict[
    ResetRedemptionStatus, tuple[int, str, str]
] = {
    ResetRedemptionStatus.expired: (
        410,
        "reset_link_expired",
        "This password reset link has expired. Request a new one.",
    ),
    ResetRedemptionStatus.consumed: (
        410,
        "reset_link_used",
        "This password reset link has already been used. Request a new one.",
    ),
    ResetRedemptionStatus.superseded: (
        410,
        "reset_link_superseded",
        "A newer password reset link was issued. Request a new one.",
    ),
    ResetRedemptionStatus.revoked: (
        410,
        "reset_link_revoked",
        "This password reset link is no longer valid. Request a new one.",
    ),
    ResetRedemptionStatus.unknown: (
        400,
        "reset_link_invalid",
        "This password reset link is not valid. Request a new one.",
    ),
    ResetRedemptionStatus.weak_password: (
        422,
        "weak_password",
        "Choose a stronger password.",
    ),
    ResetRedemptionStatus.federated_account: (
        409,
        "federated_account",
        FEDERATED_IDENTITY_PROVIDER_MESSAGE,
    ),
}


def _redeem_error(
    status: ResetRedemptionStatus, reason: str | None
) -> HTTPException:
    status_code, code, message = _REDEEM_FAILURES.get(
        status, _REDEEM_FAILURES[ResetRedemptionStatus.unknown]
    )
    detail: dict[str, Any] = _error_detail(code, message)
    if status is ResetRedemptionStatus.weak_password and reason:
        # Field-level rejection echoed verbatim so the form can annotate it.
        detail["reason"] = reason
    return HTTPException(status_code=status_code, detail=detail)


async def _resolve_account_by_sub(db, sub: str) -> PlatformUser | None:
    """Identity-plane account lookup (unscoped — membership is irrelevant)."""
    from app.db.tenant_scoping import execute_unscoped

    return (
        await execute_unscoped(
            db, select(PlatformUser).where(PlatformUser.sub == str(sub))
        )
    ).scalar_one_or_none()


async def _resolve_session_tenant(db, claims: dict[str, Any]) -> Tenant | None:
    """The tenant the acting platform session is bound to.

    Re-minting preserves the session's workspace binding: resolve the claimed
    ``tenant_id`` (then the ``tenant`` slug), falling back to the account's
    active ROOT membership — the tenant sign-in mints tokens for.
    """
    tenant_id = claims.get("tenant_id")
    if tenant_id:
        try:
            target = uuid.UUID(str(tenant_id))
        except (TypeError, ValueError):
            target = None
        if target is not None:
            tenant = (
                await db.execute(select(Tenant).where(Tenant.id == target))
            ).scalar_one_or_none()
            if tenant is not None:
                return tenant

    tenant_slug = claims.get("tenant")
    if tenant_slug:
        tenant = (
            await db.execute(select(Tenant).where(Tenant.slug == str(tenant_slug)))
        ).scalar_one_or_none()
        if tenant is not None:
            return tenant

    sub = claims.get("sub")
    if not sub:
        return None
    account = await _resolve_account_by_sub(db, str(sub))
    if account is None:
        return None
    return (
        await db.execute(
            select(Tenant)
            .join(
                TenantUserMembership,
                TenantUserMembership.tenant_id == Tenant.id,
            )
            .where(
                TenantUserMembership.user_id == account.id,
                TenantUserMembership.is_root.is_(True),
                TenantUserMembership.status == TenantUserMembershipStatus.active,
                Tenant.status == TenantStatus.active,
            )
        )
    ).scalar_one_or_none()


# ── Public: capability / request / redeem ────────────────────────────────────


@AuthPasswordRouter.get(
    "/password-reset/capability",
    response_model=PasswordResetCapabilityResponse,
)
@_limiter.limit("60/minute")
async def password_reset_capability(
    request: Request,
    db: DbSession,
) -> PasswordResetCapabilityResponse:
    """PUBLIC, account-free reset-mail availability probe.

    Reflects the platform email integration's derived availability and the
    reset-link lifetime; carries no account-derived data, so it is not an
    enumeration vector.  The forgot-password page uses it to render the honest
    unavailable state before submission.
    """
    capability = await PlatformPasswordLifecycleService.describe_capability(db)
    return PasswordResetCapabilityResponse(
        email_available=capability.email_available,
        email_status=capability.email_status.value,
        reset_link_ttl_minutes=capability.reset_link_ttl_minutes,
        unavailable_message=(
            None if capability.email_available else RESET_EMAIL_UNAVAILABLE_MESSAGE
        ),
    )


@AuthPasswordRouter.post(
    "/password-reset/request",
    response_model=PasswordResetRequestResponse,
)
@_limiter.limit("10/hour")
async def request_password_reset(
    body: PasswordResetRequestInput,
    request: Request,
    db: DbSession,
) -> PasswordResetRequestResponse:
    """PUBLIC, non-enumerable reset request.

    Completed, unknown-address and silently account-throttled requests all
    return the same neutral acknowledgement (no per-account mail outcome).
    A federated-only address returns the documented identity-provider code and
    creates no request row.  Per-source bursts are a visible 429 with a retry
    hint; a syntactically invalid address is a 422.
    """
    client_ip = _client_ip(request)
    capability = await PlatformPasswordLifecycleService.describe_capability(db)
    service = PlatformPasswordLifecycleService()
    outcome = await service.request_reset(
        db,
        email=body.email,
        source_key=client_ip,
        actor_ip=client_ip,
    )

    if not outcome.is_neutral:
        if outcome.status is ResetRequestStatus.invalid_email:
            raise _reset_request_error(
                status=outcome.status, retry_after_seconds=None
            )
        # Persist the rejection audit written by the service BEFORE raising:
        # the request session rolls back on the HTTP error.
        await db.commit()
        if outcome.status is ResetRequestStatus.source_throttled:
            raise _reset_request_error(
                status=outcome.status,
                retry_after_seconds=outcome.retry_after_seconds,
            )
        # The one documented disclosure.
        return PasswordResetRequestResponse(
            status="use_identity_provider",
            message=FEDERATED_IDENTITY_PROVIDER_MESSAGE,
            next_step="use_identity_provider",
            email_available=capability.email_available,
            unavailable_message=(
                None
                if capability.email_available
                else RESET_EMAIL_UNAVAILABLE_MESSAGE
            ),
            reset_link_ttl_minutes=capability.reset_link_ttl_minutes,
        )

    # completed / no_account / account-throttled → one identical body.
    await db.commit()
    return PasswordResetRequestResponse(
        status="acknowledged",
        message=NEUTRAL_ACK_MESSAGE,
        next_step=NEUTRAL_ACK_NEXT_STEP,
        email_available=capability.email_available,
        unavailable_message=(
            None if capability.email_available else RESET_EMAIL_UNAVAILABLE_MESSAGE
        ),
        reset_link_ttl_minutes=capability.reset_link_ttl_minutes,
    )


@AuthPasswordRouter.post(
    "/password-reset/redeem",
    response_model=PasswordResetRedeemResponse,
)
@_limiter.limit("10/minute")
async def redeem_password_reset(
    body: PasswordResetRedeemInput,
    request: Request,
    db: DbSession,
) -> PasswordResetRedeemResponse:
    """PUBLIC single-use reset-token redemption.

    A weak password is rejected **before** consumption, so the token stays
    usable.  On success no session and no token are returned: the generation
    bump signs the account out everywhere (including the requester), so the
    caller must sign in again.  ``email_status`` states whether the account is
    still blocked pending verification.
    """
    service = PlatformPasswordLifecycleService()
    outcome = await service.redeem_reset(
        db,
        raw_token=body.token,
        new_password=body.new_password,
        actor_ip=_client_ip(request),
    )

    if not outcome.is_completed:
        # Persist the failed-attempt audit before the error rollback.
        await db.commit()
        raise _redeem_error(outcome.status, outcome.reason)

    await db.commit()
    email_status = EmailStatus(outcome.email_status or EmailStatus.verified)
    unverified = email_status is EmailStatus.unverified
    return PasswordResetRedeemResponse(
        credential_version=outcome.credential_version or 0,
        email_status=email_status,
        email_verification_required=unverified,
        next_step="verify_email" if unverified else "sign_in",
        message=(
            f"{REDEEM_SUCCESS_MESSAGE} {REDEEM_UNVERIFIED_NEXT_STEP_MESSAGE}"
            if unverified
            else REDEEM_SUCCESS_MESSAGE
        ),
        delivery=_delivery_payload(outcome.mail),
    )


# ── Authenticated: change ────────────────────────────────────────────────────


@AuthPasswordRouter.post("/password/change", response_model=ChangePasswordResponse)
@_limiter.limit("10/minute")
async def change_platform_password(
    body: ChangePasswordInput,
    request: Request,
    db: DbSession,
) -> ChangePasswordResponse:
    """AUTHENTICATED change for a platform-issued session.

    Wrong current password is a **400** (never 401 — the shared frontend
    interceptor treats 401 as session expiry and would sign the user out).  A
    federated account is refused with a dedicated "managed by your identity
    provider" code.  Only a genuinely invalid session (no identity or an
    unresolvable account/tenant) is a 401.

    On success the acting session is re-minted at the new generation and stays
    signed in; every other device's older-generation token stops validating.
    No other session is explicitly cleared here — the generation bump is the
    whole invalidation mechanism.
    """
    claims: dict[str, Any] = getattr(request.state, "identity", {}) or {}
    sub = claims.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Authentication required")

    account = await _resolve_account_by_sub(db, str(sub))
    if account is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    service = PlatformPasswordLifecycleService()
    outcome = await service.change_password(
        db,
        account=account,
        current_password=body.current_password,
        new_password=body.new_password,
        actor_ip=_client_ip(request),
    )

    if outcome.status is ChangePasswordStatus.invalid_current_password:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_current_password",
                "message": "Your current password is incorrect.",
            },
        )
    if outcome.status is ChangePasswordStatus.federated:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "federated_account",
                "message": (
                    "Your password is managed by your identity provider. "
                    "Change it there."
                ),
            },
        )
    if outcome.status is ChangePasswordStatus.weak_password:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "weak_password",
                "message": "Choose a stronger password.",
                "reason": outcome.reason,
            },
        )

    # Success: commit the credential replacement, the audit event and the
    # delivery record in one transaction.
    await db.commit()

    # Re-mint THIS session at the new generation (account.credential_version
    # was advanced in memory by the lifecycle service).
    tenant = await _resolve_session_tenant(db, claims)
    if tenant is None:
        # The session's workspace binding no longer exists — the credential
        # changed, but the token cannot be meaningfully re-minted.
        raise HTTPException(status_code=401, detail="Authentication required")
    token = create_platform_account_token(
        user=account,
        tenant=tenant,
        tenant_role=str(claims.get("platform_role") or "tenant_admin"),
    )

    email_status = EmailStatus(outcome.email_status or EmailStatus.verified)
    unverified = email_status is EmailStatus.unverified
    logger.info(
        "Password changed for platform account %s (generation %s)",
        account.id,
        outcome.credential_version,
    )
    return ChangePasswordResponse(
        access_token=token,
        credential_version=outcome.credential_version or 0,
        note=CHANGE_SUCCESS_NOTE,
        delivery=_delivery_payload(outcome.mail),
        email_status=email_status,
        email_verification_required=unverified,
    )
