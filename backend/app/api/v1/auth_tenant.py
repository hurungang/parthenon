"""Tenant auth router — tenant discovery, memberships for sign-in,
self-serve registration and platform-password sign-in.

Authentication-adjacent endpoints for multi-tenant sign-in:

- ``GET  /auth/tenant`` — PUBLIC tenant discovery by host/query: minimal
  branding info (name, slug, status, sign-in readiness).  Never exposes
  business data.  Inert when the tenancy switch is off (the response
  carries the switch state with no tenant).
- ``GET  /auth/tenant-memberships`` — authenticated: the caller's active
  tenant memberships (id, slug, name, role, default flag) powering the
  sign-in organization picker.
- ``POST /auth/register`` — PUBLIC account-first self-serve registration
  (Phase 10): email + password + organization name/address; atomically
  creates the platform account, the tenant and the root membership and
  returns an authenticated session landing in guided onboarding.
  Switch-gated + throttled.  SUPERSEDES ``register-organization``.
- ``POST /auth/login-password`` — PUBLIC sign-in for platform-issued
  accounts: verifies the credential, then resolves ALL active workspace
  memberships.  One membership (or an explicit ``workspace``) issues the
  tenant-bound platform JWT; several issue a short-lived selection credential
  and the workspace list instead (no session).  Generic failures — no user
  enumeration.
- ``POST /auth/select-workspace`` — PUBLIC exchange of that selection
  credential plus a chosen workspace for the tenant-bound session, re-checking
  the membership, the workspace status and the credential's allowed set.

The discovery/registration/sign-in paths are bypassed by
TenantResolutionMiddleware and listed as public in the JWT middleware
allowlist.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import select

from app.db.models.platform_user import EmailStatus, PlatformUser
from app.services.email.platform_email_availability import (
    REGISTRATION_UNAVAILABLE_MESSAGE,
    RegistrationUnavailableError,
    is_registration_available,
    registration_unavailable_reason,
    resolve_platform_email_availability,
)
from app.db.models.tenant import Tenant, TenantStatus
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.db.session import DbSession
from app.services.tenancy.platform_settings_service import (
    get_platform_settings_service,
)
from app.services.tenancy.tenant_resolution_service import extract_slug_candidate

logger = logging.getLogger(__name__)

TenantAuthRouter = APIRouter(prefix="/auth", tags=["Auth: Tenant"])

#: Public-path limiter (per-IP).  The app-level handler turns
#: RateLimitExceeded into a 429 response.
_limiter = Limiter(key_func=get_remote_address)


# ── Schemas ──────────────────────────────────────────────────────────────────


class PublicTenantInfo(BaseModel):
    """Minimal public branding info for a resolved tenant.

    Deliberately tiny: identity at sign-in only — never business data.
    """

    slug: str
    name: str
    status: str
    sign_in_ready: bool


class TenantDiscoveryResponse(BaseModel):
    multi_tenancy_enabled: bool
    tenant: Optional[PublicTenantInfo] = None


class TenantMembershipRead(BaseModel):
    tenant_id: str
    tenant_slug: str
    tenant_name: str
    tenant_role: str
    is_default: bool


class TenantMembershipsResponse(BaseModel):
    multi_tenancy_enabled: bool
    items: list[TenantMembershipRead]


# ── Endpoints ────────────────────────────────────────────────────────────────


async def _resolve_sign_in_ready(db, tenant: Tenant) -> bool:
    """Whether the tenant has an enabled user-scope identity provider.

    Uses the per-tenant OIDC registry — ONLY the tenant's own slot (the
    shared NULL-tenant slot is retired).  Never loads provider secrets.
    """
    from app.main import _get_registry

    registry = _get_registry()
    if not registry.initialized:
        return False
    # Tenancy OFF: the ONLY lookup is the explicit DEFAULT (root)
    # provider — a tenant-addressed lookup is not valid with the switch
    # off (the root workspace is THE default tenant).
    if not registry.multi_tenancy_enabled:
        return registry.get_default_provider("user") is not None
    return registry.has_user_provider(
        tenant_id=tenant.id,
        is_system_tenant=bool(tenant.is_system_tenant),
    )


@TenantAuthRouter.get("/tenant", response_model=TenantDiscoveryResponse)
async def discover_tenant(
    request: Request,
    db: DbSession,
    slug: Optional[str] = Query(default=None, description="Explicit tenant slug"),
) -> TenantDiscoveryResponse:
    """PUBLIC tenant discovery by host (or ``?slug=``) for the login page.

    Returns only sign-in-relevant branding: name, slug, lifecycle status,
    and whether sign-in is configured.  Suspended/deleted tenants are
    reported with their status so the UI can block sign-in.  With the
    tenancy switch off the response carries no tenant at all.
    """
    settings_service = get_platform_settings_service()
    multi_tenancy_enabled = await settings_service.is_multi_tenancy_enabled(db)
    if not multi_tenancy_enabled:
        return TenantDiscoveryResponse(multi_tenancy_enabled=False, tenant=None)

    # Candidate slug: explicit query param wins, then X-Tenant header,
    # then the Host subdomain.
    candidate: Optional[str] = (slug or "").strip().lower() or None
    if candidate is None:
        extracted = extract_slug_candidate(request)
        candidate = extracted.slug if extracted else None

    if candidate is None:
        # Base-domain / dev-host requests: no tenant address — the login
        # page falls back to the platform (single-tenant-style) surface.
        return TenantDiscoveryResponse(multi_tenancy_enabled=True, tenant=None)

    result = await db.execute(select(Tenant).where(Tenant.slug == candidate))
    tenant = result.scalar_one_or_none()
    if tenant is None or tenant.status == TenantStatus.deleted:
        # Unknown slugs are indistinguishable from deleted ones (no leak)
        return TenantDiscoveryResponse(multi_tenancy_enabled=True, tenant=None)

    if tenant.status == TenantStatus.suspended:
        return TenantDiscoveryResponse(
            multi_tenancy_enabled=True,
            tenant=PublicTenantInfo(
                slug=tenant.slug,
                name=tenant.name,
                status=TenantStatus.suspended.value,
                sign_in_ready=False,
            ),
        )

    return TenantDiscoveryResponse(
        multi_tenancy_enabled=True,
        tenant=PublicTenantInfo(
            slug=tenant.slug,
            name=tenant.name,
            status=TenantStatus.active.value,
            sign_in_ready=await _resolve_sign_in_ready(db, tenant),
        ),
    )


@TenantAuthRouter.get("/tenant-memberships", response_model=TenantMembershipsResponse)
async def list_my_tenant_memberships(
    request: Request,
    db: DbSession,
) -> TenantMembershipsResponse:
    """List the authenticated caller's active tenant memberships.

    Powers the sign-in organization picker: only the caller's own
    memberships are visible, default tenant first.  Returns an empty
    list when the tenancy switch is off.
    """
    settings_service = get_platform_settings_service()
    multi_tenancy_enabled = await settings_service.is_multi_tenancy_enabled(db)
    if not multi_tenancy_enabled:
        return TenantMembershipsResponse(multi_tenancy_enabled=False, items=[])

    claims = getattr(request.state, "identity", {}) or {}
    sub = claims.get("sub", "")
    if not sub:
        return TenantMembershipsResponse(multi_tenancy_enabled=True, items=[])

    # Identity-plane lookup (FIX-20260929-221449): the caller resolves by
    # sub regardless of any session tenant scope — the org picker must
    # see the platform-level user record.
    from app.db.tenant_scoping import execute_unscoped

    user_result = await execute_unscoped(
        db, select(PlatformUser).where(PlatformUser.sub == sub)
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        return TenantMembershipsResponse(multi_tenancy_enabled=True, items=[])

    result = await db.execute(
        select(TenantUserMembership, Tenant)
        .join(Tenant, Tenant.id == TenantUserMembership.tenant_id)
        .where(
            TenantUserMembership.user_id == user.id,
            TenantUserMembership.status == TenantUserMembershipStatus.active,
            Tenant.status == TenantStatus.active,
        )
        .order_by(
            TenantUserMembership.is_default.desc(),
            Tenant.name.asc(),
        )
    )
    items = [
        TenantMembershipRead(
            tenant_id=str(membership.tenant_id),
            tenant_slug=tenant.slug,
            tenant_name=tenant.name,
            tenant_role=membership.tenant_role.value,
            is_default=bool(membership.is_default),
        )
        for membership, tenant in result.all()
    ]
    return TenantMembershipsResponse(multi_tenancy_enabled=True, items=items)


# ── Self-serve registration & platform-password sign-in (Phase 10) ──────────


class RegisterAccountRequest(BaseModel):
    """Account-first self-serve registration input."""

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=8, max_length=128)
    organization_name: str = Field(..., min_length=1, max_length=200)
    slug: str = Field(..., min_length=3, max_length=63, description="Desired tenant address")


class VerificationAttemptRead(BaseModel):
    """True outcome of the post-registration verification send attempt.

    The vocabulary is the registration-facing one: ``sent`` (provider
    accepted), ``unconfirmed`` (configured but not proven) or ``unavailable``
    (no usable integration / provider failure).  It never claims a send that
    did not happen.
    """

    outcome: Literal["sent", "unconfirmed", "unavailable"]
    detail: str | None = None


class RegisterAccountResponse(BaseModel):
    """Verification-required registration result — **no token, no session**.

    The account, workspace and root membership exist, but the account is
    ``unverified`` and cannot sign in until the emailed link is opened.  The
    Web UI routes to the check-email screen using this result.
    """

    tenant_id: str
    name: str
    slug: str
    your_role: str
    is_root: bool
    email: str
    email_status: Literal["unverified"] = "unverified"
    verification_required: bool = True
    verification: VerificationAttemptRead
    next_step: Literal["check_email"] = "check_email"


class RegistrationAvailabilityResponse(BaseModel):
    """Public, account-free self-serve registration readiness.

    Identical for every visitor: the derived availability plus whether the
    registration gate is open (configured, enabled and not failing).
    """

    registration_open: bool
    email_available: bool
    email_status: str
    reason: str | None = None
    message: str | None = None


class LoginPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=128)
    #: Optional workspace address (slug).  When supplied, the sign-in must
    #: match one of the account's ACTIVE memberships; otherwise the attempt is
    #: refused with ``workspace_not_accessible`` (no existence disclosure
    #: beyond the public discovery surface).
    workspace: str | None = Field(default=None, max_length=200)


class WorkspaceChoice(BaseModel):
    """One workspace a multi-workspace account may choose after sign-in."""

    tenant_id: str
    tenant_slug: str
    tenant_name: str
    your_role: str
    is_default: bool


class LoginPasswordResponse(BaseModel):
    """Password sign-in result: a tenant-bound session OR a workspace choice.

    Backward compatible with the single-workspace contract: a direct sign-in
    carries the session token plus tenant info (exactly as before).  A
    multi-workspace sign-in instead carries ``requires_workspace_selection``,
    a short-lived ``selection_token`` and the chooser's ``workspaces`` — and
    NO session token; the session is only issued once a workspace is chosen
    (``POST /auth/select-workspace``).
    """

    access_token: str | None = None
    token_type: str = "bearer"
    tenant_id: str | None = None
    tenant_slug: str | None = None
    tenant_name: str | None = None
    your_role: str | None = None
    requires_workspace_selection: bool = False
    selection_token: str | None = None
    workspaces: list[WorkspaceChoice] = Field(default_factory=list)


class SelectWorkspaceRequest(BaseModel):
    """Exchange a selection credential for a workspace-bound session."""

    selection_token: str = Field(..., min_length=1, max_length=4096)
    workspace: str = Field(..., min_length=1, max_length=200)


#: Structured refusal codes for the workspace sign-in paths.
WORKSPACE_NOT_ACCESSIBLE_CODE = "workspace_not_accessible"
WORKSPACE_SELECTION_INVALID_CODE = "workspace_selection_invalid"

WORKSPACE_NOT_ACCESSIBLE_MESSAGE = (
    "You do not have access to that workspace. Sign in to choose a workspace "
    "you belong to."
)
WORKSPACE_SELECTION_INVALID_MESSAGE = (
    "This workspace selection has expired or is no longer valid. Sign in "
    "again to choose a workspace."
)


def _workspace_not_accessible_error() -> HTTPException:
    """403 for an explicit workspace the account cannot enter.

    Deliberately identical for "no such workspace", "not a member" and
    "workspace suspended" — the password path never discloses which.
    """
    return HTTPException(
        status_code=403,
        detail={
            "code": WORKSPACE_NOT_ACCESSIBLE_CODE,
            "message": WORKSPACE_NOT_ACCESSIBLE_MESSAGE,
        },
    )


def _workspace_selection_invalid_error() -> HTTPException:
    """401 for an expired/invalid selection credential → back to sign-in."""
    return HTTPException(
        status_code=401,
        detail={
            "code": WORKSPACE_SELECTION_INVALID_CODE,
            "message": WORKSPACE_SELECTION_INVALID_MESSAGE,
            "next_step": "sign_in",
        },
    )


async def _email_not_verified_error(db, user: PlatformUser) -> HTTPException:
    """The distinct actionable refusal for a verified credential.

    Built after the password has verified (never an authentication oracle).
    """
    from app.services.tenancy.email_verification_service import (
        EmailVerificationService,
    )

    verification_status = await EmailVerificationService().get_status(
        db, account=user
    )
    return HTTPException(
        status_code=403,
        detail={
            "code": "email_not_verified",
            "message": (
                "Your email address is not verified yet. Open the "
                "verification link we emailed you, or request a new one, "
                "then sign in again."
            ),
            "email": user.email,
            "next_step": "verify_email",
            "resend_available": True,
            "retry_after_seconds": verification_status.retry_after_seconds,
        },
    )


async def _load_workspace_tenant(db, tenant_id) -> Tenant | None:
    """Load a workspace row by id (identity-plane; no session-scope narrowing)."""
    from app.db.tenant_scoping import execute_unscoped

    return (
        await execute_unscoped(
            db, select(Tenant).where(Tenant.id == tenant_id)
        )
    ).scalar_one_or_none()


def _workspace_choice(membership) -> WorkspaceChoice:
    return WorkspaceChoice(
        tenant_id=str(membership.tenant_id),
        tenant_slug=membership.tenant_slug,
        tenant_name=membership.tenant_name,
        your_role=membership.tenant_role,
        is_default=membership.is_default,
    )


async def _audit_workspace_sign_in(
    db,
    *,
    user: PlatformUser,
    membership,
    phase: str,
    workspace_count: int,
    actor_ip: str | None,
) -> None:
    """Record the sign-in on the existing audit trail (value-free detail).

    Reuses ``TenantAuditEvent`` via :class:`TenantAuditService` — no new table
    and no new persistence surface.  The detail names the phase and a count
    only: never a credential, password, token or workspace name.
    """
    from app.db.models.tenant_audit_event import (
        TenantAuditActorType,
        TenantAuditEventType,
    )
    from app.services.tenancy.tenant_audit_service import TenantAuditService

    await TenantAuditService().record_safe(
        db,
        TenantAuditEventType.workspace_sign_in,
        tenant_id=membership.tenant_id,
        actor_type=TenantAuditActorType.tenant_user,
        actor_id=user.id,
        actor_ip=actor_ip,
        target_resource=f"tenant:{membership.tenant_id}",
        detail={"phase": phase, "workspace_count": workspace_count},
        is_security_relevant=True,
    )


async def _issue_workspace_session(
    db,
    *,
    user: PlatformUser,
    membership,
    phase: str,
    workspace_count: int,
    actor_ip: str | None,
) -> LoginPasswordResponse:
    """Issue the tenant-bound session for a resolved workspace membership."""
    from app.services.tenancy.platform_account_auth_service import (
        create_platform_account_token,
    )

    tenant = await _load_workspace_tenant(db, membership.tenant_id)
    if tenant is None:
        # The workspace disappeared between resolution and issue — refuse the
        # same way an inaccessible workspace is refused (never a partial session).
        raise _workspace_not_accessible_error()
    token = create_platform_account_token(
        user=user, tenant=tenant, tenant_role=membership.tenant_role
    )
    await _audit_workspace_sign_in(
        db,
        user=user,
        membership=membership,
        phase=phase,
        workspace_count=workspace_count,
        actor_ip=actor_ip,
    )
    return LoginPasswordResponse(
        access_token=token,
        tenant_id=str(membership.tenant_id),
        tenant_slug=membership.tenant_slug,
        tenant_name=membership.tenant_name,
        your_role=membership.tenant_role,
    )


@TenantAuthRouter.get(
    "/registration/availability",
    response_model=RegistrationAvailabilityResponse,
)
@_limiter.limit("60/minute")
async def registration_availability(
    request: Request,
    db: DbSession,
) -> RegistrationAvailabilityResponse:
    """PUBLIC, account-free self-serve registration readiness probe.

    Returns the deployment's derived email availability plus whether the
    registration gate is open (configured + enabled + not failing).  The
    answer is identical for every visitor and carries no address, account or
    per-typed-input detail.  The sign-up screen uses it before offering the
    form; the registration service enforces the same predicate server-side.
    """
    availability = await resolve_platform_email_availability(db)
    open_ = is_registration_available(availability)
    reason = registration_unavailable_reason(availability.status)
    return RegistrationAvailabilityResponse(
        registration_open=open_,
        email_available=open_,
        email_status=availability.status.value,
        reason=reason.value if reason is not None else None,
        message=None if open_ else REGISTRATION_UNAVAILABLE_MESSAGE,
    )


@TenantAuthRouter.post("/register", response_model=RegisterAccountResponse)
@_limiter.limit("10/hour")
async def register_account(
    body: RegisterAccountRequest,
    request: Request,
    db: DbSession,
) -> RegisterAccountResponse:
    """PUBLIC account-first self-serve registration (multi-tenancy on only).

    Atomically creates the platform account (email + hashed password,
    platform-issued ``sub``), the tenant (name + unique slug) and the owner's
    ROOT membership in ONE transaction.  Registration is refused **before any
    write** when the platform email gate is closed (configured + enabled + not
    failing is required).  On success the account starts ``unverified``, a
    verification request is issued and delivery is attempted **after** the
    commit, and the response is a verification-required result carrying **no**
    access token or session artifact.  Duplicate emails, one-tenant-per-user,
    slug conflicts and invalid fields are rejected before anything is written.
    """
    from app.db.models.email_verification_request import (
        EmailVerificationRequestSource,
    )
    from app.services.tenancy.email_verification_service import (
        EmailVerificationService,
    )
    from app.services.tenancy.tenant_registration_service import (
        TenantRegistrationError,
        TenantRegistrationService,
        _throttle_check,
    )

    client_ip = request.client.host if request.client else "unknown"
    if not _throttle_check(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many registration attempts — please try again later",
        )

    service = TenantRegistrationService()
    try:
        result = await service.register(
            db,
            email=body.email,
            password=body.password,
            organization_name=body.organization_name,
            slug=body.slug,
            actor_ip=client_ip,
        )
        await db.commit()
    except RegistrationUnavailableError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "code": "registration_unavailable",
                "reason": exc.reason.value,
                "message": exc.message,
            },
        )
    except TenantRegistrationError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except Exception:
        await db.rollback()
        logger.exception("Self-serve registration failed")
        raise HTTPException(
            status_code=500, detail="Registration failed — please try again"
        )

    await db.refresh(result.tenant)

    # ── Post-commit verification issue + send attempt (6.4) ─────────────
    # Deliberately outside the registration transaction: a send failure must
    # never roll back the account/tenant/membership or block the response.
    # Any exception is converted to the honest ``unavailable`` outcome.
    outcome_label: Literal["sent", "unconfirmed", "unavailable"] = "unavailable"
    outcome_detail: str | None = None
    try:
        issue = await EmailVerificationService().issue_verification(
            db,
            account=result.user,
            tenant=result.tenant,
            source=EmailVerificationRequestSource.registration,
            actor_ip=client_ip,
        )
        await db.commit()
        outcome_label = issue.public_label  # type: ignore[assignment]
        outcome_detail = issue.detail
    except Exception:
        # The account/tenant/membership are already committed — never undo them.
        await db.rollback()
        logger.exception(
            "Post-registration verification issue failed; account retained "
            "unverified (user_id=%s)",
            result.user.id,
        )

    return RegisterAccountResponse(
        tenant_id=str(result.tenant.id),
        name=result.tenant.name,
        slug=result.tenant.slug,
        your_role=result.membership.tenant_role.value,
        is_root=True,
        email=result.user.email,
        email_status=EmailStatus.unverified.value,
        verification_required=True,
        verification=VerificationAttemptRead(
            outcome=outcome_label, detail=outcome_detail
        ),
        next_step="check_email",
    )


@TenantAuthRouter.post("/login-password", response_model=LoginPasswordResponse)
@_limiter.limit("30/minute")
async def login_password(
    body: LoginPasswordRequest,
    request: Request,
    db: DbSession,
) -> LoginPasswordResponse:
    """PUBLIC sign-in for platform-issued (self-serve) accounts.

    Authenticates email + password against the stored bcrypt credential, then
    enforces the email-verification admission gate: an unverified account is
    refused with the distinct ``email_not_verified`` outcome and no session.
    Wrong password / unknown account failures stay generic — no user
    enumeration.

    A verified account resolves **all** its active workspace memberships:

    - ``workspace`` supplied → it must be one of them, otherwise 403
      ``workspace_not_accessible``; a match receives that workspace's session.
    - no ``workspace`` and exactly one membership → that workspace's session.
    - no ``workspace`` and several memberships → ``requires_workspace_selection``
      with a short-lived single-purpose ``selection_token`` and the workspace
      list; **no** session token is issued.
    - no active membership → the existing ``no_access_to_workspace`` refusal.

    With multi-tenancy disabled the root/system workspace is the only one
    (unchanged behaviour): the chooser never appears and a non-root workspace
    is refused.
    """
    from app.api.deps import NoWorkspaceAccessError
    from app.services.tenancy.platform_account_auth_service import (
        authenticate_platform_account,
        check_platform_account_admitted,
        create_workspace_selection_token,
        normalize_workspace,
        select_workspace_membership,
        PlatformAccountEmailNotVerifiedError,
    )
    from app.services.tenancy.platform_settings_service import (
        get_platform_settings_service,
    )

    authenticated = await authenticate_platform_account(
        db, email=body.email, password=body.password
    )
    if authenticated is None:
        raise HTTPException(
            status_code=401, detail="Invalid email or password"
        )
    user = authenticated.user

    # ── EMAIL-VERIFICATION ADMISSION (6.6) ──────────────────────────────
    # The password has verified; an unverified platform account is refused
    # with the distinct actionable outcome and NO session.  Wrong password /
    # unknown account already returned the generic 401 above, so this gate
    # never widens the authentication oracle.  Federated accounts never reach
    # this path (no platform credential -> generic failure above).
    try:
        check_platform_account_admitted(user)
    except PlatformAccountEmailNotVerifiedError:
        logger.info(
            "login-password refused: email not verified (user_id=%s)", user.id
        )
        error = await _email_not_verified_error(db, user)
        raise error

    memberships = list(authenticated.memberships)

    # ── LOGIN ADMISSION (tenancy OFF) ─────────────────────────────────────
    # The root workspace is THE default tenant and users cannot switch.  Only
    # the root/system (owner) membership is enterable, exactly as before; any
    # other account is refused with the structured no_access_to_workspace 403
    # (a permission denial, never an auth failure — and no token is issued).
    multi_tenancy_enabled = await get_platform_settings_service(
    ).is_multi_tenancy_enabled(db)
    if not multi_tenancy_enabled:
        memberships = [
            membership
            for membership in memberships
            if membership.is_root and membership.is_system_tenant
        ]
        if not memberships:
            owned = next(
                (m for m in authenticated.memberships if m.is_root), None
            )
            if owned is not None:
                logger.warning(
                    "login-password rejected under tenancy OFF: account belongs "
                    "to non-root tenant slug=%s — the root workspace is the only "
                    "tenant when multi-tenancy is disabled",
                    owned.tenant_slug,
                )
                raise NoWorkspaceAccessError(tenant_slug=owned.tenant_slug)
            raise NoWorkspaceAccessError()

    workspace = normalize_workspace(body.workspace)
    if workspace is not None:
        chosen = select_workspace_membership(memberships, workspace)
        if chosen is None:
            logger.info(
                "login-password refused: workspace not accessible (user_id=%s)",
                user.id,
            )
            raise _workspace_not_accessible_error()
        return await _issue_workspace_session(
            db,
            user=user,
            membership=chosen,
            phase="password",
            workspace_count=len(memberships),
            actor_ip=request.client.host if request.client else None,
        )

    if not memberships:
        raise NoWorkspaceAccessError()

    if len(memberships) == 1:
        return await _issue_workspace_session(
            db,
            user=user,
            membership=memberships[0],
            phase="password",
            workspace_count=1,
            actor_ip=request.client.host if request.client else None,
        )

    # Several active memberships and no explicit workspace: hand the browser a
    # short-lived, single-purpose selection credential plus the chooser list.
    # No session token is issued until a workspace is chosen (and re-checked).
    logger.info(
        "login-password requires workspace selection (user_id=%s, count=%d)",
        user.id,
        len(memberships),
    )
    return LoginPasswordResponse(
        requires_workspace_selection=True,
        selection_token=create_workspace_selection_token(
            user=user, memberships=memberships
        ),
        workspaces=[_workspace_choice(m) for m in memberships],
    )


@TenantAuthRouter.post("/select-workspace", response_model=LoginPasswordResponse)
@_limiter.limit("30/minute")
async def select_workspace(
    body: SelectWorkspaceRequest,
    request: Request,
    db: DbSession,
) -> LoginPasswordResponse:
    """PUBLIC exchange of a selection credential for a workspace session.

    The credential only names the authenticated subject and the workspaces
    they may choose from; it never authorizes one.  This endpoint re-checks
    everything: signature/purpose/expiry, the account, the email-verification
    admission, the workspace membership and the workspace status (a membership
    removed or workspace suspended between the two steps is refused), and that
    the chosen workspace is in the credential's allowed set.  An expired or
    invalid credential returns 401 with ``next_step: sign_in``.
    """
    from app.db.tenant_scoping import execute_unscoped
    from app.services.tenancy.platform_account_auth_service import (
        check_platform_account_admitted,
        list_active_memberships,
        select_workspace_membership,
        validate_workspace_selection_token,
        PlatformAccountEmailNotVerifiedError,
    )
    from app.services.tenancy.platform_settings_service import (
        get_platform_settings_service,
    )

    claims = validate_workspace_selection_token(body.selection_token)
    if claims is None:
        raise _workspace_selection_invalid_error()

    user = (
        await execute_unscoped(
            db, select(PlatformUser).where(PlatformUser.sub == claims.sub)
        )
    ).scalar_one_or_none()
    if user is None:
        raise _workspace_selection_invalid_error()

    try:
        check_platform_account_admitted(user)
    except PlatformAccountEmailNotVerifiedError:
        logger.info(
            "select-workspace refused: email not verified (user_id=%s)", user.id
        )
        error = await _email_not_verified_error(db, user)
        raise error

    memberships = await list_active_memberships(db, user=user)

    multi_tenancy_enabled = await get_platform_settings_service(
    ).is_multi_tenancy_enabled(db)
    if not multi_tenancy_enabled:
        memberships = [
            membership
            for membership in memberships
            if membership.is_root and membership.is_system_tenant
        ]

    chosen = select_workspace_membership(memberships, body.workspace)
    if chosen is None or chosen.tenant_id not in claims.allowed_tenants:
        logger.info(
            "select-workspace refused: workspace not accessible (user_id=%s)",
            user.id,
        )
        raise _workspace_not_accessible_error()

    return await _issue_workspace_session(
        db,
        user=user,
        membership=chosen,
        phase="selection",
        workspace_count=len(memberships),
        actor_ip=request.client.host if request.client else None,
    )
