"""Service-layer helpers for MCP session credentials and OAuth client secrets.

Control Center only: this module imports the credential-vault façade and is
never reachable from Agent Runtime or Communication Hub.

Rollout tolerance (Phase 2.5)
-----------------------------
Every historical row shape must load without error:

* a legacy plaintext ``client_secret`` inside ``McpServer.oauth_config`` or
  ``McpSession.oauth_metadata``;
* a legacy single-key vault value in ``encrypted_credentials`` (no envelope,
  no AAD);
* a new tenant-bound ``phnv1`` envelope.

The schema is never consulted for the shape — these helpers inspect the
stored value and route it through the façade, which decrypts legacy
single-key ciphertext and verifies envelope AAD. Secret reads never log the
value and never return it to an API caller.

Tenant scope
------------
MCP sessions carry no ``tenant_id``; their protection scope is the owning
:class:`~app.db.models.mcp_hub.McpServer`'s tenant (``None`` = the platform
scope, only when the server truly has no tenant). Server-level OAuth secrets
are bound to the server's own tenant.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secret_envelope import SecretContext
from app.db.models.mcp_hub import McpServer, McpSession

logger = logging.getLogger(__name__)

#: AAD location keys (must match ``app.core.secret_registry``).
SESSION_CREDENTIALS_TABLE = "mcp_sessions"
SESSION_CREDENTIALS_COLUMN = "encrypted_credentials"
SESSION_OAUTH_SECRET_COLUMN = "encrypted_oauth_client_secret"
SERVER_OAUTH_SECRET_TABLE = "mcp_servers"
SERVER_OAUTH_SECRET_COLUMN = "encrypted_oauth_client_secret"

#: The JSON-blob key the confidential client secret used to live under.
LEGACY_CLIENT_SECRET_KEY = "client_secret"


def _get_vault() -> Any:
    """Resolve the singleton vault lazily (keeps the import path patchable)."""
    from app.core.credential_vault import get_vault

    return get_vault()


def _as_tenant_uuid(value: Any) -> uuid.UUID | None:
    """Normalize an owning-record tenant value to ``uuid.UUID`` or ``None``.

    ``None`` is the platform scope and is only used when the owning server
    genuinely has no tenant. A non-UUID value (a test double or a
    mis-populated legacy attribute) cannot identify a tenant, so it resolves
    to the platform scope rather than inventing one.
    """
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str) and value:
        try:
            return uuid.UUID(value)
        except ValueError:
            return None
    return None


def server_tenant_id(server: McpServer | None) -> uuid.UUID | None:
    """The protection scope of a server's secrets (``None`` = platform)."""
    if server is None:
        return None
    return _as_tenant_uuid(getattr(server, "tenant_id", None))


def strip_client_secret(config: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a copy of an OAuth blob without the confidential secret key.

    ``None``/empty blobs stay ``None`` so non-secret shapes are unchanged.
    """
    if not isinstance(config, Mapping):
        return None
    cleaned = {
        key: value
        for key, value in config.items()
        if key != LEGACY_CLIENT_SECRET_KEY
    }
    return cleaned or None


def _session_context(
    record_id: str | uuid.UUID,
    tenant_id: uuid.UUID | None,
    column: str,
) -> SecretContext:
    return SecretContext(
        tenant_id=_as_tenant_uuid(tenant_id),
        table=SESSION_CREDENTIALS_TABLE,
        column=column,
        record_id=str(record_id),
    )


def _server_context(
    record_id: str | uuid.UUID, tenant_id: uuid.UUID | None
) -> SecretContext:
    return SecretContext(
        tenant_id=_as_tenant_uuid(tenant_id),
        table=SERVER_OAUTH_SECRET_TABLE,
        column=SERVER_OAUTH_SECRET_COLUMN,
        record_id=str(record_id),
    )


async def resolve_session_tenant_id(
    session: McpSession, db: AsyncSession
) -> uuid.UUID | None:
    """Resolve a session's protection scope from its owning server.

    Queries only the tenant column; the row is looked up through the normal
    (tenant-scoped) session so a foreign server can never be consulted.
    """
    server_id = getattr(session, "server_id", None)
    if not isinstance(server_id, uuid.UUID):
        return None
    tenant_id = (
        await db.execute(
            select(McpServer.tenant_id).where(McpServer.id == server_id)
        )
    ).scalar_one_or_none()
    return _as_tenant_uuid(tenant_id)


# ---------------------------------------------------------------------------
# mcp_sessions.encrypted_credentials
# ---------------------------------------------------------------------------


async def encrypt_session_credentials(
    record_id: str | uuid.UUID,
    plaintext: str,
    tenant_id: uuid.UUID | None,
    db: AsyncSession,
) -> str:
    """Encrypt a session credential payload bound to the session row."""
    return await _get_vault().encrypt_scoped(
        plaintext,
        _session_context(record_id, tenant_id, SESSION_CREDENTIALS_COLUMN),
        db,
    )


async def decrypt_session_credentials(
    record_id: str | uuid.UUID,
    value: str,
    tenant_id: uuid.UUID | None,
    db: AsyncSession,
) -> str:
    """Decrypt a session credential payload (envelope or legacy ciphertext)."""
    return await _get_vault().decrypt_scoped(
        value,
        _session_context(record_id, tenant_id, SESSION_CREDENTIALS_COLUMN),
        db,
    )


# ---------------------------------------------------------------------------
# mcp_sessions.encrypted_oauth_client_secret
# ---------------------------------------------------------------------------


async def protect_session_oauth_client_secret(
    record_id: str | uuid.UUID,
    secret: str,
    tenant_id: uuid.UUID | None,
    db: AsyncSession,
) -> str:
    """Encrypt a session's confidential OAuth client secret."""
    return await _get_vault().encrypt_scoped(
        secret,
        _session_context(record_id, tenant_id, SESSION_OAUTH_SECRET_COLUMN),
        db,
    )


async def resolve_session_oauth_client_secret(
    session: McpSession,
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID | None = None,
    upgrade_legacy: bool = False,
) -> str | None:
    """Read a session's OAuth client secret, tolerating both row shapes.

    Prefers the protected column. Falls back to a plaintext
    ``oauth_metadata["client_secret"]`` written before this change; with
    ``upgrade_legacy=True`` that legacy value is written to the protected
    column and removed from the metadata blob in the caller's transaction.
    """
    protected = getattr(session, "encrypted_oauth_client_secret", None)
    if protected:
        resolved_tenant = (
            tenant_id
            if tenant_id is not None
            else await resolve_session_tenant_id(session, db)
        )
        return await _get_vault().decrypt_scoped(
            protected,
            _session_context(
                session.id, resolved_tenant, SESSION_OAUTH_SECRET_COLUMN
            ),
            db,
        )

    metadata = getattr(session, "oauth_metadata", None)
    legacy = (
        metadata.get(LEGACY_CLIENT_SECRET_KEY)
        if isinstance(metadata, Mapping)
        else None
    )
    if not legacy:
        return None

    if upgrade_legacy:
        resolved_tenant = (
            tenant_id
            if tenant_id is not None
            else await resolve_session_tenant_id(session, db)
        )
        session.encrypted_oauth_client_secret = (
            await protect_session_oauth_client_secret(
                session.id, legacy, resolved_tenant, db
            )
        )
        session.oauth_metadata = strip_client_secret(metadata)
        logger.info(
            "Upgraded legacy plaintext OAuth client secret for session %s",
            session.id,
        )
    return legacy


# ---------------------------------------------------------------------------
# mcp_servers.encrypted_oauth_client_secret
# ---------------------------------------------------------------------------


async def protect_server_oauth_client_secret(
    server: McpServer,
    secret: str,
    db: AsyncSession,
) -> str:
    """Encrypt a server's confidential OAuth client secret on its own row."""
    return await _get_vault().encrypt_scoped(
        secret,
        _server_context(server.id, server_tenant_id(server)),
        db,
    )


async def resolve_server_oauth_client_secret(
    server: McpServer,
    db: AsyncSession,
) -> str | None:
    """Read a server's OAuth client secret, tolerating both row shapes.

    Read-only legacy fallback: pre-change rows still carry the secret in
    ``oauth_config`` until the row is next written (Phase 4 backfill converts
    the remaining rows).
    """
    protected = getattr(server, "encrypted_oauth_client_secret", None)
    if protected:
        return await _get_vault().decrypt_scoped(
            protected,
            _server_context(server.id, server_tenant_id(server)),
            db,
        )

    config = getattr(server, "oauth_config", None)
    if isinstance(config, Mapping):
        legacy = config.get(LEGACY_CLIENT_SECRET_KEY)
        if legacy:
            return legacy
    return None
