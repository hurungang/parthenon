"""Credential response indicators (Phase 5.1 – 5.3, 5.5).

Credential-bearing responses must expose a configured indicator only — never
the secret, a ciphertext fragment, or an envelope.
"""
from __future__ import annotations

import datetime
import uuid

from app.api.v1.notifications import _enrich_channel_with_values
from app.api.v1.system_config import _config_to_response
from app.core.credential_vault import get_vault
from app.core.secret_registry import build_secret_context
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.identity_provider_config import IdentityProviderConfig
from app.db.models.mcp_hub import McpServer, McpServerStatus
from app.db.models.notifications import ChannelType, NotificationChannel
from app.db.models.notifications import ChannelProperty
from app.db.models.system_one_provider_config import (
    SystemOneProviderConfig,
    SystemOneProviderType,
)
from app.schemas.agents import ModelConfigRead
from app.schemas.mcp_hub import McpServerRead
from app.services.notifications.notification_service import NotificationService
from app.services.system_one.provider_config_service import (
    SystemOneProviderConfigService,
)

SENTINEL = "sk-indicator-sentinel-4412"
_NOW = datetime.datetime.now(datetime.timezone.utc)


def _identity_provider() -> IdentityProviderConfig:
    import datetime

    return IdentityProviderConfig(
        id=uuid.uuid4(),
        provider_scope="user",
        provider_type="oidc_generic",
        display_name="IdP",
        issuer_url="https://idp.example.test",
        client_id="client",
        encrypted_client_secret="phnv1$p$1$primary$ciphertext",
        ui_client_id="public",
        scopes="openid",
        is_enabled=True,
        created_at=datetime.datetime.now(datetime.timezone.utc),
        updated_at=datetime.datetime.now(datetime.timezone.utc),
    )


class TestIdentityProviderResponse:
    def test_config_indicator_only(self):
        config = _identity_provider()
        payload = config and _config_to_response(config, mask_secret=False).model_dump()
        assert payload["has_client_secret"] is True
        assert "encrypted_client_secret" not in payload
        assert "phnv1$" not in str(payload)

    def test_no_secret_indicator_false(self):
        config = _identity_provider()
        config.encrypted_client_secret = None
        payload = _config_to_response(config).model_dump()
        assert payload["has_client_secret"] is False


class TestMcpServerResponse:
    def test_blob_secret_is_stripped_and_indicator_set(self):
        server = McpServer(
            id=uuid.uuid4(),
            tenant_id=None,
            name="srv",
            slug="srv",
            base_url="https://mcp.example.test",
            oauth_config={"client_id": "c", "client_secret": SENTINEL},
            encrypted_oauth_client_secret=None,
            status=McpServerStatus.active,
            created_at=_NOW,
            updated_at=_NOW,
        )
        read = McpServerRead.from_model(server, session_count=0)
        payload = read.model_dump()
        assert payload["has_oauth_client_secret"] is True
        assert payload["oauth_config"] == {"client_id": "c"}
        assert SENTINEL not in str(payload)
        assert "encrypted_oauth_client_secret" not in payload


class TestModelConfigResponse:
    def test_indicator_only(self):
        cfg = ModelConfig(
            id=uuid.uuid4(),
            tenant_id=None,
            display_name="m",
            provider_type=ModelProvider.openai,
            api_base_url="https://api.openai.com/v1",
            encrypted_api_key="phnv1$p$1$primary$ciphertext",
            enabled_models=[],
            created_at=_NOW,
            updated_at=_NOW,
        )
        payload = ModelConfigRead.model_validate(cfg).model_dump()
        assert payload["has_credentials"] is True
        assert "encrypted_api_key" not in payload
        assert "phnv1$" not in str(payload)


class TestDecisionProviderResponse:
    def test_indicator_only(self):
        cfg = SystemOneProviderConfig(
            id=uuid.uuid4(),
            tenant_id=None,
            provider_type=SystemOneProviderType.typesafe,
            display_name="d",
            base_url="https://api.typesafe.ai/v1/systemone",
            default_model="jev-latest",
            encrypted_api_key="phnv1$p$1$primary$ciphertext",
            enabled=True,
            enabled_models=["jev-latest"],
        )
        payload = SystemOneProviderConfigService().to_read(cfg).model_dump()
        assert payload["has_api_key"] is True
        assert "encrypted_api_key" not in payload
        assert "phnv1$" not in str(payload)


class TestNotificationPropertyIndicator:
    async def test_secret_property_is_indicator_only(self, db_session):
        tenant_id = uuid.uuid4()
        channel = NotificationChannel(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            name=f"indicator-{uuid.uuid4().hex[:6]}",
            channel_type=ChannelType.SMTP,
            is_active=True,
        )
        prop_id = uuid.uuid4()
        encrypted = await get_vault().encrypt_scoped(
            SENTINEL,
            build_secret_context(
                "channel_properties", "encrypted_value", prop_id, tenant_id
            ),
            db_session,
        )
        prop = ChannelProperty(
            id=prop_id,
            channel_id=channel.id,
            key="smtp_password",
            encrypted_value=encrypted,
            is_secret=True,
        )
        db_session.add_all([channel, prop])
        await db_session.flush()

        service = NotificationService(db_session)
        payload = await _enrich_channel_with_values(
            await service._repo.get_channel(channel.id), db_session
        )
        secret_prop = next(
            item for item in payload["properties"] if item["key"] == "smtp_password"
        )
        assert secret_prop["value"] is None
        assert secret_prop["has_value"] is True
        assert SENTINEL not in str(payload)
