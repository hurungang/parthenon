"""Platform Account Auth Service — password credentials + platform JWTs.

Self-serve (Phase 10) accounts are PLATFORM-issued: email + password
stored on ``PlatformUser`` (deliberately outside the per-tenant OIDC
registry), authenticating against Control Center itself.

- Passwords are hashed with **bcrypt** — the exact scheme used for the
  super admin credential (``super_admin_auth_service``), so no second
  hashing scheme enters the codebase.
- Sign-in issues an HS256 platform JWT (same signing key as the super
  admin token, ``settings.secret_key``) bound to the user's owned
  tenant: the ``tenant`` claim (slug) makes the token pass the existing
  tenant-claim middleware check, and the ``platform_account`` marker
  routes validation through the platform-account tier of
  ``validate_raw_token`` (never through per-tenant OIDC providers).
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass
from collections.abc import Sequence
from datetime import datetime, timezone

import bcrypt
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant

logger = logging.getLogger(__name__)

#: Lifetime of a platform-account session token (8 hours).
PLATFORM_ACCOUNT_TOKEN_EXPIRY_SECONDS = 8 * 60 * 60

#: Claim marking a token as a platform-issued account token.
PLATFORM_ACCOUNT_CLAIM = "platform_account"

#: Claim carrying the account's ``credential_version`` at issue time.
#:
#: The generation is the account-wide session invalidation point: a password
#: reset or change advances ``PlatformUser.credential_version`` and every token
#: stamped with an older value stops validating.  Tokens minted before this
#: claim existed carry no value and read as generation ``0`` — the initial
#: generation of every pre-existing account — so they are not rejected outright
#: merely for predating the claim.
PLATFORM_CREDENTIAL_VERSION_CLAIM = "credential_version"

#: Platform-issued subject prefix (never collides with OIDC `sub` values).
PLATFORM_ACCOUNT_SUB_PREFIX = "platform_account:"

# ── Workspace selection credential (multi-workspace password sign-in) ────────
#
# Issued AFTER the password has verified when an account belongs to more than
# one active workspace.  It is a signed, short-lived, SINGLE-PURPOSE credential
# that names only the authenticated subject and the workspace ids the account
# may choose from; it is explicitly NOT an API bearer token (no
# ``platform_account`` marker, no ``tenant`` claim) and the normal API auth path
# refuses it.  Selection itself re-checks membership and tenant status, so the
# credential alone never authorizes a workspace.

#: Claim naming the token's single purpose (also read by the API auth path).
WORKSPACE_SELECTION_CLAIM = "purpose"

#: The only purpose value a selection credential may carry.
WORKSPACE_SELECTION_PURPOSE = "workspace_select"

#: Claim carrying the workspace ids the subject may choose from.
WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM = "allowed_tenants"

#: Selection-credential lifetime (minutes-scale; no env var by design).
WORKSPACE_SELECTION_TTL_SECONDS = 10 * 60

#: Stable refusal code for a correct password on an email-unverified account.
#: Shared with the frontend so the sign-in page can render the distinct
#: actionable refusal (never the generic auth failure).
EMAIL_NOT_VERIFIED_CODE = "email_not_verified"

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class PlatformAccountAuthError(Exception):
    """Raised when platform-account authentication fails (generic)."""


class PlatformAccountEmailNotVerifiedError(Exception):
    """Distinct admission refusal: correct password, unverified address.

    Raised **after** the credential verifies, so it is an actionable refusal
    rather than an authentication oracle.  It carries no session, no tenant and
    no workspace data — only the caller's own address (for the resend
    affordance).  Federated accounts never reach the platform password path and
    therefore never raise it.
    """

    def __init__(self, *, email: str) -> None:
        self.code = EMAIL_NOT_VERIFIED_CODE
        self.email = email
        super().__init__(
            "Your email address is not verified yet. Verify it to sign in."
        )


def check_platform_account_admitted(account: PlatformUser) -> None:
    """Enforce the sign-in admission gate for a verified credential.

    A platform-issued account is admitted only when its address is verified.
    Raises :class:`PlatformAccountEmailNotVerifiedError` for an ``unverified``
    account; federated accounts (no platform credential) are not gated and pass.
    Called by the sign-in route only **after** the password has verified, so the
    wrong-password and unknown-account paths stay generic.
    """
    if not account.password_credential:
        return
    if account.email_status is not EmailStatus.verified:
        raise PlatformAccountEmailNotVerifiedError(email=account.email)


def normalize_email(email: str) -> str:
    """Trim + lowercase an email address (uniqueness canonical form)."""
    return (email or "").strip().lower()


def normalize_workspace(workspace: str | None) -> str | None:
    """Canonical workspace address form (slug): trimmed, lowercase.

    Returns ``None`` for an empty/absent value so callers can treat "no
    workspace supplied" uniformly (discovery resolves slugs the same way).
    """
    candidate = (workspace or "").strip().lower()
    return candidate or None


def is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(normalize_email(email)))


def validate_password_rules(password: str) -> str | None:
    """Return a rejection reason for a weak password, or None when OK."""
    if not password or len(password) < 8:
        return "Password must be at least 8 characters long"
    if len(password) > 128:
        return "Password must be at most 128 characters long"
    if not re.search(r"[A-Za-z]", password):
        return "Password must contain at least one letter"
    if not re.search(r"[0-9]", password):
        return "Password must contain at least one digit"
    return None


def hash_password(plaintext: str) -> str:
    """Hash a password with bcrypt (same scheme as the super admin)."""
    return bcrypt.hashpw(plaintext.encode(), bcrypt.gensalt()).decode()


def verify_password(plaintext: str, hashed: str) -> bool:
    """Constant-time bcrypt verification; False on any malformed hash."""
    try:
        return bcrypt.checkpw(plaintext.encode(), hashed.encode())
    except Exception:
        return False


def new_platform_sub() -> str:
    """A fresh platform-issued subject for a self-serve account."""
    return f"{PLATFORM_ACCOUNT_SUB_PREFIX}{uuid.uuid4()}"


def create_platform_account_token(
    *,
    user: PlatformUser,
    tenant: Tenant,
    tenant_role: str = "tenant_admin",
) -> str:
    """Issue a tenant-bound platform JWT for a platform-issued account.

    Claims follow the existing token conventions: ``tenant`` (slug)
    satisfies the tenant-claim middleware binding; ``platform_account``
    marks the validation tier; ``platform_role`` carries the tenant role
    surfaced through membership; ``credential_version`` stamps the account's
    current credential generation (see
    :data:`PLATFORM_CREDENTIAL_VERSION_CLAIM`), which validation compares
    against the stored generation so a password reset/change invalidates every
    token minted before it.
    """
    now = int(time.time())
    claims = {
        "sub": user.sub,
        "email": user.email,
        "name": user.display_name,
        PLATFORM_ACCOUNT_CLAIM: True,
        # Tokens read as generation 0 when this is absent (legacy tokens).
        PLATFORM_CREDENTIAL_VERSION_CLAIM: int(
            getattr(user, "credential_version", 0) or 0
        ),
        "platform_role": tenant_role,
        "tenant": tenant.slug,
        "tenant_id": str(tenant.id),
        "tenant_access": "tenant",
        "iat": now,
        "exp": now + PLATFORM_ACCOUNT_TOKEN_EXPIRY_SECONDS,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(claims, get_settings().secret_key, algorithm="HS256")


def validate_platform_account_token(token: str) -> dict | None:
    """Validate a platform-account JWT; None when it is not one / invalid.

    Signature + claims only (no DB round-trip) — callers that must also
    enforce the credential generation use
    :func:`validate_platform_token_with_generation`, whose comparison needs the
    stored account.  Downstream authorization re-resolves the PlatformUser row,
    so a deleted account cannot act even with an unexpired token.
    """
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
    except JWTError as exc:
        logger.debug("Platform account token invalid: %s", exc)
        return None
    if not payload.get(PLATFORM_ACCOUNT_CLAIM):
        return None
    # Single-purpose credentials (e.g. the workspace-selection token) are
    # never API bearer tokens: a ``purpose`` marker disqualifies the token.
    if payload.get(WORKSPACE_SELECTION_CLAIM):
        return None
    if not payload.get("sub") or not payload.get("tenant"):
        return None
    return payload


def platform_token_credential_generation(claims: dict) -> int | None:
    """The credential generation a platform token was minted at.

    A token without the claim reads as generation ``0`` (the initial
    generation of every account that predates generation stamping).  A claim
    that is present but not a non-negative integer is malformed and yields
    ``None`` so validation rejects it rather than coercing a value.
    """
    value = claims.get(PLATFORM_CREDENTIAL_VERSION_CLAIM)
    if value is None:
        return 0
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


async def validate_platform_token_with_generation(
    db: AsyncSession, claims: dict
) -> bool:
    """DB-aware platform-token validation: the stamped generation must be current.

    Resolves the account by ``sub`` (identity plane — unscoped, because a
    session's workspace membership is irrelevant to its credential state) and
    compares the token's generation claim with the stored
    ``PlatformUser.credential_version``.  A reset or change advances the stored
    generation, so every token minted before it is refused on its next request
    — including the session that performed the reset.  No validity cache is
    used: invalidation is effective on the very next request.

    Tokens predating the claim read as generation ``0``.  A missing account is a
    rejection (the token outlived its account).  Never logs token material.
    """
    sub = claims.get("sub")
    if not sub:
        return False
    generation = platform_token_credential_generation(claims)
    if generation is None:
        return False

    from app.db.tenant_scoping import execute_unscoped

    user = (
        await execute_unscoped(
            db, select(PlatformUser).where(PlatformUser.sub == str(sub))
        )
    ).scalar_one_or_none()
    if user is None:
        return False
    current = int(getattr(user, "credential_version", 0) or 0)
    if current != generation:
        logger.info(
            "Platform token rejected: credential generation %d != current %d "
            "(sub=%s)",
            generation,
            current,
            sub,
        )
        return False
    return True


@dataclass(frozen=True)
class AuthenticatedPlatformAccount:
    """A verified platform credential plus ALL its active memberships."""

    user: PlatformUser
    memberships: tuple["WorkspaceMembership", ...]


async def authenticate_platform_account(
    db: AsyncSession, *, email: str, password: str
) -> AuthenticatedPlatformAccount | None:
    """Verify email+password; return the account + ALL active memberships.

    Credential verification is the only thing that can fail **generically**
    here (``None`` for an unknown address, a federated account or a wrong
    password — no user enumeration).  Workspace admission is decided by the
    caller: one active membership signs in directly, several offer the
    chooser, none is the existing no-access refusal.  Memberships are
    resolved only AFTER the credential verifies.
    """
    normalized = normalize_email(email)
    user = (
        await db.execute(
            select(PlatformUser).where(PlatformUser.email == normalized)
        )
    ).scalar_one_or_none()
    if user is None or not user.password_credential:
        return None
    if not verify_password(password, user.password_credential):
        return None

    memberships = await list_active_memberships(db, user=user)
    return AuthenticatedPlatformAccount(
        user=user, memberships=tuple(memberships)
    )


# ── Active workspace memberships (multi-workspace sign-in) ───────────────────


@dataclass(frozen=True)
class WorkspaceMembership:
    """One ACTIVE workspace membership of a platform account.

    Only memberships that can actually be entered are represented: the
    membership is ``active`` AND its workspace is ``active``.
    """

    tenant_id: uuid.UUID
    tenant_slug: str
    tenant_name: str
    tenant_role: str
    is_default: bool
    is_root: bool
    is_system_tenant: bool


@dataclass(frozen=True)
class WorkspaceSelectionClaims:
    """A verified, short-lived workspace-selection credential."""

    sub: str
    allowed_tenants: tuple[uuid.UUID, ...]
    jti: str
    expires_at: datetime


async def list_active_memberships(
    db: AsyncSession, *, user: PlatformUser
) -> list[WorkspaceMembership]:
    """The account's ACTIVE workspace memberships, deterministic order.

    A membership counts only when it is ``active`` and its workspace is
    ``active`` (a suspended/removed membership or workspace can never be
    entered).  Order is the product contract — ``is_default DESC, name ASC``
    — so a caller can take the first entry as the pre-selected workspace.

    The lookup runs identity-plane (``execute_unscoped``): "which workspaces
    may this authenticated account enter" must see every membership, never a
    subset narrowed by an unrelated session scope.
    """
    from app.db.models.tenant import TenantStatus
    from app.db.models.tenant_membership import (
        TenantUserMembership,
        TenantUserMembershipStatus,
    )
    from app.db.tenant_scoping import execute_unscoped

    rows = (
        await execute_unscoped(
            db,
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
            ),
        )
    ).all()

    return [
        WorkspaceMembership(
            tenant_id=membership.tenant_id,
            tenant_slug=tenant.slug,
            tenant_name=tenant.name,
            tenant_role=membership.tenant_role.value,
            is_default=bool(membership.is_default),
            is_root=bool(membership.is_root),
            is_system_tenant=bool(tenant.is_system_tenant),
        )
        for membership, tenant in rows
    ]


def select_workspace_membership(
    memberships: Sequence[WorkspaceMembership], workspace: str | None
) -> WorkspaceMembership | None:
    """The membership addressed by *workspace* (slug), if the account has it."""
    target = normalize_workspace(workspace)
    if target is None:
        return None
    for membership in memberships:
        if membership.tenant_slug == target:
            return membership
    return None


# ── Workspace selection credential ──────────────────────────────────────────


def create_workspace_selection_token(
    *, user: PlatformUser, memberships: Sequence[WorkspaceMembership]
) -> str:
    """Issue the short-lived single-purpose selection credential.

    Claims: ``sub`` (the authenticated platform subject), ``purpose``
    (marks the single allowed use), ``allowed_tenants`` (the workspace ids the
    subject may choose from), ``iat``/``exp`` (10 minutes) and ``jti``.

    Deliberately carries NO ``platform_account`` marker and NO ``tenant``
    claim: it is not an API bearer token (the normal auth path refuses it) and
    it cannot authorize a workspace on its own — selection re-checks the
    membership and the workspace status.
    """
    now = int(time.time())
    claims = {
        "sub": user.sub,
        WORKSPACE_SELECTION_CLAIM: WORKSPACE_SELECTION_PURPOSE,
        WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [
            str(membership.tenant_id) for membership in memberships
        ],
        "iat": now,
        "exp": now + WORKSPACE_SELECTION_TTL_SECONDS,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(claims, get_settings().secret_key, algorithm="HS256")


def validate_workspace_selection_token(
    token: str,
) -> WorkspaceSelectionClaims | None:
    """Verify a selection credential; ``None`` when it is not one / invalid.

    Enforces signature, expiry, the single-purpose marker and a well-formed
    allowed-workspace set.  A session token can never pass: the purpose claim
    must match exactly and the token must carry neither the
    ``platform_account`` marker nor a ``tenant`` binding.
    """
    try:
        payload = jwt.decode(
            token, get_settings().secret_key, algorithms=["HS256"]
        )
    except JWTError as exc:
        logger.debug("Workspace selection token invalid: %s", exc)
        return None

    if payload.get(WORKSPACE_SELECTION_CLAIM) != WORKSPACE_SELECTION_PURPOSE:
        return None
    # Single-purpose: a session token (or a credential of any other tier) must
    # never be accepted here.
    if payload.get(PLATFORM_ACCOUNT_CLAIM) or payload.get("tenant"):
        return None

    sub = payload.get("sub")
    jti = payload.get("jti")
    if not isinstance(sub, str) or not sub:
        return None
    if not isinstance(jti, str) or not jti:
        return None
    if "exp" not in payload:
        return None

    raw_allowed = payload.get(WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM)
    if not isinstance(raw_allowed, list) or not raw_allowed:
        return None
    allowed: list[uuid.UUID] = []
    for item in raw_allowed:
        try:
            allowed.append(uuid.UUID(str(item)))
        except (ValueError, TypeError, AttributeError):
            return None

    return WorkspaceSelectionClaims(
        sub=sub,
        allowed_tenants=tuple(allowed),
        jti=jti,
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc),
    )
