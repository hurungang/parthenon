"""Token Refresh Service — automatic OAuth token lifecycle management for agent identities.

This service integrates with permission resolution to transparently refresh expired tokens
before they are returned for tool execution.  All refresh attempts are logged to the
``token_refresh_logs`` audit table.

Key behavior:
- Checks token expiration before every permission resolution
- Refreshes via OAuth provider refresh_token grant
- Exponential backoff: 1s, 5s, 15s (max 3 attempts)
- Respects HTTP 429 rate limit responses from OAuth provider
- Sets ``token_status=refresh_failed`` on the AgentIdentity when max retries are exceeded
- Logs every attempt with outcome, retry number, and error message
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.credential_vault import get_vault
from app.core.log_redaction import redact_text
from app.core.secret_registry import build_secret_context
from app.core.ssl_context import get_ssl_context
from app.db.models.agent_security import TokenRefreshLog, TokenRefreshOutcome
from app.db.models.agents import AgentIdentity, AgentTokenStatus

logger = logging.getLogger(__name__)

# Token is considered "expiring soon" if it expires within this window
_EXPIRY_WINDOW_SECONDS = 300  # 5 minutes

# Exponential back-off delays between retry attempts (seconds)
_RETRY_DELAYS = [1, 5, 15]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


#: AAD helpers for the three protected agent_identities token columns.
AGENT_IDENTITIES_TABLE = "agent_identities"
ACCESS_TOKEN_COLUMN = "access_token"
REFRESH_TOKEN_COLUMN = "refresh_token"
ENCRYPTED_REFRESH_TOKEN_COLUMN = "encrypted_refresh_token"


def _token_context(identity_id: uuid.UUID, tenant_id: uuid.UUID | None, column: str):
    """AAD context for an agent identity token column bound to the row."""
    return build_secret_context(AGENT_IDENTITIES_TABLE, column, identity_id, tenant_id)


# ── Exceptions ────────────────────────────────────────────────────────────────


class TokenRefreshError(Exception):
    """Raised when token refresh ultimately fails after all retries."""

    def __init__(self, message: str, is_rate_limited: bool = False) -> None:
        super().__init__(message)
        self.is_rate_limited = is_rate_limited


# ── Result type ───────────────────────────────────────────────────────────────


class TokenRefreshResult(NamedTuple):
    """Result of a token refresh operation."""

    access_token: str
    expires_at: datetime


# ── Internal helpers ──────────────────────────────────────────────────────────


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


# ── Core functions ────────────────────────────────────────────────────────────


async def check_token_expiration(identity_id: uuid.UUID, db: AsyncSession) -> bool:
    """Return True if the identity token is expired or expires within 5 minutes.

    Args:
        identity_id: UUID of the AgentIdentity to check.
        db: Active async database session.

    Returns:
        True if token needs refresh, False if token is still valid.
    """
    identity = await db.get(AgentIdentity, identity_id)
    if identity is None:
        return True  # Non-existent identity is treated as needing refresh

    expires_at = identity.token_expires_at
    if expires_at is None:
        return True  # No expiry recorded → treat as expired

    threshold = _now_utc() + timedelta(seconds=_EXPIRY_WINDOW_SECONDS)
    return expires_at <= threshold


async def refresh_oauth_token(
    identity_id: uuid.UUID,
    db: AsyncSession,
) -> TokenRefreshResult:
    """Refresh OAuth tokens for an agent identity using the stored refresh token.

    Calls the OAuth provider token endpoint with ``grant_type=refresh_token``.
    Implements exponential backoff with up to 3 attempts.

    On success: updates access_token, expires_at, last_token_refresh_at, token_status=active.
    On failure: sets token_status=refresh_failed and raises TokenRefreshError.

    All attempts are logged in the ``token_refresh_logs`` table.

    Args:
        identity_id: UUID of the AgentIdentity to refresh.
        db: Active async database session.

    Returns:
        TokenRefreshResult with the new access token and expiration timestamp.

    Raises:
        TokenRefreshError: If refresh fails after all retry attempts.
    """
    identity = await db.get(AgentIdentity, identity_id)
    if identity is None:
        raise TokenRefreshError(f"AgentIdentity {identity_id} not found")

    # Prefer the dedicated encrypted_refresh_token field; fall back to legacy refresh_token
    if identity.encrypted_refresh_token:
        encrypted_rt = identity.encrypted_refresh_token
        rt_column = ENCRYPTED_REFRESH_TOKEN_COLUMN
    elif identity.refresh_token:
        encrypted_rt = identity.refresh_token
        rt_column = REFRESH_TOKEN_COLUMN
    else:
        raise TokenRefreshError(
            f"AgentIdentity {identity_id} has no stored refresh token"
        )

    logger.debug(
        "Auto-refresh for identity %s: using encrypted_refresh_token=%s, refresh_token=%s",
        identity_id,
        identity.encrypted_refresh_token is not None,
        identity.refresh_token is not None,
    )

    vault = get_vault()
    try:
        refresh_token_plain = await vault.decrypt_scoped(
            encrypted_rt,
            _token_context(identity.id, identity.tenant_id, rt_column),
            db,
        )
    except Exception as exc:
        raise TokenRefreshError(
            f"Failed to decrypt refresh token for identity {identity_id}: {exc}"
        ) from exc

    token_url, client_id, client_secret = await _resolve_agent_refresh_config(
        db, identity.tenant_id
    )

    last_error: str = "unknown"
    is_rate_limited = False

    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            token_data_payload: dict[str, str] = {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": refresh_token_plain,
            }
            if client_secret:
                token_data_payload["client_secret"] = client_secret

            async with httpx.AsyncClient(
                timeout=30.0, verify=get_ssl_context()
            ) as http_client:
                response = await http_client.post(
                    token_url,
                    data=token_data_payload,
                )

            if response.status_code == 429:
                # Rate limited — log and back off
                retry_after = int(response.headers.get("Retry-After", delay * 3))
                last_error = f"rate_limited (Retry-After: {retry_after}s)"
                is_rate_limited = True
                next_retry = _now_utc() + timedelta(seconds=retry_after)
                await _log_refresh(
                    identity_id,
                    TokenRefreshOutcome.rate_limited,
                    attempt,
                    last_error,
                    next_retry,
                    db,
                )
                if attempt < len(_RETRY_DELAYS):
                    await asyncio.sleep(retry_after)
                continue

            if response.status_code != 200:
                last_error = (
                    f"HTTP {response.status_code}: "
                    f"{redact_text(response.text[:200])}"
                )
                outcome = TokenRefreshOutcome.failure
                next_retry = (
                    _now_utc() + timedelta(seconds=_RETRY_DELAYS[attempt - 1])
                    if attempt < len(_RETRY_DELAYS)
                    else None
                )
                await _log_refresh(
                    identity_id, outcome, attempt, last_error, next_retry, db
                )
                if attempt < len(_RETRY_DELAYS):
                    await asyncio.sleep(_RETRY_DELAYS[attempt - 1])
                continue

            # Success
            token_data = response.json()
            new_access_token: str = token_data["access_token"]
            new_refresh_token: str | None = token_data.get("refresh_token")
            expires_in: int = int(token_data.get("expires_in", 300))
            new_expires_at = _now_utc() + timedelta(seconds=expires_in)

            # Capture the refresh token's own expiry when the provider
            # reports it (token-expiry-alerting health tracking).
            new_refresh_expires_at: datetime | None = None
            refresh_expires_in = token_data.get("refresh_expires_in")
            if refresh_expires_in:
                try:
                    new_refresh_expires_at = _now_utc() + timedelta(
                        seconds=int(refresh_expires_in)
                    )
                except (ValueError, TypeError):
                    logger.warning(
                        "Invalid refresh_expires_in in refresh response: %s",
                        refresh_expires_in,
                    )

            await store_refreshed_token(
                identity_id, new_access_token, new_expires_at,
                new_refresh_token, db,
                refresh_token_expires_at=new_refresh_expires_at,
            )
            await _log_refresh(identity_id, TokenRefreshOutcome.success, attempt, None, None, db)

            logger.info(
                "Refreshed tokens for identity %s on attempt %d; expires=%s",
                identity_id,
                attempt,
                new_expires_at,
            )
            return TokenRefreshResult(access_token=new_access_token, expires_at=new_expires_at)

        except httpx.RequestError as exc:
            last_error = f"Network error: {exc}"
            next_retry = (
                _now_utc() + timedelta(seconds=_RETRY_DELAYS[attempt - 1])
                if attempt < len(_RETRY_DELAYS)
                else None
            )
            await _log_refresh(
                identity_id, TokenRefreshOutcome.failure, attempt, last_error, next_retry, db
            )
            if attempt < len(_RETRY_DELAYS):
                await asyncio.sleep(_RETRY_DELAYS[attempt - 1])

    # All attempts failed — mark identity token_status and token health
    identity = await db.get(AgentIdentity, identity_id)
    if identity is not None:
        from app.services.token_health import persist_identity_health_state

        identity.token_status = AgentTokenStatus.refresh_failed
        persist_identity_health_state(
            identity, refresh_outcome=TokenRefreshOutcome.failure
        )
        await db.flush()

    logger.error(
        "Token refresh failed for identity %s after %d attempts: %s",
        identity_id,
        len(_RETRY_DELAYS),
        last_error,
    )
    raise TokenRefreshError(last_error, is_rate_limited=is_rate_limited)


async def store_refreshed_token(
    identity_id: uuid.UUID,
    access_token: str,
    expires_at: datetime,
    new_refresh_token: str | None,
    db: AsyncSession,
    refresh_token_expires_at: datetime | None = None,
) -> None:
    """Persist refreshed tokens to the agent_identity record.

    Encrypts the access token and optionally the new refresh token before storage.
    Also persists the token-health fields (``token_health_state``,
    ``last_token_refresh_outcome``) and optionally captures the refresh
    token's expiry (``refresh_token_expires_at``) for health tracking.

    Args:
        identity_id: UUID of the AgentIdentity.
        access_token: Plain-text new access token.
        expires_at: New expiration timestamp.
        new_refresh_token: New refresh token (if provider issued one).
        db: Active async database session.
        refresh_token_expires_at: Expiry of the refresh token itself, when
            the provider reports it (token-expiry-alerting).
    """
    identity = await db.get(AgentIdentity, identity_id)
    if identity is None:
        return

    vault = get_vault()
    identity.access_token = await vault.encrypt_scoped(
        access_token,
        _token_context(identity.id, identity.tenant_id, ACCESS_TOKEN_COLUMN),
        db,
    )
    identity.token_expires_at = expires_at
    identity.last_token_refresh_at = _now_utc()
    identity.token_status = AgentTokenStatus.active
    if refresh_token_expires_at is not None:
        identity.refresh_token_expires_at = refresh_token_expires_at

    # Token-expiry-alerting: persist the health classification after the
    # successful refresh (clears expired/expiring states automatically).
    from app.services.token_health import persist_identity_health_state

    persist_identity_health_state(identity, refresh_outcome=TokenRefreshOutcome.success)

    if new_refresh_token:
        identity.refresh_token = await vault.encrypt_scoped(
            new_refresh_token,
            _token_context(identity.id, identity.tenant_id, REFRESH_TOKEN_COLUMN),
            db,
        )
        identity.encrypted_refresh_token = await vault.encrypt_scoped(
            new_refresh_token,
            _token_context(
                identity.id, identity.tenant_id, ENCRYPTED_REFRESH_TOKEN_COLUMN
            ),
            db,
        )

    await db.flush()


async def _log_refresh(
    identity_id: uuid.UUID,
    outcome: TokenRefreshOutcome,
    retry_attempt: int,
    error_message: str | None,
    next_retry_at: datetime | None,
    db: AsyncSession,
) -> None:
    """Insert a token refresh audit log entry."""
    entry = TokenRefreshLog(
        agent_identity_id=identity_id,
        attempted_at=_now_utc(),
        outcome=outcome,
        error_message=error_message,
        retry_attempt=retry_attempt,
        next_retry_at=next_retry_at,
    )
    db.add(entry)
    await db.flush()


async def log_refresh_attempt(
    identity_id: uuid.UUID,
    outcome: TokenRefreshOutcome,
    error: str | None,
    db: AsyncSession,
    retry_attempt: int = 1,
) -> None:
    """Public wrapper for logging a single refresh attempt."""
    await _log_refresh(identity_id, outcome, retry_attempt, error, None, db)


# ── Main Service Class ────────────────────────────────────────────────────────


class TokenRefreshServiceV2:
    """Security-segregation token refresh service with full audit logging.

    Named V2 to distinguish from the background-sweep TokenRefreshService in
    ``app.services.agents.token_refresh_service``.  This service is called
    inline during permission resolution for on-demand token refresh.
    """

    async def check_expiration(
        self, identity_id: uuid.UUID, db: AsyncSession
    ) -> bool:
        return await check_token_expiration(identity_id, db)

    async def refresh(
        self, identity_id: uuid.UUID, db: AsyncSession
    ) -> TokenRefreshResult:
        return await refresh_oauth_token(identity_id, db)

    async def store_tokens(
        self,
        identity_id: uuid.UUID,
        access_token: str,
        expires_at: datetime,
        refresh_token: str | None,
        db: AsyncSession,
    ) -> None:
        await store_refreshed_token(identity_id, access_token, expires_at, refresh_token, db)

    async def log_attempt(
        self,
        identity_id: uuid.UUID,
        outcome: TokenRefreshOutcome,
        error: str | None,
        db: AsyncSession,
        retry_attempt: int = 1,
    ) -> None:
        await log_refresh_attempt(identity_id, outcome, error, db, retry_attempt)
