"""TokenRefreshService — proactively refreshes stored agent OAuth access tokens.

Background behavior:
  - refresh_expiring_soon(db): queries all AgentIdentity records whose
    token_expires_at is within the next REFRESH_WINDOW_SECONDS and refreshes
    each one using the stored refresh token.
  - refresh_token(identity_id, db): refreshes a single identity's tokens.

Tokens are stored AES-256 encrypted; this service decrypts to call the IdP
and re-encrypts the returned token pair.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.core.ssl_context import get_ssl_context
from app.db.models.agent_security import TokenRefreshOutcome
from app.db.models.agents import AgentIdentity, AgentIdentityStatus, AgentTokenStatus

logger = logging.getLogger(__name__)

# How far in advance to refresh tokens (5 minutes)
REFRESH_WINDOW_SECONDS = 300


def _token_context(identity_id: uuid.UUID, tenant_id: uuid.UUID | None, column: str):
    """AAD context for an agent_identities token column bound to the row."""
    return build_secret_context("agent_identities", column, identity_id, tenant_id)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_refresh_token_expires_at(token_data: dict[str, Any]) -> datetime | None:
    """Derive the refresh token's own expiry from a provider token response.

    Returns ``None`` when the provider reports no (or a zero) ``refresh_expires_in``
    — "no known refresh expiry" — so an existing known expiry is never lost.
    """
    refresh_expires_in = token_data.get("refresh_expires_in")
    if not refresh_expires_in:
        return None
    try:
        seconds = int(refresh_expires_in)
    except (TypeError, ValueError):
        logger.warning(
            "Invalid refresh_expires_in in refresh response: %s", refresh_expires_in
        )
        return None
    if seconds <= 0:
        return None
    return _now_utc() + timedelta(seconds=seconds)


def _legacy_token_config() -> tuple[str, str, str | None]:
    """Legacy fallback using env vars / YAML settings (pre-DB-config era).

    Returns (token_url, client_id, client_secret).
    """
    settings = get_settings()
    url = settings.oidc_provider_url.rstrip("/")
    if "/realms/" in url:
        keycloak_base = url.split("/realms/")[0]
    else:
        keycloak_base = url

    realm = settings.agent_realm_name or "ai_agents"
    client_id = settings.jwt_audience or "parthenon-api"
    token_url = f"{keycloak_base}/realms/{realm}/protocol/openid-connect/token"
    return token_url, client_id, None


async def _fetch_agent_scope_config(db: AsyncSession, tenant_id: uuid.UUID | None):
    """Fetch at most one enabled agent-scope IdP config for a tenant slot."""
    from app.db.models.identity_provider_config import IdentityProviderConfig

    result = await db.execute(
        select(IdentityProviderConfig)
        .where(
            IdentityProviderConfig.provider_scope == "agent",
            IdentityProviderConfig.is_enabled == True,
            IdentityProviderConfig.tenant_id.is_(None)
            if tenant_id is None
            else IdentityProviderConfig.tenant_id == tenant_id,
        )
        .limit(1)
    )
    return result.scalars().first()


async def _resolve_agent_refresh_config(
    db: AsyncSession,
    tenant_id: uuid.UUID | None = None,
) -> tuple[str, str, str | None]:
    """Resolve (token_url, client_id, client_secret) for agent token refresh.

    Uses the DB IdentityProviderConfig for agent scope, resolved STRICTLY
    within the identity's own tenant (no cross-tenant fallback), falling
    back to legacy env-var / YAML settings only when the identity is not
    tenant-bound.
    """
    from app.db.models.identity_provider_config import IdentityProviderConfig

    if tenant_id is not None:
        config = await _fetch_agent_scope_config(db, tenant_id)
    else:
        own = await _fetch_agent_scope_config(db, None)
        if own is not None:
            config = own
        else:
            from app.db.models.tenant import Tenant

            root_result = await db.execute(
                select(Tenant.id).where(Tenant.is_system_tenant.is_(True)).limit(1)
            )
            root_tenant_id = root_result.scalars().first()
            config = (
                await _fetch_agent_scope_config(db, root_tenant_id)
                if root_tenant_id is not None
                else None
            )

    if config is not None:
        token_url = f"{config.issuer_url.rstrip('/')}/protocol/openid-connect/token"
        client_id = config.client_id
        client_secret: str | None = None
        if config.encrypted_client_secret:
            try:
                client_secret = await get_vault().decrypt_scoped(
                    config.encrypted_client_secret,
                    build_secret_context(
                        "identity_provider_configs",
                        "encrypted_client_secret",
                        config.id,
                        config.tenant_id,
                    ),
                    db,
                )
            except Exception:
                logger.warning("Failed to decrypt agent provider client_secret; proceeding without")
        return token_url, client_id, client_secret

    # Legacy (env / YAML) fallback only when the identity is not tenant-bound —
    # a bound tenant must never use another tenant's or a global config.
    if tenant_id is None:
        return _legacy_token_config()
    return None

class TokenRefreshError(Exception):
    """Raised when a token refresh call fails."""


class TokenRefreshService:
    """Background service for proactive agent OAuth token refresh.

    Intended to be called periodically (e.g., every 60 seconds) from a
    background task in the application startup lifecycle.
    """

    async def refresh_token(self, identity_id: uuid.UUID, db: AsyncSession) -> AgentIdentity:
        """Refresh the OAuth tokens for a single AgentIdentity.

        Reads the stored encrypted refresh token, calls the agent realm token
        endpoint, and updates the identity record with newly encrypted tokens.

        Args:
            identity_id: UUID of the AgentIdentity to refresh.
            db: Active async database session.

        Returns:
            Updated AgentIdentity with new token_expires_at.

        Raises:
            TokenRefreshError: If the identity has no refresh token, or if the
                IdP token endpoint returns an error.
        """
        identity = await db.get(AgentIdentity, identity_id)
        if identity is None:
            raise TokenRefreshError(f"AgentIdentity {identity_id} not found")

        if not identity.refresh_token:
            raise TokenRefreshError(
                f"AgentIdentity {identity_id} has no stored refresh token"
            )

        vault = get_vault()
        try:
            refresh_token_plain = await vault.decrypt_scoped(
                identity.refresh_token,
                _token_context(identity.id, identity.tenant_id, "refresh_token"),
                db,
            )
        except Exception as exc:
            raise TokenRefreshError(
                f"Failed to decrypt refresh token for identity {identity_id}: {exc}"
            ) from exc

        token_url, client_id, client_secret = await _resolve_agent_refresh_config(
            db, identity.tenant_id
        )

        token_data_payload: dict[str, str] = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token_plain,
        }
        if client_secret:
            token_data_payload["client_secret"] = client_secret

        async with httpx.AsyncClient(timeout=30.0, verify=get_ssl_context()) as http_client:
            response = await http_client.post(
                token_url,
                data=token_data_payload,
            )

        if response.status_code != 200:
            logger.error(
                "Token refresh failed for identity %s: HTTP %s — %s",
                identity_id,
                response.status_code,
                response.text[:200],
            )
            # Mark the identity as needing re-authorization
            identity.status = AgentIdentityStatus.suspended
            identity.token_status = AgentTokenStatus.refresh_failed
            # Persist the unrecoverable health state (lazy import avoids a cycle).
            from app.services.token_health import persist_identity_health_state

            persist_identity_health_state(
                identity, refresh_outcome=TokenRefreshOutcome.failure
            )
            await db.flush()
            raise TokenRefreshError(
                f"Token refresh failed (HTTP {response.status_code}): {response.text[:200]}"
            )

        token_data = response.json()
        new_access_token: str = token_data["access_token"]
        new_refresh_token: str | None = token_data.get("refresh_token")
        expires_in: int = int(token_data.get("expires_in", 300))
        refresh_token_expires_at = _parse_refresh_token_expires_at(token_data)

        identity.access_token = await vault.encrypt_scoped(
            new_access_token,
            _token_context(identity.id, identity.tenant_id, "access_token"),
            db,
        )
        if new_refresh_token:
            identity.refresh_token = await vault.encrypt_scoped(
                new_refresh_token,
                _token_context(identity.id, identity.tenant_id, "refresh_token"),
                db,
            )
        identity.token_expires_at = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() + expires_in, tz=timezone.utc
        )
        if refresh_token_expires_at is not None:
            identity.refresh_token_expires_at = refresh_token_expires_at
        identity.token_status = AgentTokenStatus.active
        identity.last_token_refresh_at = _now_utc()
        # Persist the health classification after the successful refresh.
        from app.services.token_health import persist_identity_health_state

        persist_identity_health_state(
            identity, refresh_outcome=TokenRefreshOutcome.success
        )

        await db.flush()
        await db.commit()  # Persist refreshed tokens — without this, changes are lost on session close
        await db.refresh(identity)
        logger.info(
            "Refreshed tokens for identity %s; new token_expires_at=%s",
            identity_id,
            identity.token_expires_at,
        )
        return identity

    async def refresh_expiring_soon(self, db: AsyncSession) -> int:
        """Refresh tokens for all identities expiring within REFRESH_WINDOW_SECONDS.

        Queries all AgentIdentity records with a refresh token whose access
        token is approaching expiry, and refreshes each one.

        Args:
            db: Active async database session.

        Returns:
            Number of identities successfully refreshed.
        """
        threshold = datetime.now(timezone.utc) + timedelta(seconds=REFRESH_WINDOW_SECONDS)

        result = await db.execute(
            select(AgentIdentity).where(
                AgentIdentity.refresh_token.is_not(None),
                AgentIdentity.token_expires_at.is_not(None),
                AgentIdentity.token_expires_at <= threshold,
                AgentIdentity.status == AgentIdentityStatus.active,
            )
        )
        identities = list(result.scalars().all())

        if not identities:
            return 0

        refreshed = 0
        for identity in identities:
            try:
                await self.refresh_token(identity.id, db)
                refreshed += 1
            except TokenRefreshError as exc:
                logger.warning(
                    "Failed to refresh tokens for identity %s: %s",
                    identity.id,
                    exc,
                )

        logger.info(
            "Token refresh sweep complete: %d/%d identities refreshed",
            refreshed,
            len(identities),
        )
        return refreshed
