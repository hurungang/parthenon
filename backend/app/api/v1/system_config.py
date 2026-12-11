"""System Config API — identity provider and super admin management.

Identity-provider CONFIGURATION routes are guarded by
``tenant::identity_providers`` (``read`` for the authenticated get-by-scope,
``manage`` for create/update/toggle/delete) and authenticate the caller first.
The public ``GET /system/identity-providers`` discovery probe stays
unauthenticated (login-page bootstrap).  Root-tenant providers are managed on
the platform surface (``/platform/identity-providers``), which keeps its own
platform-administration gate.
"""

import logging
import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_permission
from app.core.resource_types import RT_TENANT_IDENTITY_PROVIDERS
from app.db.session import DbSession
from app.schemas.system_config import (
    IdentityProviderConfigCreate,
    IdentityProviderConfigListResponse,
    IdentityProviderConfigResponse,
    IdentityProviderConfigToggle,
    IdentityProviderConfigUpdate,
    OIDCTestRequest,
    OIDCTestResponse,
    SuperAdminLoginRequest,
    SuperAdminLoginResponse,
    SuperAdminStatusResponse,
)
from app.services.oidc_config_service import OIDCConfigError, OIDCConfigService
from app.core.tenant_context import get_tenant_context, tenant_id_or_none

logger = logging.getLogger(__name__)

SystemConfigRouter = APIRouter(prefix="/system", tags=["System Config"])
AuthRouter = APIRouter(prefix="/auth", tags=["Auth"])

#: Identity-provider CONFIGURATION parity: the authenticated get-by-scope route
#: requires ``tenant::identity_providers`` ``read``; create/update/toggle/delete
#: require ``manage``.  The tenant's own ``(tenant_id, provider_scope)`` slot is
#: the only addressable one (root-tenant providers live on the platform route).
#: NOTE: the PUBLIC ``GET /system/identity-providers`` discovery probe is
#: deliberately NOT gated — the login page calls it before any authentication
#: exists (method-aware middleware bypass).  Never add a dependency there.
_IDP_READ = require_permission(RT_TENANT_IDENTITY_PROVIDERS, "read")
_IDP_MANAGE = require_permission(RT_TENANT_IDENTITY_PROVIDERS, "manage")


def _require_authenticated(request: Request) -> None:
    """Dependency form of :func:`_require_auth`.

    Runs FIRST (declared before the permission dependency) so an
    unauthenticated request is a clean 401 instead of falling into a
    DB-backed authorization check.
    """
    _require_auth(request)


# ──────────────────────────────────────────────────────────────────────────────
# Auth endpoints (public)
# ──────────────────────────────────────────────────────────────────────────────


@AuthRouter.post("/super-admin/login", response_model=SuperAdminLoginResponse)
async def super_admin_login(
    request: Request,
    body: SuperAdminLoginRequest,
) -> SuperAdminLoginResponse:
    """Authenticate as the built-in super admin.

    Credentials are read from environment variables.
    Returns a short-lived internal JWT for platform access.
    Public endpoint — no prior auth required.
    """
    from app.services.super_admin_auth_service import (
        SuperAdminAuthError,
        super_admin_login as do_login,
    )
    try:
        token = do_login(body.username, body.password)
        return SuperAdminLoginResponse(
            access_token=token,
            username=body.username,
        )
    except SuperAdminAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


@AuthRouter.post("/super-admin/refresh", response_model=SuperAdminLoginResponse)
async def super_admin_refresh(
    request: Request,
) -> SuperAdminLoginResponse:
    """Refresh a super admin JWT.

    Requires a valid super admin token. Re-issues a fresh token for
    the same user if the account is still enabled.
    """
    from app.services.super_admin_auth_service import (
        SuperAdminAuthError,
        super_admin_enabled,
        super_admin_username,
        super_admin_reissue,
    )

    identity = getattr(request.state, "identity", None)
    if not identity or not identity.get("is_super_admin"):
        raise HTTPException(status_code=401, detail="Not a valid super admin session")

    username = identity.get("username", "")
    if not username:
        raise HTTPException(status_code=401, detail="Invalid token identity")

    if not super_admin_enabled() or super_admin_username() != username:
        raise HTTPException(status_code=401, detail="Super admin account is no longer valid")

    try:
        token = super_admin_reissue(username)
        return SuperAdminLoginResponse(
            access_token=token,
            username=username,
        )
    except SuperAdminAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


# ──────────────────────────────────────────────────────────────────────────────
# Identity Provider CRUD (System Config)
# ──────────────────────────────────────────────────────────────────────────────


def _get_changed_by(request: Request) -> str:
    """Extract the identity of the admin making the change."""
    identity = getattr(request.state, "identity", {})
    if identity.get("is_super_admin"):
        return identity.get("username", "super_admin")
    return identity.get("sub", "unknown")


def _resolved_tenant_id(request: Request):
    """Tenant id from the RESOLVED tenant context, or None.

    Provider CRUD is slot-addressed: a workspace request (``X-Tenant``
    resolved by TenantResolutionMiddleware) addresses that tenant's own
    ``(tenant_id, scope)`` slot ONLY.  A request WITHOUT a tenant
    context passes ``None`` — with multi-tenancy on that resolves NO
    provider (the shared NULL-tenant slot is retired); the ROOT
    tenant's providers are managed via the platform surface
    ``/platform/identity-providers`` instead.  ``/system/*`` writes
    without a context stay fail-closed 403 at the resolution middleware.
    """
    return tenant_id_or_none(get_tenant_context(request))


@SystemConfigRouter.get(
    "/identity-providers", response_model=IdentityProviderConfigListResponse
)
async def list_identity_providers(
    request: Request,
    db: DbSession,
) -> IdentityProviderConfigListResponse:
    """List all configured identity providers (user + agent).

    Public endpoint — accessible before OIDC auth so the login page can
    discover available providers. Client secrets are masked.
    """
    service = OIDCConfigService()
    configs = await service.list_providers(
        db, tenant_id=_resolved_tenant_id(request)
    )

    items = []
    for cfg in configs:
        resp = _config_to_response(cfg, mask_secret=True)
        items.append(resp)

    return IdentityProviderConfigListResponse(items=items, total=len(items))


@SystemConfigRouter.get(
    "/identity-providers/{scope}",
    response_model=IdentityProviderConfigResponse,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_READ)],
)
async def get_identity_provider(
    scope: str,
    request: Request,
    db: DbSession,
) -> IdentityProviderConfigResponse:
    """Get a single provider config by scope (user or agent).

    Requires super admin or admin auth.
    """
    _require_auth(request)
    service = OIDCConfigService()
    try:
        config = await service.get_by_scope(
            db, scope, tenant_id=_resolved_tenant_id(request)
        )
    except OIDCConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if config is None:
        raise HTTPException(status_code=404, detail=f"No provider config for scope '{scope}'")

    return _config_to_response(config, mask_secret=False)


@SystemConfigRouter.post(
    "/identity-providers",
    response_model=IdentityProviderConfigResponse,
    status_code=201,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def create_identity_provider(
    body: IdentityProviderConfigCreate,
    request: Request,
    db: DbSession,
) -> IdentityProviderConfigResponse:
    """Create a new identity provider config.

    Requires super admin or admin auth.
    Validates OIDC Discovery at the issuer URL before persisting.
    Rejects duplicate provider_scope entries.
    Triggers OIDCProviderRegistry hot-reload on success.
    """
    _require_auth(request)
    changed_by = _get_changed_by(request)
    service = OIDCConfigService()
    try:
        config = await service.create_provider(
            db,
            provider_scope=body.provider_scope,
            provider_type=body.provider_type,
            display_name=body.display_name,
            issuer_url=body.issuer_url,
            client_id=body.client_id,
            client_secret=body.client_secret,
            public_client_id=body.public_client_id,
            scopes=body.scopes,
            claim_mappings=body.claim_mappings,
            is_enabled=body.is_enabled,
            default_tenant_role=body.default_tenant_role,
            changed_by=changed_by,
            tenant_id=_resolved_tenant_id(request),
        )
        await db.commit()
        await _reload_registry(db, scope=body.provider_scope)
        return _config_to_response(config, mask_secret=False)
    except OIDCConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@SystemConfigRouter.put(
    "/identity-providers/{scope}",
    response_model=IdentityProviderConfigResponse,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def update_identity_provider(
    scope: str,
    body: IdentityProviderConfigUpdate,
    request: Request,
    db: DbSession,
) -> IdentityProviderConfigResponse:
    """Update an existing identity provider config.

    Requires super admin or admin auth.
    Only non-None fields in the request body are updated.
    Triggers OIDCProviderRegistry hot-reload on success.
    """
    _require_auth(request)
    changed_by = _get_changed_by(request)
    service = OIDCConfigService()
    try:
        config = await service.update_provider(
            db,
            scope,
            provider_type=body.provider_type,
            display_name=body.display_name,
            issuer_url=body.issuer_url,
            client_id=body.client_id,
            client_secret=body.client_secret,
            public_client_id=body.public_client_id,
            scopes=body.scopes,
            claim_mappings=body.claim_mappings,
            is_enabled=body.is_enabled,
            default_tenant_role=body.default_tenant_role,
            changed_by=changed_by,
            tenant_id=_resolved_tenant_id(request),
        )
        await db.commit()
        await _reload_registry(db, scope=scope)
        return _config_to_response(config, mask_secret=False)
    except OIDCConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@SystemConfigRouter.delete(
    "/identity-providers/{scope}",
    status_code=204,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def delete_identity_provider(
    scope: str,
    request: Request,
    db: DbSession,
) -> Response:
    """Delete an identity provider config.

    Requires super admin or admin auth.
    Triggers OIDCProviderRegistry hot-reload on success.
    """
    _require_auth(request)
    changed_by = _get_changed_by(request)
    service = OIDCConfigService()
    try:
        await service.delete_provider(
            db, scope, changed_by=changed_by, tenant_id=_resolved_tenant_id(request)
        )
        await db.commit()
        await _reload_registry(db, scope=scope)
    except OIDCConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return Response(status_code=204)


@SystemConfigRouter.patch(
    "/identity-providers/{scope}/toggle",
    response_model=IdentityProviderConfigResponse,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def toggle_identity_provider(
    scope: str,
    body: IdentityProviderConfigToggle,
    request: Request,
    db: DbSession,
) -> IdentityProviderConfigResponse:
    """Enable or disable a provider without deleting its config.

    Requires super admin or admin auth.
    """
    _require_auth(request)
    changed_by = _get_changed_by(request)
    service = OIDCConfigService()
    try:
        config = await service.toggle_provider(
            db,
            scope,
            is_enabled=body.is_enabled,
            changed_by=changed_by,
            tenant_id=_resolved_tenant_id(request),
        )
        await db.commit()
        await _reload_registry(db, scope=scope)
        return _config_to_response(config, mask_secret=False)
    except OIDCConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ──────────────────────────────────────────────────────────────────────────────
# OIDC Testing (System Config)
# ──────────────────────────────────────────────────────────────────────────────


@SystemConfigRouter.post(
    "/identity-providers/test",
    response_model=OIDCTestResponse,
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def test_oidc_connection(
    body: OIDCTestRequest,
    request: Request,
    db: DbSession,
) -> OIDCTestResponse:
    """Test OIDC connectivity for a given issuer URL.

    Performs step-by-step diagnostics: discovery fetch, issuer validation,
    JWKS verification, and token endpoint check.  Results are not persisted.

    Requires super admin or admin auth.
    """
    _require_auth(request)
    service = OIDCConfigService()
    result = await service.test_connection(
        issuer_url=body.issuer_url,
        client_id=body.client_id,
        client_secret=body.client_secret,
    )
    return OIDCTestResponse(**result)


@SystemConfigRouter.post(
    "/identity-providers/test-login",
    dependencies=[Depends(_require_authenticated), Depends(_IDP_MANAGE)],
)
async def initiate_test_login(
    body: OIDCTestRequest,
    request: Request,
    db: DbSession,
) -> dict:
    """Initiate a test OIDC authorization code flow.

    Returns a redirect URL that the frontend should open for the user.

    Requires super admin or admin auth.
    """
    _require_auth(request)
    if not (body.client_id or "").strip():
        # A test login without a client would just render the IdP's
        # "client not found" error page — fail fast with a clear error.
        raise HTTPException(
            status_code=400,
            detail=(
                "client_id is required for a test login: the authorization "
                "request cannot identify the OIDC client without it."
            ),
        )
    # Generate a test session ID and store in-memory or Redis for callback
    test_id = str(uuid4())

    # Build the authorization URL
    issuer_url = body.issuer_url.rstrip("/")
    service = OIDCConfigService()

    # Validate discovery first
    try:
        result = await service.test_connection(
            issuer_url=issuer_url,
            client_id=body.client_id,
            client_secret=body.client_secret,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    discovery = result.get("discovery_doc", {})
    auth_endpoint = discovery.get("authorization_endpoint", "")

    if not auth_endpoint:
        raise HTTPException(status_code=400, detail="No authorization_endpoint in discovery document")

    client_status = (result.get("client_id_status") or {}).get("status")
    if client_status == "invalid":
        raise HTTPException(
            status_code=400,
            detail=(result.get("client_id_status") or {}).get(
                "detail", "The OIDC client was rejected by the identity provider."
            ),
        )

    # Store test session (simple in-process dict for now)
    _prune_test_sessions()
    _test_sessions[test_id] = {
        "issuer_url": issuer_url,
        "client_id": body.client_id,
        "client_secret": body.client_secret,
        "redirect_uri": body.redirect_uri or _get_test_callback_url(request),
        "status": "initiated",
        "created_ts": time.monotonic(),
        "created_at": str(__import__("datetime").datetime.now()),
    }

    import urllib.parse

    redirect_url = (
        f"{auth_endpoint}?"
        f"response_type=code&"
        f"client_id={urllib.parse.quote(body.client_id or '')}&"
        f"redirect_uri={urllib.parse.quote(body.redirect_uri or _get_test_callback_url(request), safe='')}&"
        f"scope=openid profile email&"
        f"state={test_id}"
    )

    return {
        "test_id": test_id,
        "redirect_url": redirect_url,
        "status": "initiated",
    }


@SystemConfigRouter.get("/identity-providers/test-login/callback")
async def test_login_callback(
    code: str,
    state: str,
    request: Request,
    db: DbSession,
) -> dict:
    """OIDC callback for test login — exchanges code for tokens.

    Validates the authorization code against the configured provider's
    token endpoint and returns the decoded claims.
    """
    session = _test_sessions.get(state)
    if session is None:
        raise HTTPException(status_code=400, detail="Unknown or expired test session")

    issuer_url = session["issuer_url"]
    client_id = session["client_id"]
    client_secret = session.get("client_secret")
    redirect_uri = session.get("redirect_uri", _get_test_callback_url(request))

    # Fetch discovery to get token endpoint
    service = OIDCConfigService()
    result = await service.test_connection(issuer_url=issuer_url)
    discovery = result.get("discovery_doc", {})
    token_endpoint = discovery.get("token_endpoint", "")

    if not token_endpoint:
        raise HTTPException(status_code=400, detail="No token_endpoint in discovery document")

    # Exchange code for tokens
    import httpx
    from app.core.ssl_context import get_ssl_context

    try:
        async with httpx.AsyncClient(timeout=15.0, verify=get_ssl_context()) as http_client:
            resp = await http_client.post(
                token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id or "",
                    "client_secret": client_secret or "",
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            tokens = resp.json()
    except Exception as exc:
        _test_sessions[state]["status"] = "failed"
        _test_sessions[state]["error"] = str(exc)
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {exc}")

    # Decode ID token claims
    id_token = tokens.get("id_token", "")
    claims = {}
    if id_token:
        from jose import jwt as jwt_decode
        try:
            claims = jwt_decode.get_unverified_claims(id_token)
        except Exception:
            claims = {"error": "Could not decode ID token"}

    _test_sessions[state]["status"] = "completed"
    _test_sessions[state]["claims"] = claims

    return {
        "test_id": state,
        "status": "completed",
        "claims": claims,
        "token_response": {k: v for k, v in tokens.items() if k != "id_token"},
        "id_token_claims": claims,
    }


@SystemConfigRouter.get("/identity-providers/test-login/status/{test_id}")
async def test_login_status(
    test_id: str,
    request: Request,
    db: DbSession,
) -> dict:
    """Poll the status of a running test-login session.

    Returns a sanitized session view — secrets are never echoed back —
    and marks sessions abandoned past the TTL as failed so client-side
    polling always terminates.
    """
    session = _test_sessions.get(test_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Test session not found")

    _prune_test_sessions()

    created_at = session.get("created_ts", 0.0)
    if (
        session.get("status") not in ("completed", "failed")
        and time.monotonic() - created_at > _TEST_SESSION_TTL_SECONDS
    ):
        session["status"] = "failed"
        session["error"] = "Test session expired (no callback received)"

    # Sanitized view: never return stored secrets to the poller.
    return {
        "test_id": test_id,
        "status": session.get("status"),
        "error": session.get("error"),
        "claims": session.get("claims"),
        "created_at": session.get("created_at"),
        "issuer_url": session.get("issuer_url"),
    }


# ──────────────────────────────────────────────────────────────────────────────
# Super Admin Management (System Config)
# ──────────────────────────────────────────────────────────────────────────────


@SystemConfigRouter.get(
    "/super-admin/status", response_model=SuperAdminStatusResponse
)
async def get_super_admin_status(
    request: Request,
) -> SuperAdminStatusResponse:
    """Return the current super admin status (public endpoint).

    Reads from environment variables — no database involved.
    """
    from app.services.super_admin_auth_service import (
        is_env_controlled,
        super_admin_enabled,
        super_admin_username,
    )
    return SuperAdminStatusResponse(
        is_enabled=super_admin_enabled(),
        username=super_admin_username(),
        env_controlled=is_env_controlled(),
    )



# ──────────────────────────────────────────────────────────────────────────────
# Identity Provider CRUD (System Config)
# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

# In-memory test session store for OIDC test-login flow
_test_sessions: dict[str, dict] = {}

# Test sessions live 30 minutes; abandoned sessions are marked failed on
# the next status poll and pruned afterwards so the in-process store and
# the client-side polling loop always terminate.
_TEST_SESSION_TTL_SECONDS = 30 * 60


def _prune_test_sessions() -> None:
    """Drop finished/expired test sessions from the in-process store."""
    now = time.monotonic()
    expired = [
        test_id
        for test_id, session in _test_sessions.items()
        if now - session.get("created_ts", 0.0) > _TEST_SESSION_TTL_SECONDS
    ]
    for test_id in expired:
        _test_sessions.pop(test_id, None)


def _get_test_callback_url(request: Request) -> str:
    """Build the test-login callback URL for the current server."""
    base = str(request.base_url).rstrip("/")
    return f"{base}/api/v1/system/identity-providers/test-login/callback"


def _config_to_response(
    config, *, mask_secret: bool = False
) -> IdentityProviderConfigResponse:
    """Convert a model instance to a response schema.

    ``mask_secret`` is retained for call-site compatibility but is no longer
    meaningful: the response never carries the secret or its ciphertext, only
    the ``has_client_secret`` configured indicator (see
    :func:`app.core.api_masking.configured_indicator`).
    """
    from app.core.api_masking import configured_indicator

    return IdentityProviderConfigResponse(
        id=str(config.id),
        provider_scope=config.provider_scope,
        provider_type=config.provider_type,
        display_name=config.display_name,
        issuer_url=config.issuer_url,
        client_id=config.client_id,
        has_client_secret=configured_indicator(
            getattr(config, "encrypted_client_secret", None)
        ),
        public_client_id=getattr(config, "ui_client_id", None),
        scopes=config.scopes,
        claim_mappings=config.claim_mappings,
        is_enabled=config.is_enabled,
        default_tenant_role=getattr(config, "default_tenant_role", None),
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


def _require_auth(request: Request) -> None:
    """Raise 401 if the request is not authenticated."""
    identity = getattr(request.state, "identity", None)
    if identity is None:
        raise HTTPException(status_code=401, detail="Authentication required")


def _require_super_admin(request: Request) -> None:
    """Raise 401/403 if the request is not from a super admin."""
    identity = getattr(request.state, "identity", None)
    if identity is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not identity.get("is_super_admin"):
        raise HTTPException(status_code=403, detail="Super admin access required")


async def _reload_registry(db: AsyncSession, scope: str) -> None:
    """Trigger a hot-reload of the OIDC Provider Registry."""
    try:
        from app.main import _get_registry
        registry = _get_registry()
        await registry.reload_single(db, scope)
        logger.info("SystemConfig: hot-reloaded provider registry for scope=%s", scope)
    except Exception:
        logger.exception("SystemConfig: failed to hot-reload registry")
