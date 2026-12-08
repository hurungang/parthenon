"""Tests for the MCP OAuth secret helpers (Phase 2.5 / 3.2 / 3.3).

Covers the rollout-tolerant read paths and the move-and-clear of plaintext
OAuth client secrets out of the JSON blobs, against the real SQLite test
schema:

* session credentials round-trip as tenant-bound envelopes AND legacy
  single-key ciphertext stays readable;
* a legacy ``oauth_metadata["client_secret"]`` is read, upgraded to the
  protected column, and stripped from the blob in one call;
* a protected session secret wins over a stale metadata value;
* server OAuth secrets are protected on write and still readable from a
  legacy ``oauth_config`` blob (read-only fallback).
"""
from __future__ import annotations

import uuid

import pytest

from app.core.credential_vault import get_vault
from app.core.secret_envelope import EnvelopeCipher
from app.db.models.mcp_hub import McpServer, McpSession, McpSessionAuthType
from app.db.models.tenant import Tenant
from app.services.mcp.oauth_secret import (
    decrypt_session_credentials,
    encrypt_session_credentials,
    protect_server_oauth_client_secret,
    protect_session_oauth_client_secret,
    resolve_server_oauth_client_secret,
    resolve_session_oauth_client_secret,
    strip_client_secret,
)

SENTINEL = "sk-sentinel-oauth-client-secret-42"


def _tenant() -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    return Tenant(
        id=uuid.uuid4(), name=f"Secret tenant {suffix}", slug=f"secret-{suffix}"
    )


def _server(tenant_id: uuid.UUID | None, oauth_config=None) -> McpServer:
    return McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name="Secret Server",
        slug=f"secret-{uuid.uuid4().hex[:8]}",
        base_url="http://mcp.example.test",
        oauth_config=oauth_config,
    )


def _session(server: McpServer, **overrides) -> McpSession:
    values = {
        "id": uuid.uuid4(),
        "server_id": server.id,
        "name": f"session-{uuid.uuid4().hex[:6]}",
        "auth_type": McpSessionAuthType.oauth2,
        "encrypted_credentials": None,
        "encrypted_oauth_client_secret": None,
        "oauth_metadata": None,
    }
    values.update(overrides)
    return McpSession(**values)


# ---------------------------------------------------------------------------
# mcp_sessions.encrypted_credentials
# ---------------------------------------------------------------------------


class TestSessionCredentials:
    async def test_roundtrip_is_a_tenant_bound_envelope(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id)
        session_obj = _session(server)
        db_session.add_all([tenant, server, session_obj])
        await db_session.flush()

        payload = '{"api_key": "sentinel-api-key"}'
        session_obj.encrypted_credentials = await encrypt_session_credentials(
            session_obj.id, payload, server.tenant_id, db_session
        )

        assert session_obj.encrypted_credentials.startswith("phnv1$")
        assert "sentinel-api-key" not in session_obj.encrypted_credentials
        assert (
            await decrypt_session_credentials(
                session_obj.id,
                session_obj.encrypted_credentials,
                server.tenant_id,
                db_session,
            )
            == payload
        )

    async def test_legacy_single_key_ciphertext_still_decrypts(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id)
        session_obj = _session(server)
        db_session.add_all([tenant, server, session_obj])
        await db_session.flush()

        payload = '{"api_key": "legacy-api-key"}'
        legacy = get_vault().encrypt(payload)  # transitional unscoped format
        assert not EnvelopeCipher.is_envelope(legacy)

        session_obj.encrypted_credentials = legacy
        assert (
            await decrypt_session_credentials(
                session_obj.id, legacy, server.tenant_id, db_session
            )
            == payload
        )


# ---------------------------------------------------------------------------
# mcp_sessions.encrypted_oauth_client_secret
# ---------------------------------------------------------------------------


class TestSessionOauthClientSecret:
    async def test_legacy_metadata_secret_is_moved_and_cleared(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id)
        session_obj = _session(
            server,
            oauth_metadata={
                "token_url": "https://auth.example.test/token",
                "client_id": "client-1",
                "client_secret": SENTINEL,
            },
        )
        db_session.add_all([tenant, server, session_obj])
        await db_session.flush()

        resolved = await resolve_session_oauth_client_secret(
            session_obj, db_session, upgrade_legacy=True
        )

        assert resolved == SENTINEL
        # Protected column holds an envelope; the blob no longer carries it.
        assert session_obj.encrypted_oauth_client_secret.startswith("phnv1$")
        assert SENTINEL not in session_obj.encrypted_oauth_client_secret
        assert "client_secret" not in session_obj.oauth_metadata
        assert session_obj.oauth_metadata == {
            "token_url": "https://auth.example.test/token",
            "client_id": "client-1",
        }

        # A second read is stable and now served from the protected column.
        assert (
            await resolve_session_oauth_client_secret(session_obj, db_session)
            == SENTINEL
        )

    async def test_read_without_upgrade_leaves_legacy_blob_untouched(
        self, db_session
    ):
        tenant = _tenant()
        server = _server(tenant.id)
        session_obj = _session(
            server, oauth_metadata={"token_url": "t", "client_id": "c", "client_secret": SENTINEL}
        )
        db_session.add_all([tenant, server, session_obj])
        await db_session.flush()

        assert (
            await resolve_session_oauth_client_secret(session_obj, db_session)
            == SENTINEL
        )
        assert session_obj.encrypted_oauth_client_secret is None
        assert session_obj.oauth_metadata["client_secret"] == SENTINEL

    async def test_protected_secret_wins_over_metadata(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id)
        session_obj = _session(
            server, oauth_metadata={"token_url": "t", "client_id": "c", "client_secret": "stale"}
        )
        session_obj.encrypted_oauth_client_secret = (
            await protect_session_oauth_client_secret(
                session_obj.id, "fresh-secret", server.tenant_id, db_session
            )
        )
        db_session.add_all([tenant, server, session_obj])
        await db_session.flush()

        assert (
            await resolve_session_oauth_client_secret(session_obj, db_session)
            == "fresh-secret"
        )


# ---------------------------------------------------------------------------
# mcp_servers.encrypted_oauth_client_secret
# ---------------------------------------------------------------------------


class TestServerOauthClientSecret:
    async def test_protect_and_resolve_roundtrip(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id, oauth_config={"client_id": "c"})
        db_session.add_all([tenant, server])
        await db_session.flush()

        server.encrypted_oauth_client_secret = (
            await protect_server_oauth_client_secret(server, SENTINEL, db_session)
        )

        assert server.encrypted_oauth_client_secret.startswith("phnv1$")
        assert SENTINEL not in server.encrypted_oauth_client_secret
        assert await resolve_server_oauth_client_secret(server, db_session) == SENTINEL

    async def test_legacy_blob_secret_is_read_only_fallback(self, db_session):
        tenant = _tenant()
        server = _server(tenant.id, oauth_config={"client_id": "c", "client_secret": SENTINEL})
        db_session.add_all([tenant, server])
        await db_session.flush()

        assert await resolve_server_oauth_client_secret(server, db_session) == SENTINEL
        # A read never rewrites the server row (upgrade happens on the next write).
        assert server.encrypted_oauth_client_secret is None
        assert server.oauth_config["client_secret"] == SENTINEL

    async def test_platform_scope_when_server_has_no_tenant(self, db_session):
        server = _server(None, oauth_config={"client_id": "c"})
        db_session.add(server)
        await db_session.flush()

        server.encrypted_oauth_client_secret = (
            await protect_server_oauth_client_secret(server, SENTINEL, db_session)
        )
        assert await resolve_server_oauth_client_secret(server, db_session) == SENTINEL

    def test_strip_client_secret(self):
        assert strip_client_secret(
            {"client_id": "c", "client_secret": "s"}
        ) == {"client_id": "c"}
        assert strip_client_secret({"client_secret": "s"}) is None
        assert strip_client_secret(None) is None
