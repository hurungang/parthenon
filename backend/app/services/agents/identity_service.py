"""AgentIdentity CRUD service — manages first-class OIDC agent identities.

OAuth flow:
  1. get_oauth_authorize_url(identity_id, redirect_uri) → authorization URL pointing at the
     configured agent realm.  The identity_id is encoded in the `state` parameter so the
     callback can locate the record.
  2. complete_oauth_flow(identity_id, code, redirect_uri) → exchanges the authorization code
     for an access + refresh token pair, AES-256 encrypts both, and persists them on the
     AgentIdentity record.  Sets status to `active`.
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.core.ssl_context import get_ssl_context
from app.db.models.agent_security import TokenRefreshOutcome
from app.db.tenant_scoping import scope_for_session
from app.db.models.agents import (
    AgentIdentity,
    AgentIdentityKind,
    AgentIdentityStatus,
    AgentIdentityType,
    AgentRole,
    AgentRoleIdentity,
    AgentTokenStatus,
    AgentType,
)

logger = logging.getLogger(__name__)


def _token_context(identity_id: uuid.UUID, tenant_id: uuid.UUID | None, column: str):
    """AAD context for an agent_identities token column bound to the row."""
    return build_secret_context("agent_identities", column, identity_id, tenant_id)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_refresh_token_expires_at(token_data: dict[str, Any]) -> datetime | None:
    """Derive the refresh token's own expiry from a provider token response.

    Returns ``None`` when the provider reports no (or a zero) ``refresh_expires_in``
    — "no known refresh expiry" — so callers leave an existing known expiry intact.
    """
    refresh_expires_in = token_data.get("refresh_expires_in")
    if not refresh_expires_in:
        return None
    try:
        seconds = int(refresh_expires_in)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid refresh_expires_in in token response: %s", refresh_expires_in
        )
        return None
    if seconds <= 0:
        return None
    return _now_utc() + timedelta(seconds=seconds)


def _mark_refresh_success(identity: AgentIdentity) -> None:
    """Flag a successful token issuance/refresh and persist the health state.

    ``persist_identity_health_state`` is imported lazily to avoid a module
    import cycle between the identity service and the token health service.
    """
    from app.services.token_health import persist_identity_health_state

    identity.token_status = AgentTokenStatus.active
    identity.last_token_refresh_at = _now_utc()
    persist_identity_health_state(identity, refresh_outcome=TokenRefreshOutcome.success)


@dataclass
class AgentOAuthConfig:
    """Resolved OAuth configuration for the agent identity provider."""

    issuer_url: str
    client_id: str
    # Derived fields for building auth/token URLs
    auth_endpoint: str
    token_endpoint: str


async def resolve_agent_provider_config(
    db: AsyncSession,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[Any]:
    """Resolve the enabled agent-scope IdentityProviderConfig for a tenant.

    Strict tenant containment (SaaS model): only the tenant's OWN
    ``(tenant_id, "agent")`` slot is used — never another tenant's, the
    root tenant's, or a shared config (the shared NULL-tenant slot is
    RETIRED).  Returns ``None`` when the tenant has no enabled agent
    provider (callers surface a config error).

    With ``tenant_id=None`` (tenancy-off/legacy path), the ROOT
    tenant's ``("agent",)`` slot is used — routed through the registry's
    explicit DEFAULT-provider lookup (tenancy off = root only; there is
    no hidden fallback).
    """
    from app.db.models.identity_provider_config import IdentityProviderConfig
    from app.db.models.tenant import Tenant

    async def _fetch(candidate_tenant: Optional[uuid.UUID]):
        result = await db.execute(
            select(IdentityProviderConfig)
            .where(
                IdentityProviderConfig.provider_scope == "agent",
                IdentityProviderConfig.is_enabled == True,
                IdentityProviderConfig.tenant_id == candidate_tenant,
            )
            .limit(1)
        )
        return result.scalars().first()

    # strict: only the tenant's own slot — no cross-tenant fallback
    if tenant_id is not None:
        return await _fetch(tenant_id)

    # tenancy-off / tenant-less path: the ROOT tenant's slot ONLY —
    # routed through the registry's explicit tenancy-off lookup when the
    # registry is live (single mechanism); direct root-row lookup as the
    # pre-initialization fallback.
    from app.main import _get_registry

    registry = _get_registry()
    if registry.initialized and not registry.multi_tenancy_enabled:
        return registry.get_default_provider("agent")
    root_result = await db.execute(
        select(Tenant.id).where(Tenant.is_system_tenant.is_(True)).limit(1)
    )
    root_tenant_id = root_result.scalars().first()
    if root_tenant_id is not None:
        return await _fetch(root_tenant_id)
    return None


async def _resolve_agent_oauth_config(
    db: AsyncSession,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[AgentOAuthConfig]:
    """Resolve the agent identity provider config from the database.

    Reads the agent ``IdentityProviderConfig`` for the given tenant (or the
    current tenant context when not provided): the tenant's OWN slot only,
    or the ROOT tenant's slot on the tenant-less (tenancy-off/legacy)
    path.  Resolves OIDC Discovery endpoints.  Falls back to the legacy
    env-var / YAML config if no DB config exists.
    """
    from app.core.tenant_context import get_current_tenant_context
    from app.services.oidc_config_service import OIDCConfigService

    if tenant_id is None:
        context = get_current_tenant_context()
        tenant_id = context.tenant_id if context is not None else None
    agent_config = await resolve_agent_provider_config(db, tenant_id)

    if agent_config is not None:
        # Resolve OIDC Discovery to get endpoints
        service = OIDCConfigService()
        try:
            discovery_result = await service.test_connection(
                issuer_url=agent_config.issuer_url,
            )
            discovery = discovery_result.get("discovery_doc", {})
            auth_ep = discovery.get("authorization_endpoint", "")
            token_ep = discovery.get("token_endpoint", "")
            if auth_ep and token_ep:
                return AgentOAuthConfig(
                    issuer_url=agent_config.issuer_url.rstrip("/"),
                    client_id=agent_config.client_id,
                    auth_endpoint=auth_ep,
                    token_endpoint=token_ep,
                )
        except Exception:
            logger.warning("Failed OIDC discovery for agent provider; falling back to legacy config")

    # Legacy (env / YAML) fallback only for tenant-unbound resolution —
    # a bound tenant must never use another tenant's or a global config.
    if tenant_id is None:
        return _legacy_agent_oauth_config()
    return None


def _legacy_agent_oauth_config() -> Optional[AgentOAuthConfig]:
    """Legacy fallback using env vars (pre-DB-config era)."""

    settings = get_settings()
    url = settings.oidc_provider_url.rstrip("/")
    if "/realms/" in url:
        keycloak_base = url.split("/realms/")[0]
    else:
        keycloak_base = url

    realm = settings.agent_realm_name or "ai_agents"
    client_id = settings.jwt_audience or "parthenon-api"

    return AgentOAuthConfig(
        issuer_url=f"{keycloak_base}/realms/{realm}",
        client_id=client_id,
        auth_endpoint=f"{keycloak_base}/realms/{realm}/protocol/openid-connect/auth",
        token_endpoint=f"{keycloak_base}/realms/{realm}/protocol/openid-connect/token",
    )


class AgentIdentityNotFoundError(Exception):
    """Raised when an AgentIdentity is not found."""


class AgentIdentityConflictError(Exception):
    """Raised when deletion is blocked by a referencing AgentType."""


class AgentOAuthError(Exception):
    """Raised when the OAuth authorization code exchange fails."""


class AgentIdentityKindError(Exception):
    """Raised when an operation is invalid for the identity's kind.

    Examples: writing provider realm fields to a ``built_in`` identity, or
    attempting a token refresh/re-auth for a ``built_in`` identity (which
    never carries credentials).  Mapped to HTTP 400 — a clear, kind-specific
    refusal rather than a provider error.
    """


class AgentIdentityService:
    """
    Provides async CRUD operations for AgentIdentity.

    delete_identity enforces referential integrity: it rejects the delete
    if any AgentType still references the identity.

    OAuth methods:
        get_oauth_authorize_url — generate IdP redirect URL for agent sign-in.
        complete_oauth_flow — exchange authorization code for encrypted token pair.
    """

    async def create_identity(
        self,
        name: str,
        realm_name: str,
        realm_username: str,
        status: AgentIdentityStatus,
        db: AsyncSession,
        identity_type: AgentIdentityType = AgentIdentityType.realm_user,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentIdentity:
        """Create a new AgentIdentity placeholder record.

        Tokens are not set at creation time — they are obtained via the
        OAuth authorize → callback flow. Tenant-owned when a tenant context is
        resolved.
        """
        identity = AgentIdentity(
            name=name,
            tenant_id=tenant_id,
            identity_type=identity_type,
            realm_name=realm_name,
            realm_username=realm_username,
            status=status,
        )
        db.add(identity)
        await db.flush()
        await db.refresh(identity)
        logger.info("Created AgentIdentity %s (%s)", identity.id, name)
        return identity

    async def create_builtin_identity(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        name: str,
    ) -> AgentIdentity:
        """Create a token-free, provider-free ``built_in`` agent identity.

        Scoped to the resolved tenant and enforcing per-tenant name
        uniqueness. No token, realm or credential attribute is written — the
        discriminator (``identity_kind``) is the only new signal. ``identity_type``
        is NOT NULL and unchanged by this change, so the record stores the
        existing default (``realm_user``) purely to satisfy the column; it is
        not meaningful for a built-in identity and no product surface reads it.
        """
        await self._ensure_tenant_name_available(db, tenant_id, name)

        identity = AgentIdentity(
            name=name,
            tenant_id=tenant_id,
            identity_kind=AgentIdentityKind.built_in,
            # NOT NULL column satisficer only — not meaningful for built_in.
            identity_type=AgentIdentityType.realm_user,
            status=AgentIdentityStatus.active,
        )
        db.add(identity)
        await db.flush()
        await db.refresh(identity)
        logger.info("Created built-in AgentIdentity %s (%s)", identity.id, name)
        return identity

    async def _ensure_tenant_name_available(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        name: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        """Refuse a name already used by another identity in the same tenant."""
        stmt = select(AgentIdentity.id).where(AgentIdentity.name == name)
        if tenant_id is None:
            stmt = stmt.where(AgentIdentity.tenant_id.is_(None))
        else:
            stmt = stmt.where(AgentIdentity.tenant_id == tenant_id)
        if exclude_id is not None:
            stmt = stmt.where(AgentIdentity.id != exclude_id)
        existing = (await db.execute(stmt.limit(1))).scalars().first()
        if existing is not None:
            raise AgentIdentityConflictError(
                f"An agent identity named '{name}' already exists in this tenant. "
                "Choose a different name."
            )

    async def list_identities(
        self,
        db: AsyncSession,
        limit: int = 1000,
        offset: int = 0,
        tenant_id: uuid.UUID | None = None,
    ) -> list[AgentIdentity]:
        """Return AgentIdentity records ordered by name, scoped to a tenant."""
        stmt = select(AgentIdentity).order_by(AgentIdentity.name)
        if tenant_id is not None:
            stmt = stmt.where(AgentIdentity.tenant_id == tenant_id)
        result = await db.execute(stmt.offset(offset).limit(limit))
        return list(result.scalars().all())

    async def get_identity(
        self,
        identity_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentIdentity:
        """Fetch a single AgentIdentity by ID, scoped to a tenant."""
        stmt = select(AgentIdentity).where(AgentIdentity.id == identity_id)
        if tenant_id is not None:
            stmt = stmt.where(AgentIdentity.tenant_id == tenant_id)
        identity = (await db.execute(stmt)).scalar_one_or_none()
        if not identity:
            raise AgentIdentityNotFoundError(f"AgentIdentity {identity_id} not found")
        return identity

    async def update_identity(
        self,
        identity_id: uuid.UUID,
        name: str | None,
        realm_name: str | None,
        realm_username: str | None,
        status: AgentIdentityStatus | None,
        db: AsyncSession,
        identity_kind: AgentIdentityKind | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentIdentity:
        """Update fields on an AgentIdentity. None values are left unchanged.

        Kind-aware: ``identity_kind`` is immutable, and realm fields are
        refused (never silently dropped) for a ``built_in`` identity because
        it carries no provider realm.
        """
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)
        is_builtin = identity.identity_kind == AgentIdentityKind.built_in

        if identity_kind is not None and identity_kind != identity.identity_kind:
            raise AgentIdentityKindError(
                "identity_kind cannot be changed after creation."
            )

        if is_builtin and (realm_name is not None or realm_username is not None):
            raise AgentIdentityKindError(
                "realm_name and realm_username cannot be set on a built-in agent "
                "identity; built-in identities hold no provider realm."
            )

        if name is not None:
            if is_builtin and name != identity.name:
                await self._ensure_tenant_name_available(
                    db, identity.tenant_id, name, exclude_id=identity.id
                )
            identity.name = name
        if realm_name is not None:
            identity.realm_name = realm_name
        if realm_username is not None:
            identity.realm_username = realm_username
        if status is not None:
            identity.status = status

        await db.flush()
        await db.refresh(identity)
        logger.info("Updated AgentIdentity %s", identity_id)
        return identity

    async def retire_identity(
        self,
        identity_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentIdentity:
        """Move an identity to ``deprovisioned`` (idempotent).

        Keeper semantics: the row, its role assignments and every
        ``AgentType.identity_id`` reference stay intact — only ``status``
        changes, so execution and audit history keep a resolvable reference.
        Retiring never releases the built-in quota slot (the live count spans
        all statuses); only deletion does.
        """
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)
        if identity.status != AgentIdentityStatus.deprovisioned:
            identity.status = AgentIdentityStatus.deprovisioned
            await db.flush()
            await db.refresh(identity)
            logger.info("Retired AgentIdentity %s (status=deprovisioned)", identity_id)
        return identity

    async def delete_identity(
        self,
        identity_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> None:
        """Delete an AgentIdentity. Fails if any AgentType references it.

        This is the single deletion path for both kinds. Deleting a built-in
        identity releases its quota slot (the count is derived live, so no
        counter maintenance) and frees its name for reuse; retiring it first
        is not required.
        """
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)

        if identity.identity_kind == AgentIdentityKind.built_in:
            # Name every referencing agent type so the operator knows exactly
            # what must be re-pointed before the delete can succeed.
            ref_result = await db.execute(
                select(AgentType).where(AgentType.identity_id == identity_id)
            )
            referencing_types = list(ref_result.scalars().all())
            if referencing_types:
                names = ", ".join(f"'{t.name}'" for t in referencing_types)
                primary = referencing_types[0]
                error_msg = (
                    f"Built-in agent identity '{identity.name}' is still referenced "
                    f"by agent type(s): {names}. Re-point those agent types to a "
                    f"different identity before deleting."
                )
                logger.error("Delete blocked: %s", error_msg)
                raise AgentIdentityConflictError(
                    f"agent_type_id:{primary.id}|agent_type_name:{primary.name}|{error_msg}"
                )
        else:
            # Provider-backed path — unchanged single-reference guard/message.
            ref_check = await db.execute(
                select(AgentType).where(AgentType.identity_id == identity_id).limit(1)
            )
            referencing_type = ref_check.scalar_one_or_none()
            if referencing_type is not None:
                error_msg = (
                    f"AgentIdentity {identity_id} (name: {identity.name}) is referenced by "
                    f"AgentType '{referencing_type.name}' (ID: {referencing_type.id}). "
                    f"Please unassign this identity from the agent type before deleting."
                )
                logger.error(
                    "Delete blocked: %s",
                    error_msg,
                )
                # Return structured error with agent_type_id and agent_type_name for frontend linking
                raise AgentIdentityConflictError(
                    f"agent_type_id:{referencing_type.id}|agent_type_name:{referencing_type.name}|{error_msg}"
                )

        await db.delete(identity)
        await db.flush()
        logger.info("Deleted AgentIdentity %s (name: %s)", identity_id, identity.name)

    # ── OAuth Flow ────────────────────────────────────────────────────────────

    async def get_oauth_authorize_url(self, state: str, redirect_uri: str) -> str:
        """Generate the OAuth authorization URL using the DB-stored agent provider config.

        Reads the agent ``IdentityProviderConfig`` from the database (with
        fallback to legacy env/YAML config for backward compatibility).

        Args:
            state: State value to pass to callback (UUID or "new").
            redirect_uri: Callback URL registered with the OIDC client.

        Returns:
            Full authorization URL to redirect the administrator's browser to.
        """
        from app.db.session import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            oauth_config = await _resolve_agent_oauth_config(db)

        if oauth_config is None:
            raise AgentOAuthError("No agent identity provider configured. Configure one in System Config.")

        params = {
            "client_id": oauth_config.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email offline_access",
            "state": state,
            "prompt": "login",
        }
        auth_url = (
            f"{oauth_config.auth_endpoint}"
            f"?{urllib.parse.urlencode(params)}"
        )
        logger.info(
            "Generated OAuth authorize URL with state=%s issuer=%s (prompt=login)",
            state, oauth_config.issuer_url,
        )
        return auth_url

    async def complete_oauth_flow(
        self,
        identity_id: uuid.UUID,
        code: str,
        redirect_uri: str,
        db: AsyncSession,
    ) -> AgentIdentity:
        """Exchange an authorization code for tokens and persist them encrypted.

        Calls the agent realm token endpoint, stores AES-256 encrypted access
        and refresh tokens on the AgentIdentity record, and sets status to `active`.

        Args:
            identity_id: UUID of the AgentIdentity being authorized.
            code: Authorization code from the IdP redirect.
            redirect_uri: Must exactly match the redirect_uri used in the authorize step.
            db: Active async database session.

        Returns:
            Updated AgentIdentity with token_expires_at populated.

        Raises:
            AgentIdentityNotFoundError: If identity_id does not exist.
            AgentOAuthError: If the token exchange request fails.
        """
        identity = await self.get_identity(identity_id, db)

        oauth_config = await _resolve_agent_oauth_config(db, identity.tenant_id)
        if oauth_config is None:
            raise AgentOAuthError("No agent identity provider configured")

        token_data: dict
        async with httpx.AsyncClient(timeout=30.0, verify=get_ssl_context()) as http_client:
            response = await http_client.post(
                oauth_config.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "client_id": oauth_config.client_id,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )

        if response.status_code != 200:
            logger.error(
                "Token exchange failed for identity %s: HTTP %s — %s",
                identity_id,
                response.status_code,
                response.text[:200],
            )
            raise AgentOAuthError(
                f"Token exchange failed (HTTP {response.status_code}): {response.text[:200]}"
            )

        token_data = response.json()
        vault = get_vault()
        access_token_plain: str = token_data["access_token"]
        refresh_token_plain: str | None = token_data.get("refresh_token")
        expires_in: int = int(token_data.get("expires_in", 300))
        refresh_token_expires_at = _parse_refresh_token_expires_at(token_data)

        identity.access_token = await vault.encrypt_scoped(
            access_token_plain,
            _token_context(identity.id, identity.tenant_id, "access_token"),
            db,
        )
        if refresh_token_plain:
            identity.refresh_token = await vault.encrypt_scoped(
                refresh_token_plain,
                _token_context(identity.id, identity.tenant_id, "refresh_token"),
                db,
            )
        identity.token_expires_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + expires_in, tz=timezone.utc
        )
        identity.status = AgentIdentityStatus.active
        if refresh_token_expires_at is not None:
            identity.refresh_token_expires_at = refresh_token_expires_at
        _mark_refresh_success(identity)

        await db.flush()
        await db.refresh(identity)
        logger.info(
            "OAuth flow completed for identity %s; token_expires_at=%s",
            identity_id,
            identity.token_expires_at,
        )
        return identity

    async def create_identity_from_oauth(
        self,
        code: str,
        redirect_uri: str,
        db: AsyncSession,
    ) -> AgentIdentity:
        """Auto-create AgentIdentity after successful OAuth sign-in.

        Exchanges the authorization code for tokens, decodes the access token
        to extract the username and realm, then creates or updates an AgentIdentity
        record for that realm_username.

        Args:
            code: Authorization code from the IdP redirect.
            redirect_uri: Must exactly match the redirect_uri used in the authorize step.
            db: Active async database session.

        Returns:
            Created or updated AgentIdentity with encrypted tokens.

        Raises:
            AgentOAuthError: If the token exchange or userinfo request fails.
        """
        oauth_config = await _resolve_agent_oauth_config(db)
        if oauth_config is None:
            raise AgentOAuthError("No agent identity provider configured")

        # Exchange code for tokens
        token_data: dict
        async with httpx.AsyncClient(timeout=30.0, verify=get_ssl_context()) as http_client:
            response = await http_client.post(
                oauth_config.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "client_id": oauth_config.client_id,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )

        if response.status_code != 200:
            logger.error(
                "Token exchange failed for new identity: HTTP %s — %s",
                response.status_code,
                response.text[:200],
            )
            raise AgentOAuthError(
                f"Token exchange failed (HTTP {response.status_code}): {response.text[:200]}"
            )

        token_data = response.json()
        access_token_plain: str = token_data["access_token"]
        refresh_token_plain: str | None = token_data.get("refresh_token")
        expires_in: int = int(token_data.get("expires_in", 300))
        refresh_token_expires_at = _parse_refresh_token_expires_at(token_data)

        # Extract realm from issuer URL (format: http://host:port/realms/{realm_name})
        realm_parts = oauth_config.issuer_url.split("/realms/")
        realm = realm_parts[-1] if len(realm_parts) > 1 else "ai_agents"

        # Decode access token to extract username (JWT claims: preferred_username)
        # Keycloak JWTs have 3 parts: header.payload.signature
        try:
            payload_b64 = access_token_plain.split(".")[1]
            # Add padding if needed
            padding = 4 - (len(payload_b64) % 4)
            if padding != 4:
                payload_b64 += "=" * padding
            import base64
            payload_json = base64.urlsafe_b64decode(payload_b64)
            claims = json.loads(payload_json)
            realm_username = claims.get("preferred_username") or claims.get("sub")
            if not realm_username:
                raise AgentOAuthError("Access token missing preferred_username and sub claims")
        except (IndexError, ValueError, KeyError) as exc:
            logger.error("Failed to decode access token: %s", exc)
            raise AgentOAuthError(f"Failed to decode access token: {exc}")

        # Check if identity already exists for this realm_username
        stmt = select(AgentIdentity).where(
            AgentIdentity.realm_name == realm,
            AgentIdentity.realm_username == realm_username,
        )
        result = await db.execute(stmt)
        identity = result.scalar_one_or_none()

        vault = get_vault()
        token_expires_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + expires_in, tz=timezone.utc
        )
        # New rows inherit the session's tenant (mirrors the before-flush
        # tenant stamping) so their tokens are bound to the owning scope.
        session_tenant_id = scope_for_session(db)

        if identity:
            # Update existing identity's tokens
            identity.access_token = await vault.encrypt_scoped(
                access_token_plain,
                _token_context(identity.id, identity.tenant_id, "access_token"),
                db,
            )
            if refresh_token_plain:
                identity.refresh_token = await vault.encrypt_scoped(
                    refresh_token_plain,
                    _token_context(
                        identity.id, identity.tenant_id, "refresh_token"
                    ),
                    db,
                )
            identity.token_expires_at = token_expires_at
            identity.status = AgentIdentityStatus.active
            if refresh_token_expires_at is not None:
                identity.refresh_token_expires_at = refresh_token_expires_at
            _mark_refresh_success(identity)
            await db.flush()
            await db.refresh(identity)
            logger.info(
                "Updated existing AgentIdentity %s for %s@%s",
                identity.id,
                realm_username,
                realm,
            )
        else:
            # Create new identity
            identity_id = uuid.uuid4()
            identity = AgentIdentity(
                id=identity_id,
                tenant_id=session_tenant_id,
                name=f"{realm_username}@{realm}",
                identity_type=AgentIdentityType.realm_user,
                realm_name=realm,
                realm_username=realm_username,
                status=AgentIdentityStatus.active,
                access_token=await vault.encrypt_scoped(
                    access_token_plain,
                    _token_context(identity_id, session_tenant_id, "access_token"),
                    db,
                ),
                refresh_token=(
                    await vault.encrypt_scoped(
                        refresh_token_plain,
                        _token_context(
                            identity_id, session_tenant_id, "refresh_token"
                        ),
                        db,
                    )
                    if refresh_token_plain
                    else None
                ),
                token_expires_at=token_expires_at,
                refresh_token_expires_at=refresh_token_expires_at,
            )
            _mark_refresh_success(identity)
            db.add(identity)
            await db.flush()
            await db.refresh(identity)
            logger.info(
                "Created new AgentIdentity %s for %s@%s",
                identity.id,
                realm_username,
                realm,
            )

        return identity

    # ── Role Assignment Methods ────────────────────────────────────────────────

    async def assign_roles(
        self,
        identity_id: uuid.UUID,
        role_ids: list[uuid.UUID],
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> None:
        """Bulk-assign roles to an identity. Skips duplicates."""
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)

        for role_id in role_ids:
            existing = await db.execute(
                select(AgentRoleIdentity).where(
                    AgentRoleIdentity.role_id == role_id,
                    AgentRoleIdentity.identity_id == identity_id,
                )
            )
            if existing.scalar_one_or_none() is None:
                db.add(AgentRoleIdentity(role_id=role_id, identity_id=identity_id))

        await db.flush()
        logger.info("Assigned %d role(s) to identity %s", len(role_ids), identity_id)

    async def remove_role(
        self,
        identity_id: uuid.UUID,
        role_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> None:
        """Remove a specific role assignment from an identity."""
        await self.get_identity(identity_id, db, tenant_id=tenant_id)

        result = await db.execute(
            select(AgentRoleIdentity).where(
                AgentRoleIdentity.role_id == role_id,
                AgentRoleIdentity.identity_id == identity_id,
            )
        )
        row = result.scalar_one_or_none()
        if row is not None:
            await db.delete(row)
            await db.flush()
        logger.info("Removed role %s from identity %s", role_id, identity_id)

    async def list_roles(
        self,
        identity_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> list[AgentRole]:
        """List all AgentRole records assigned to an identity."""
        await self.get_identity(identity_id, db, tenant_id=tenant_id)

        result = await db.execute(
            select(AgentRole)
            .options(
                selectinload(AgentRole.sop_assignments),
                selectinload(AgentRole.skill_assignments),
            )
            .join(AgentRoleIdentity, AgentRoleIdentity.role_id == AgentRole.id)
            .where(AgentRoleIdentity.identity_id == identity_id)
            .order_by(AgentRole.name)
        )
        return list(result.scalars().all())

    # ── Token Refresh Methods ──────────────────────────────────────────────────

    async def refresh_token(
        self,
        identity_id: uuid.UUID,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentIdentity:
        """Refresh the access token using the stored refresh token.

        Decrypts the stored refresh token, calls the IdP token endpoint with
        grant_type=refresh_token, re-encrypts the new token pair, and persists.

        Raises:
            AgentIdentityNotFoundError: If identity not found.
            AgentOAuthError: If refresh token is missing or the request fails.
        """
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)

        if identity.identity_kind == AgentIdentityKind.built_in:
            raise AgentIdentityKindError(
                f"Identity {identity_id} is a built-in agent identity and holds no "
                "tokens; token refresh does not apply."
            )

        vault = get_vault()
        if not identity.refresh_token:
            raise AgentOAuthError(
                f"Identity {identity_id} has no refresh token stored — re-authentication required"
            )

        refresh_token_plain = await vault.decrypt_scoped(
            identity.refresh_token,
            _token_context(identity.id, identity.tenant_id, "refresh_token"),
            db,
        )
        oauth_config = await _resolve_agent_oauth_config(db, identity.tenant_id)
        if oauth_config is None:
            raise AgentOAuthError("No agent identity provider configured")

        async with httpx.AsyncClient(timeout=30.0, verify=get_ssl_context()) as http_client:
            response = await http_client.post(
                oauth_config.token_endpoint,
                data={
                    "grant_type": "refresh_token",
                    "client_id": oauth_config.client_id,
                    "refresh_token": refresh_token_plain,
                },
            )

        if response.status_code != 200:
            logger.error(
                "Token refresh failed for identity %s: HTTP %s — %s",
                identity_id,
                response.status_code,
                response.text[:200],
            )
            # Clear the refresh token so the UI will switch to re-auth button
            identity.refresh_token = None
            identity.status = AgentIdentityStatus.suspended
            identity.token_status = AgentTokenStatus.refresh_failed
            # Persist the unrecoverable health state (lazy import avoids a cycle).
            from app.services.token_health import persist_identity_health_state

            persist_identity_health_state(
                identity, refresh_outcome=TokenRefreshOutcome.failure
            )
            await db.flush()
            await db.commit()
            await db.refresh(identity)
            raise AgentOAuthError(
                f"Token refresh failed (HTTP {response.status_code}): {response.text[:200]}"
            )

        token_data = response.json()
        access_token_plain: str = token_data["access_token"]
        new_refresh_token_plain: str | None = token_data.get("refresh_token")
        expires_in: int = int(token_data.get("expires_in", 300))
        refresh_token_expires_at = _parse_refresh_token_expires_at(token_data)

        logger.info(
            "Token refresh response for identity %s: has_new_refresh_token=%s",
            identity_id,
            new_refresh_token_plain is not None,
        )

        identity.access_token = await vault.encrypt_scoped(
            access_token_plain,
            _token_context(identity.id, identity.tenant_id, "access_token"),
            db,
        )
        if new_refresh_token_plain:
            encrypted_new_refresh = await vault.encrypt_scoped(
                new_refresh_token_plain,
                _token_context(identity.id, identity.tenant_id, "refresh_token"),
                db,
            )
            identity.refresh_token = encrypted_new_refresh
            # Also update encrypted_refresh_token to keep both fields in sync
            # (auto-refresh in runtime_executor checks this field first). The
            # secondary column is bound to its own AAD column.
            identity.encrypted_refresh_token = await vault.encrypt_scoped(
                new_refresh_token_plain,
                _token_context(
                    identity.id, identity.tenant_id, "encrypted_refresh_token"
                ),
                db,
            )
            logger.debug(
                "Updated both refresh_token and encrypted_refresh_token for identity %s",
                identity_id,
            )
        else:
            logger.warning(
                "Keycloak did not return a new refresh_token for identity %s - "
                "old refresh_token will remain (may be invalid for next auto-refresh)",
                identity_id,
            )
        identity.token_expires_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + expires_in, tz=timezone.utc
        )
        identity.status = AgentIdentityStatus.active
        if refresh_token_expires_at is not None:
            identity.refresh_token_expires_at = refresh_token_expires_at
        _mark_refresh_success(identity)

        await db.flush()
        await db.commit()
        await db.refresh(identity)
        logger.info(
            "Token refreshed for identity %s; new token_expires_at=%s",
            identity_id,
            identity.token_expires_at,
        )
        return identity

    async def get_reauth_url(
        self,
        identity_id: uuid.UUID,
        request: Request,
        db: AsyncSession,
        tenant_id: uuid.UUID | None = None,
    ) -> str:
        """Generate an OAuth re-authentication URL for an identity.

        Uses the same authorize URL flow as initial authentication, embedding
        the identity_id in the state parameter so the callback can locate the record.

        Returns:
            Full authorization URL for the admin's browser redirect.
        """
        identity = await self.get_identity(identity_id, db, tenant_id=tenant_id)

        if identity.identity_kind == AgentIdentityKind.built_in:
            raise AgentIdentityKindError(
                f"Identity {identity_id} is a built-in agent identity and holds no "
                "credentials; re-authentication does not apply."
            )

        # Build redirect_uri pointing at the frontend callback page
        # Extract origin from request headers (for dev/prod flexibility)
        origin = request.headers.get("origin")
        if not origin:
            # Fallback: extract from referer if origin not present
            referer = request.headers.get("referer", "")
            if referer:
                from urllib.parse import urlparse
                parsed = urlparse(referer)
                origin = f"{parsed.scheme}://{parsed.netloc}"
        if not origin or not origin.startswith("http"):
            origin = "http://localhost:5173"  # Default to Vite dev server

        # Redirect URI must point to the frontend OAuth callback page, not the API endpoint
        redirect_uri = f"{origin}/agents/identities/oauth/callback"

        state = str(identity_id)
        return await self.get_oauth_authorize_url(state=state, redirect_uri=redirect_uri)

