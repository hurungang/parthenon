"""Legacy-upgrade tests for the Phase 3 secret-site adoption.

Each adopted site must (a) still read a legacy single-key ciphertext value
during rollout and (b) write a tenant/platform-bound ``phnv1`` envelope on the
next write. These tests exercise that contract against the real SQLite test
schema and the real vault façade (no mocked crypto).
"""
from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.core.credential_vault import get_vault
from app.core.secret_envelope import EnvelopeCipher
from app.core.secret_registry import build_secret_context
from app.db.models.agents import ModelConfig, ModelProvider
from app.db.models.notifications import (
    ChannelProperty,
    ChannelType,
    NotificationChannel,
)
from app.db.models.system_one_provider_config import (
    SystemOneProviderConfig,
    SystemOneProviderType,
)
from app.services.agents.model_config_service import ModelConfigService
from app.services.notifications.notification_service import NotificationService
from app.services.system_one.provider_config_service import (
    SystemOneProviderConfigService,
)
from app.schemas.system_one import SystemOneProviderUpdate


# ---------------------------------------------------------------------------
# Model provider — model_configs.encrypted_api_key
# ---------------------------------------------------------------------------


class TestModelProviderAdoption:
    async def test_legacy_ciphertext_read_and_upgraded_on_write(self, db_session):
        config_id = uuid.uuid4()
        plain_key = "sk-legacy-provider-key"
        legacy = get_vault().encrypt(json.dumps({"api_key": plain_key}))
        assert not EnvelopeCipher.is_envelope(legacy)

        db_session.add(
            ModelConfig(
                id=config_id,
                tenant_id=None,
                display_name=f"Legacy Model {uuid.uuid4().hex[:6]}",
                provider_type=ModelProvider.openai,
                api_base_url="https://api.openai.com/v1",
                encrypted_api_key=legacy,
                enabled_models=[],
            )
        )
        await db_session.flush()

        service = ModelConfigService()
        captured: dict[str, str | None] = {}

        async def _fake_list(api_key, base_url):
            captured["api_key"] = api_key
            return []

        with patch.object(service, "_list_openai_models", new=_fake_list):
            await service.list_models_for_config(config_id, db_session)

        # Legacy value still decrypts transparently.
        assert captured["api_key"] == plain_key

        # Next write re-encodes as a tenant/platform-bound envelope.
        updated = await service.update_model_config(
            config_id,
            display_name=None,
            provider_type=None,
            api_base_url=None,
            api_key="sk-upgraded-provider-key",
            enabled_models=None,
            db=db_session,
        )
        assert updated.encrypted_api_key.startswith("phnv1$")
        assert "sk-upgraded-provider-key" not in updated.encrypted_api_key
        decrypted = await get_vault().decrypt_scoped(
            updated.encrypted_api_key,
            build_secret_context(
                "model_configs", "encrypted_api_key", updated.id, updated.tenant_id
            ),
            db_session,
        )
        assert json.loads(decrypted)["api_key"] == "sk-upgraded-provider-key"


# ---------------------------------------------------------------------------
# Decision provider — system_one_provider_configs.encrypted_api_key
# ---------------------------------------------------------------------------


class TestDecisionProviderAdoption:
    async def test_legacy_ciphertext_read_and_upgraded_on_write(self, db_session):
        config = SystemOneProviderConfig(
            id=uuid.uuid4(),
            tenant_id=None,
            provider_type=SystemOneProviderType.typesafe,
            display_name=f"Legacy Decision {uuid.uuid4().hex[:6]}",
            base_url="https://api.typesafe.ai/v1/systemone",
            default_model="jev-latest",
            encrypted_api_key=get_vault().encrypt("sk-legacy-decision-key"),
            enabled=True,
            enabled_models=["jev-latest"],
        )
        db_session.add(config)
        await db_session.flush()

        service = SystemOneProviderConfigService()
        _, plaintext = await service.get_active_provider(db_session, tenant_id=None)
        assert plaintext == "sk-legacy-decision-key"

        updated = await service.update(
            db_session,
            config.id,
            SystemOneProviderUpdate(api_key="sk-upgraded-decision-key"),
            tenant_id=None,
        )
        assert updated.encrypted_api_key.startswith("phnv1$")
        _, plaintext_after = await service.get_active_provider_by_config(
            updated, db_session
        )
        assert plaintext_after == "sk-upgraded-decision-key"


# ---------------------------------------------------------------------------
# Notification channel property — channel_properties.encrypted_value
# ---------------------------------------------------------------------------


class TestChannelPropertyAdoption:
    async def test_legacy_value_readable_then_scoped_write_reads_back(
        self, db_session
    ):
        channel = NotificationChannel(
            id=uuid.uuid4(),
            tenant_id=None,
            name=f"legacy-channel-{uuid.uuid4().hex[:6]}",
            channel_type=ChannelType.SMTP,
            is_active=True,
        )
        db_session.add(channel)
        await db_session.flush()

        legacy = get_vault().encrypt("smtp.legacy.example.test")
        db_session.add(
            ChannelProperty(
                id=uuid.uuid4(),
                channel_id=channel.id,
                key="smtp_host",
                encrypted_value=legacy,
                is_secret=False,
            )
        )
        await db_session.flush()

        service = NotificationService(db_session)
        properties = await service._load_decrypted_properties(channel)
        assert properties["smtp_host"] == "smtp.legacy.example.test"

        # A scoped write produces an envelope bound to (channel tenant, row id).
        prop_id = uuid.uuid4()
        envelope = await get_vault().encrypt_scoped(
            "smtp.new.example.test",
            build_secret_context(
                "channel_properties", "encrypted_value", prop_id, channel.tenant_id
            ),
            db_session,
        )
        assert envelope.startswith("phnv1$")
        await service._repo.set_channel_property(
            channel.id, "smtp_port", envelope, False, property_id=prop_id
        )
        properties = await service._load_decrypted_properties(channel)
        assert properties["smtp_port"] == "smtp.new.example.test"


# ---------------------------------------------------------------------------
# Agent identity token — agent_identities.access_token
# ---------------------------------------------------------------------------


class TestAgentIdentityTokenAdoption:
    async def test_legacy_access_token_still_resolves(self, db_session):
        from app.db.models.agents import AgentIdentity, AgentIdentityType
        from app.services.token_refresh import store_refreshed_token

        identity = AgentIdentity(
            id=uuid.uuid4(),
            tenant_id=None,
            name=f"legacy-identity-{uuid.uuid4().hex[:6]}",
            identity_type=AgentIdentityType.realm_user,
            realm_name="ai_agents",
            realm_username="legacy-user",
            access_token=get_vault().encrypt("legacy-access-token"),
        )
        db_session.add(identity)
        await db_session.flush()

        # Legacy read still resolves through the scoped façade.
        decrypted = await get_vault().decrypt_scoped(
            identity.access_token,
            build_secret_context(
                "agent_identities", "access_token", identity.id, identity.tenant_id
            ),
            db_session,
        )
        assert decrypted == "legacy-access-token"

        # Next write upgrades to an envelope.
        from datetime import datetime, timedelta, timezone

        await store_refreshed_token(
            identity.id,
            "fresh-access-token",
            datetime.now(timezone.utc) + timedelta(hours=1),
            "fresh-refresh-token",
            db_session,
        )
        await db_session.refresh(identity)
        assert identity.access_token.startswith("phnv1$")
        assert identity.refresh_token.startswith("phnv1$")
        assert identity.encrypted_refresh_token.startswith("phnv1$")
