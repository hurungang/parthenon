"""Real-PostgreSQL proof that adopted secret sites store envelopes, not plaintext.

Phase 8.2: for every adopted write path a uniquely identifiable sentinel secret
is written through the real service entry point, then the underlying column is
queried **directly through SQL** and asserted to be a ``phnv1`` envelope that
contains no sentinel and no legacy base64 blob shape.

The suite follows the ``backend/tests/db`` conventions: it runs against the
migration-applied PostgreSQL database only (skipped automatically when
PostgreSQL is not listening; see ``tests/conftest.py``
``_DB_DEPENDENT_FILES``). It never asserts on service return values for the
protection property — the raw column is the source of truth.

Every scenario runs inside one uncommitted transaction that is rolled back at
teardown, so the shared development database is left untouched (no committed
tenant, key, or configuration rows to clean up).

Sites covered:
* model provider API key (``model_configs.encrypted_api_key``)
* decision provider API key (``system_one_provider_configs.encrypted_api_key``)
* identity-provider client secret (``identity_provider_configs.encrypted_client_secret``)
* agent identity access / refresh / secondary refresh token
* MCP session credentials (``mcp_sessions.encrypted_credentials``)
* MCP session + server OAuth client secrets
* notification channel property (``channel_properties.encrypted_value``)
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.core.secret_envelope import EnvelopeCipher  # noqa: E402
from app.db.models.agents import (  # noqa: E402
    AgentIdentity,
    AgentIdentityType,
    ModelProvider,
)
from app.db.models.mcp_hub import (  # noqa: E402
    McpServer,
    McpSession,
    McpSessionAuthType,
)
from app.db.models.system_one_provider_config import (  # noqa: E402
    SystemOneProviderType,
)
from app.db.models.tenant import Tenant  # noqa: E402


@pytest.fixture(scope="module")
def real_db_url():
    """The migration-applied development database."""
    url = os.environ.get("DATABASE_URL", "")
    if "parthenon_test" in url or not url:
        url = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon"
    if "postgresql://" in url and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif "postgresql+psycopg2://" in url:
        url = url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    return url


@pytest_asyncio.fixture
async def db(real_db_url):
    """Per-test engine+session (asyncpg connections are loop-bound).

    The whole test runs in one transaction which is always rolled back, so no
    committed row survives the run. The process-wide vault caches unwrapped
    data keys per scope; drop them so keys created by earlier SQLite tests in
    the same process can never be reused against this database.
    """
    from app.core.credential_vault import get_vault

    vault = get_vault()
    vault._key_store.invalidate_all()  # noqa: SLF001 — test isolation only
    engine = create_async_engine(real_db_url)
    SessionLocal = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        try:
            yield session
        finally:
            await session.rollback()
    await engine.dispose()
    vault._key_store.invalidate_all()  # noqa: SLF001 — test isolation only


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sentinel(label: str) -> str:
    return f"sec-test-{label}-{uuid.uuid4().hex}"


async def _raw(db: AsyncSession, sql: str, **params) -> object:
    result = await db.execute(text(sql), params)
    row = result.first()
    return row[0] if row else None


async def _create_tenant(db: AsyncSession, label: str) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Secret DB {label} {uuid.uuid4().hex[:6]}",
        slug=f"secret-db-{label}-{uuid.uuid4().hex[:8]}",
        is_system_tenant=False,
    )
    db.add(tenant)
    await db.flush()
    return tenant


def _assert_envelope_without(raw: object, sentinel: str) -> None:
    assert isinstance(raw, str) and raw, "protected column must be populated"
    assert EnvelopeCipher.is_envelope(raw), "stored value must be a phnv1 envelope"
    assert sentinel not in raw, "stored value must not contain the plaintext sentinel"
    # It parses structurally (a real envelope, not a look-alike prefix).
    EnvelopeCipher.parse(raw)


# ---------------------------------------------------------------------------
# Model provider — model_configs.encrypted_api_key
# ---------------------------------------------------------------------------


class TestModelProviderNoPlaintext:
    async def test_create_stores_envelope(self, db: AsyncSession):
        from app.services.agents.model_config_service import ModelConfigService

        tenant = await _create_tenant(db, "model")
        sentinel = _sentinel("model-key")
        config = await ModelConfigService().create_model_config(
            display_name=f"secret-model-{uuid.uuid4().hex[:8]}",
            provider_type=ModelProvider.openai,
            api_base_url=None,
            api_key=sentinel,
            enabled_models=[],
            db=db,
            tenant_id=tenant.id,
        )

        raw = await _raw(
            db,
            "SELECT encrypted_api_key FROM model_configs WHERE id = :id",
            id=config.id,
        )
        _assert_envelope_without(raw, sentinel)
        assert raw != sentinel


# ---------------------------------------------------------------------------
# Decision provider — system_one_provider_configs.encrypted_api_key
# ---------------------------------------------------------------------------


class TestDecisionProviderNoPlaintext:
    async def test_create_stores_envelope(self, db: AsyncSession):
        from app.schemas.system_one import SystemOneProviderCreate
        from app.services.system_one.provider_config_service import (
            SystemOneProviderConfigService,
        )

        tenant = await _create_tenant(db, "decision")
        sentinel = _sentinel("decision-key")
        config = await SystemOneProviderConfigService().create(
            db,
            SystemOneProviderCreate(
                provider_type=SystemOneProviderType.typesafe,
                display_name=f"secret-decision-{uuid.uuid4().hex[:8]}",
                api_key=sentinel,
                enabled_models=["jev-latest"],
            ),
            tenant_id=tenant.id,
        )

        raw = await _raw(
            db,
            "SELECT encrypted_api_key FROM system_one_provider_configs "
            "WHERE id = :id",
            id=config.id,
        )
        _assert_envelope_without(raw, sentinel)


# ---------------------------------------------------------------------------
# Identity provider — identity_provider_configs.encrypted_client_secret
# ---------------------------------------------------------------------------


class TestIdentityProviderNoPlaintext:
    async def test_create_stores_envelope(self, db: AsyncSession, monkeypatch):
        from app.services import oidc_config_service
        from app.services.oidc_config_service import OIDCConfigService

        async def _skip_discovery(issuer_url: str) -> dict:
            # HTTP boundary only: discovery is not the property under test.
            return {}

        async def _tenancy_on(_db) -> bool:
            return True

        async def _no_setup_state(*args, **kwargs) -> None:
            return None

        monkeypatch.setattr(
            oidc_config_service, "_validate_oidc_discovery", _skip_discovery
        )
        monkeypatch.setattr(oidc_config_service, "_multi_tenancy_on", _tenancy_on)
        monkeypatch.setattr(
            oidc_config_service, "_update_setup_state", _no_setup_state
        )

        tenant = await _create_tenant(db, "idp")
        sentinel = _sentinel("idp-secret")
        config = await OIDCConfigService().create_provider(
            db,
            provider_scope="user",
            provider_type="oidc_generic",
            display_name=f"secret-idp-{uuid.uuid4().hex[:8]}",
            issuer_url="https://idp.example.test",
            client_id="secret-idp-client",
            client_secret=sentinel,
            public_client_id="secret-idp-public",
            tenant_id=tenant.id,
        )

        raw = await _raw(
            db,
            "SELECT encrypted_client_secret FROM identity_provider_configs "
            "WHERE id = :id",
            id=config.id,
        )
        _assert_envelope_without(raw, sentinel)


# ---------------------------------------------------------------------------
# Agent identity — agent_identities token columns
# ---------------------------------------------------------------------------


class TestAgentIdentityNoPlaintext:
    async def test_refresh_stores_envelopes_in_place(self, db: AsyncSession):
        from app.services.token_refresh import store_refreshed_token

        tenant = await _create_tenant(db, "identity")
        access_sentinel = _sentinel("access-token")
        refresh_sentinel = _sentinel("refresh-token")
        identity = AgentIdentity(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            name=f"secret-identity-{uuid.uuid4().hex[:8]}",
            identity_type=AgentIdentityType.realm_user,
            realm_name="ai_agents",
            realm_username=f"secret-user-{uuid.uuid4().hex[:8]}",
        )
        db.add(identity)
        await db.flush()

        await store_refreshed_token(
            identity.id,
            access_sentinel,
            datetime.now(timezone.utc) + timedelta(hours=1),
            refresh_sentinel,
            db,
        )
        await db.flush()

        row = (
            await db.execute(
                text(
                    "SELECT access_token, refresh_token, encrypted_refresh_token "
                    "FROM agent_identities WHERE id = :id"
                ),
                {"id": identity.id},
            )
        ).first()
        assert row is not None
        access_raw, refresh_raw, secondary_raw = row
        _assert_envelope_without(access_raw, access_sentinel)
        _assert_envelope_without(refresh_raw, refresh_sentinel)
        _assert_envelope_without(secondary_raw, refresh_sentinel)


# ---------------------------------------------------------------------------
# MCP session credentials + OAuth client secrets
# ---------------------------------------------------------------------------


async def _mcp_server_and_session(
    db: AsyncSession, tenant_id: uuid.UUID
) -> tuple[McpServer, McpSession]:
    server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"secret-server-{uuid.uuid4().hex[:8]}",
        slug=f"secret-server-{uuid.uuid4().hex[:8]}",
        base_url="https://mcp.example.test",
    )
    session = McpSession(
        id=uuid.uuid4(),
        server_id=server.id,
        name=f"secret-session-{uuid.uuid4().hex[:8]}",
        auth_type=McpSessionAuthType.oauth2,
    )
    db.add_all([server, session])
    await db.flush()
    return server, session


class TestMcpSessionNoPlaintext:
    async def test_session_credentials_store_envelope(self, db: AsyncSession):
        from app.services.mcp.oauth_secret import encrypt_session_credentials

        tenant = await _create_tenant(db, "mcp-session")
        sentinel = _sentinel("session-credentials")
        _server, session = await _mcp_server_and_session(db, tenant.id)

        session.encrypted_credentials = await encrypt_session_credentials(
            session.id,
            f'{{"api_key": "{sentinel}"}}',
            tenant.id,
            db,
        )
        await db.flush()

        raw = await _raw(
            db,
            "SELECT encrypted_credentials FROM mcp_sessions WHERE id = :id",
            id=session.id,
        )
        _assert_envelope_without(raw, sentinel)


class TestMcpOauthSecretsNoPlaintext:
    async def test_server_and_session_oauth_secrets_store_envelopes(
        self, db: AsyncSession
    ):
        from app.services.mcp.oauth_secret import (
            protect_server_oauth_client_secret,
            protect_session_oauth_client_secret,
        )

        tenant = await _create_tenant(db, "mcp-oauth")
        server_sentinel = _sentinel("server-oauth-secret")
        session_sentinel = _sentinel("session-oauth-secret")
        server, session = await _mcp_server_and_session(db, tenant.id)

        server.encrypted_oauth_client_secret = (
            await protect_server_oauth_client_secret(server, server_sentinel, db)
        )
        session.encrypted_oauth_client_secret = (
            await protect_session_oauth_client_secret(
                session.id, session_sentinel, tenant.id, db
            )
        )
        await db.flush()

        server_raw = await _raw(
            db,
            "SELECT encrypted_oauth_client_secret FROM mcp_servers "
            "WHERE id = :id",
            id=server.id,
        )
        session_raw = await _raw(
            db,
            "SELECT encrypted_oauth_client_secret FROM mcp_sessions "
            "WHERE id = :id",
            id=session.id,
        )
        _assert_envelope_without(server_raw, server_sentinel)
        _assert_envelope_without(session_raw, session_sentinel)


# ---------------------------------------------------------------------------
# Notification channel property — channel_properties.encrypted_value
# ---------------------------------------------------------------------------


class TestNotificationPropertyNoPlaintext:
    async def test_create_channel_stores_envelopes(self, db: AsyncSession):
        from app.api.v1.notifications import create_channel
        from app.db.tenant_scoping import (
            apply_tenant_scope,
            register_tenant_scope_listener,
        )
        from app.schemas.notifications import NotificationChannelCreate

        tenant = await _create_tenant(db, "notify")
        # The request path stamps the channel/property tenant through the
        # scoped session; replicate that here so the adopted write path runs
        # exactly as it does in a request.
        register_tenant_scope_listener()
        apply_tenant_scope(db, tenant.id)

        secret_sentinel = _sentinel("smtp-password")
        value_sentinel = _sentinel("smtp-host")
        created = await create_channel(
            body=NotificationChannelCreate(
                name=f"secret-channel-{uuid.uuid4().hex[:8]}",
                channel_type="SMTP",
                properties=[
                    {"key": "smtp_host", "value": value_sentinel, "is_secret": False},
                    {
                        "key": "smtp_password",
                        "value": secret_sentinel,
                        "is_secret": True,
                    },
                ],
            ),
            db=db,
            _=None,
        )
        channel_id = uuid.UUID(created["id"])

        rows = (
            await db.execute(
                text(
                    "SELECT key, encrypted_value FROM channel_properties "
                    "WHERE channel_id = :channel_id"
                ),
                {"channel_id": channel_id},
            )
        ).all()
        assert len(rows) == 2
        by_key = {key: value for key, value in rows}
        _assert_envelope_without(by_key["smtp_host"], value_sentinel)
        _assert_envelope_without(by_key["smtp_password"], secret_sentinel)
