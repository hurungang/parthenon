"""Email-verification routes — status (authenticated), resend + confirm (public).

Three account-scoped surfaces under the existing ``/auth`` prefix:

- ``GET  /auth/verification/status`` — AUTHENTICATED platform account: the
  account's email status, verified time, whether a live pending request exists
  and the resend retry hint.  Federated accounts report provider-owned.  It
  reveals no request history beyond the live-request flag.
- ``POST /auth/verification/resend`` — **PUBLIC**, throttled.  An unverified
  user has no session, so resend takes the caller's own address.  It answers
  neutrally and identically whether or not an account or live request exists,
  never creates a second account/workspace, and never issues a session.
- ``POST /auth/verification/confirm`` — **PUBLIC**, issues **no session**.
  Takes only the presented token, redeems it once and, in one transaction,
  marks the account verified.  Expired / used / superseded / revoked / unknown
  tokens are refused with distinct reasons; an already-verified account reports
  "already verified" with no further write.

Resend and confirm are in the JWT public-path allowlist and the tenant-
resolution bypass set: a visitor may open the link or request a new one without
a session or an ``X-Tenant`` header.  Status keeps the normal authenticated
pipeline (and its tenant context).

No route logs or returns a raw token, a digest, a link or a password.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import select

from app.db.models.platform_user import EmailStatus
from app.db.session import DbSession
from app.db.tenant_scoping import execute_unscoped
from app.services.tenancy.email_verification_service import (
    EmailVerificationService,
    VerificationResendStatus,
    VerificationTokenState,
)

logger = logging.getLogger(__name__)

AuthVerificationRouter = APIRouter(
    prefix="/auth/verification", tags=["Auth: Verification"]
)

#: Coarse per-IP guard for the public surfaces (the service keeps its own
#: derived per-account resend throttle).
_limiter = Limiter(key_func=get_remote_address)


# ── Copy (deployment-level, never per-address) ───────────────────────────────

RESEND_NEUTRAL_MESSAGE = (
    "If an account exists for this address and still needs verification, a new "
    "verification email has been requested. Check your inbox and spam folder."
)
RESEND_THROTTLED_MESSAGE = (
    "You've asked for this recently. No new message was sent — please try again "
    "later."
)

_CONFIRM_RESULTS: dict[
    VerificationTokenState, tuple[str, Literal["sign_in", "request_new_link"]]
] = {
    VerificationTokenState.verified: (
        "Your email address is verified. You can now sign in.",
        "sign_in",
    ),
    VerificationTokenState.already_verified: (
        "This email address is already verified. You can sign in.",
        "sign_in",
    ),
    VerificationTokenState.expired: (
        "This verification link has expired. Request a new verification email "
        "and open the newest link.",
        "request_new_link",
    ),
    VerificationTokenState.consumed: (
        "This verification link has already been used. Request a new "
        "verification email if you still need to verify.",
        "request_new_link",
    ),
    VerificationTokenState.superseded: (
        "A newer verification email was issued. Open the newest link to verify.",
        "request_new_link",
    ),
    VerificationTokenState.revoked: (
        "This verification link is no longer valid. Request a new one.",
        "request_new_link",
    ),
    VerificationTokenState.unknown: (
        "This verification link is not valid. Request a new one.",
        "request_new_link",
    ),
}


# ── Schemas ──────────────────────────────────────────────────────────────────


class VerificationStatusResponse(BaseModel):
    """Authenticated account verification status (live facts only)."""

    provider_owned: bool
    email: str | None = None
    email_status: Literal["unverified", "verified", "provider_owned"]
    email_verified_at: datetime | None = None
    verification_required: bool = False
    has_pending_request: bool = False
    resend_available: bool = False
    retry_after_seconds: int | None = None


class VerificationResendRequest(BaseModel):
    """The caller's own address (an unverified user has no session)."""

    email: str = Field(..., min_length=3, max_length=320)
    #: Optional workspace address (slug) the resent link should target.  When
    #: absent the account's default-first active workspace is used; an address
    #: the account does not belong to falls back silently (never an error — the
    #: public acknowledgement must not disclose membership).
    workspace: str | None = Field(default=None, max_length=200)


class VerificationResendResponse(BaseModel):
    """Neutral public-resend outcome and retry hint.

    ``outcome`` is deliberately deployment-level (``unconfirmed`` /
    ``unavailable``) — identical for every visitor, so it can never disclose
    whether an account exists.  The true per-attempt result is recorded in the
    platform delivery record.
    """

    status: Literal["acknowledged", "throttled"]
    message: str
    email_available: bool
    email_status: str
    outcome: Literal["unconfirmed", "unavailable"]
    retry_after_seconds: int | None = None
    next_step: Literal["check_inbox"] = "check_inbox"


class VerificationConfirmRequest(BaseModel):
    """The presented verification token (the only input)."""

    token: str = Field(..., min_length=1, max_length=512)


class VerificationConfirmResponse(BaseModel):
    """Verification result — deliberately carries **no session** or token."""

    status: Literal[
        "verified",
        "already_verified",
        "expired",
        "consumed",
        "superseded",
        "revoked",
        "unknown",
    ]
    message: str
    email_status: EmailStatus | None = None
    email_verification_required: bool
    next_step: Literal["sign_in", "request_new_link"]
    #: Workspace context for the landing page (stored on the request, or
    #: derived from the account's active membership).  ``None`` when unknown —
    #: older token-only links still confirm and simply carry no workspace.
    workspace_slug: str | None = None
    workspace_name: str | None = None


# ── Helpers ──────────────────────────────────────────────────────────────────


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _resolve_account_by_sub(db, sub: str):
    """Identity-plane account lookup (unscoped — membership is irrelevant)."""
    from app.db.models.platform_user import PlatformUser

    return (
        await execute_unscoped(
            db, select(PlatformUser).where(PlatformUser.sub == str(sub))
        )
    ).scalar_one_or_none()


# ── Authenticated: status ────────────────────────────────────────────────────


@AuthVerificationRouter.get("/status", response_model=VerificationStatusResponse)
@_limiter.limit("60/minute")
async def verification_status(
    request: Request,
    db: DbSession,
) -> VerificationStatusResponse:
    """AUTHENTICATED account verification status (no request history)."""
    claims: dict[str, Any] = getattr(request.state, "identity", {}) or {}
    sub = claims.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail="Authentication required")

    account = await _resolve_account_by_sub(db, str(sub))
    if account is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    status = await EmailVerificationService().get_status(db, account=account)
    if status.provider_owned:
        return VerificationStatusResponse(
            provider_owned=True,
            email=status.email,
            email_status="provider_owned",
            email_verified_at=None,
            verification_required=False,
            has_pending_request=False,
            resend_available=False,
            retry_after_seconds=None,
        )

    verified = status.email_status is EmailStatus.verified
    return VerificationStatusResponse(
        provider_owned=False,
        email=status.email,
        email_status=(status.email_status or EmailStatus.unverified).value,
        email_verified_at=status.email_verified_at,
        verification_required=not verified,
        has_pending_request=status.has_live_request,
        resend_available=not verified,
        retry_after_seconds=status.retry_after_seconds,
    )


# ── Public: resend ──────────────────────────────────────────────────────────


@AuthVerificationRouter.post("/resend", response_model=VerificationResendResponse)
@_limiter.limit("10/hour")
async def resend_verification(
    body: VerificationResendRequest,
    request: Request,
    db: DbSession,
) -> VerificationResendResponse:
    """PUBLIC, throttled, neutral resend (no session, no tenant header)."""
    service = EmailVerificationService()
    outcome = await service.resend_verification(
        db,
        email=body.email,
        workspace=body.workspace,
        actor_ip=_client_ip(request),
    )

    if outcome.status is VerificationResendStatus.invalid_email:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_email",
                "message": "Enter a valid email address.",
            },
        )

    # The request/supersede/attempt rows join the caller's transaction.
    await db.commit()

    throttled = outcome.status is VerificationResendStatus.throttled
    outcome_label: Literal["unconfirmed", "unavailable"] = (
        "unavailable"
        if outcome.neutral_outcome == "unavailable"
        else "unconfirmed"
    )
    return VerificationResendResponse(
        status="throttled" if throttled else "acknowledged",
        message=RESEND_THROTTLED_MESSAGE if throttled else RESEND_NEUTRAL_MESSAGE,
        email_available=outcome.email_available,
        email_status=outcome.availability.value,
        outcome=outcome_label,
        retry_after_seconds=outcome.retry_after_seconds,
        next_step="check_inbox",
    )


# ── Public: confirm ─────────────────────────────────────────────────────────


@AuthVerificationRouter.post("/confirm", response_model=VerificationConfirmResponse)
@_limiter.limit("30/minute")
async def confirm_verification(
    body: VerificationConfirmRequest,
    request: Request,
    db: DbSession,
) -> VerificationConfirmResponse:
    """PUBLIC single-use redemption — issues no session and no token."""
    service = EmailVerificationService()
    outcome = await service.consume_verification(
        db,
        raw_token=body.token,
        actor_ip=_client_ip(request),
    )

    # Commit the consumption + verification (or the classification's silence).
    await db.commit()

    message, next_step = _CONFIRM_RESULTS[outcome.status]
    admitted = outcome.status in (
        VerificationTokenState.verified,
        VerificationTokenState.already_verified,
    )
    return VerificationConfirmResponse(
        status=outcome.status.value,
        message=message,
        email_status=outcome.email_status,
        email_verification_required=not admitted,
        next_step=next_step,
        workspace_slug=outcome.workspace_slug,
        workspace_name=outcome.workspace_name,
    )
