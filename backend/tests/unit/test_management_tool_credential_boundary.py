"""Credential-boundary tests for the management toolset (S26, S8, S9, S10).

The stated business goal is that **no secret value of any kind** ever appears in
a management tool result: not the stored value, not an envelope ciphertext, not
a hash, not a token.  Credential-bearing families report *configured
indicators* only, and a credential omitted on update preserves the stored
value.

This suite covers the six credential-bearing families:

* notification channel   — non-secret properties writable, secret ones UI-only
* MCP session            — credential material absent, omit-means-unchanged
* agent client           — one-time credential never returned (prefix only)
* agent API key          — key value/hash never returned
* decision model provider— ``api_key`` write-only, encrypted at rest
* tenant identity provider — ``client_secret`` write-only, encrypted at rest

plus the tenant invitation acceptance token (withheld).
"""
from __future__ import annotations

import json
import uuid

import pytest

from app.api.v1.internal.management_tools import (
    _apply_new_family_update,
    _identity_provider_update_payload,
    _revoke_agent_api_key,
    _serialize_agent_api_key,
    _serialize_agent_client,
    _serialize_decision_model_provider,
    _serialize_mcp_session,
    _serialize_notification_channel,
    _serialize_notification_recipient_group,
    _serialize_tenant_identity_provider,
    _serialize_tenant_invitation,
)

#: A high-entropy marker that must never survive serialization.
SECRET = "CIPHERTEXT::do-not-leak::7f3a91c4e2b84d6f"
SECRET_2 = "CIPHERTEXT::second-marker::1a2b3c4d5e6f"


def _assert_clean(payload) -> None:
    """No serialized result may contain the sentinel secret or its prefix."""
    blob = json.dumps(payload, default=str)
    assert SECRET not in blob, blob
    assert SECRET_2 not in blob, blob
    lowered = blob.lower()
    for leak in ("encrypted_value", "encrypted_credentials", "encrypted_api_key",
                 "encrypted_client_secret", "key_hash", "token_hash"):
        assert leak not in lowered, (leak, blob)


async def _root_tenant_id(db) -> uuid.UUID:
    """The seeded root tenant id (IdP slots are addressed through it)."""
    from sqlalchemy import select

    from app.db.models.tenant import Tenant

    tenant = (
        await db.execute(select(Tenant).where(Tenant.is_system_tenant.is_(True)))
    ).scalars().first()
    assert tenant is not None, "root tenant must be seeded by the test harness"
    return tenant.id


# ── Notification channel ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_notification_channel_result_reports_indicators_only(db_session):
    from app.db.models.notifications import (
        ChannelProperty,
        ChannelType,
        NotificationChannel,
    )

    tenant_id = uuid.uuid4()
    channel = NotificationChannel(
        tenant_id=tenant_id,
        name="ops-alerts",
        channel_type=ChannelType.SMTP,
        description="ops",
        is_active=True,
    )
    db_session.add(channel)
    await db_session.flush()
    db_session.add_all(
        [
            ChannelProperty(
                channel_id=channel.id,
                key="smtp_password",
                encrypted_value=SECRET,
                is_secret=True,
            ),
            ChannelProperty(
                channel_id=channel.id,
                key="smtp_host",
                encrypted_value=SECRET_2,
                is_secret=False,
            ),
            ChannelProperty(
                channel_id=channel.id,
                key="smtp_api_token",
                encrypted_value="",
                is_secret=True,
            ),
        ]
    )
    await db_session.flush()
    await db_session.refresh(channel, ["properties"])

    record = _serialize_notification_channel(channel)
    _assert_clean(record)

    indicators = {i["key"]: i for i in record["property_indicators"]}
    assert indicators["smtp_password"]["configured"] is True
    assert indicators["smtp_password"]["is_secret"] is True
    assert indicators["smtp_host"]["configured"] is True
    assert indicators["smtp_host"]["is_secret"] is False
    # An unset secret reads as "not configured" — never as a value.
    assert indicators["smtp_api_token"]["configured"] is False
    assert record["has_secret_properties"] is True
    assert "CIPHERTEXT" not in json.dumps(record)


@pytest.mark.asyncio
async def test_notification_channel_update_omitting_a_value_preserves_it(db_session):
    from app.db.models.notifications import (
        ChannelProperty,
        ChannelType,
        NotificationChannel,
    )

    tenant_id = uuid.uuid4()
    channel = NotificationChannel(
        tenant_id=tenant_id,
        name="omission-channel",
        channel_type=ChannelType.SMTP,
        is_active=True,
    )
    db_session.add(channel)
    await db_session.flush()
    prop = ChannelProperty(
        channel_id=channel.id,
        key="smtp_password",
        encrypted_value=SECRET,
        is_secret=True,
    )
    db_session.add(prop)
    await db_session.flush()

    # An update that sends the key with NO value must leave the stored value
    # intact (omit-means-unchanged; a placeholder is never a way to clear it).
    await _apply_new_family_update(
        db_session,
        "notification_channels",
        channel,
        {"name": ""},
        {"properties": [{"key": "smtp_password", "value": None}], "description": "x"},
        tenant_id,
    )
    await db_session.flush()
    await db_session.refresh(prop)
    assert prop.encrypted_value == SECRET
    # The serializer still reports it as configured — never the value.
    await db_session.refresh(channel)
    await db_session.refresh(channel, ["properties"])
    record = _serialize_notification_channel(channel)
    _assert_clean(record)
    assert record["has_secret_properties"] is True


# ── Recipient group ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_recipient_group_result_never_echoes_recipient_properties(db_session):
    from app.db.models.notifications import (
        ChannelType,
        GroupChannelMapping,
        NotificationChannel,
        RecipientGroup,
    )

    tenant_id = uuid.uuid4()
    channel = NotificationChannel(
        tenant_id=tenant_id, name="grp-channel", channel_type=ChannelType.SMTP
    )
    group = RecipientGroup(
        tenant_id=tenant_id, name="Ops", slug="ops-group", is_active=True
    )
    db_session.add_all([channel, group])
    await db_session.flush()
    db_session.add(
        GroupChannelMapping(
            group_id=group.id,
            channel_id=channel.id,
            recipient_properties={"recipients": [SECRET_2]},
        )
    )
    await db_session.flush()
    await db_session.refresh(group, ["channel_mappings"])

    record = _serialize_notification_recipient_group(group)
    _assert_clean(record)
    assert record["channel_count"] == 1
    assert record["channels"][0]["has_recipient_properties"] is True


# ── MCP session ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_mcp_session_result_has_no_credential_material(db_session):
    from app.db.models.mcp_hub import (
        CredentialRequirement,
        McpServer,
        McpServerStatus,
        McpSession,
        McpSessionAuthType,
    )

    tenant_id = uuid.uuid4()
    server = McpServer(
        tenant_id=tenant_id,
        name="Secure MCP",
        slug="secure",
        base_url="http://localhost:9/mcp",
        status=McpServerStatus.active,
    )
    db_session.add(server)
    await db_session.flush()
    session = McpSession(
        server_id=server.id,
        name="harry",
        auth_type=McpSessionAuthType.api_key,
        credential_requirement=CredentialRequirement.platform_held,
        encrypted_credentials=SECRET,
        is_active=True,
    )
    db_session.add(session)
    await db_session.flush()
    await db_session.refresh(session)

    record = _serialize_mcp_session(session)
    _assert_clean(record)
    assert record["has_credentials"] is True
    assert record["auth_type"] == "api_key"


@pytest.mark.asyncio
async def test_mcp_session_update_preserves_stored_credentials(db_session):
    from app.db.models.mcp_hub import (
        CredentialRequirement,
        McpServer,
        McpServerStatus,
        McpSession,
        McpSessionAuthType,
    )

    tenant_id = uuid.uuid4()
    server = McpServer(
        tenant_id=tenant_id,
        name="Secure MCP 2",
        slug="secure-2",
        base_url="http://localhost:9/mcp",
        status=McpServerStatus.active,
    )
    db_session.add(server)
    await db_session.flush()
    session = McpSession(
        server_id=server.id,
        name="harry",
        auth_type=McpSessionAuthType.api_key,
        credential_requirement=CredentialRequirement.platform_held,
        encrypted_credentials=SECRET,
        is_active=True,
    )
    db_session.add(session)
    await db_session.flush()

    await _apply_new_family_update(
        db_session,
        "mcp_sessions",
        session,
        {"name": ""},
        {"description": "updated"},
        tenant_id,
    )
    await db_session.flush()
    await db_session.refresh(session)
    assert session.encrypted_credentials == SECRET
    assert session.description == "updated"


# ── Agent client ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_agent_client_result_exposes_prefix_never_the_key_or_hash(db_session):
    from app.db.models.agent_client import (
        AgentClient,
        AgentClientKeyType,
        AgentClientStatus,
    )

    tenant_id = uuid.uuid4()
    client = AgentClient(
        tenant_id=tenant_id,
        name="widget-client",
        slug="widget-client",
        agent_type_id=uuid.uuid4(),
        key_type=AgentClientKeyType.secret,
        key_hash=SECRET,
        key_prefix="phn_cl_sk_ab",
        status=AgentClientStatus.active,
    )
    db_session.add(client)
    await db_session.flush()
    await db_session.refresh(client)

    record = _serialize_agent_client(client)
    _assert_clean(record)
    assert record["key_prefix"] == "phn_cl_sk_ab"
    assert "key" not in record


@pytest.mark.asyncio
async def test_agent_client_update_never_touches_the_stored_credential(db_session):
    from app.db.models.agent_client import (
        AgentClient,
        AgentClientKeyType,
        AgentClientStatus,
    )

    tenant_id = uuid.uuid4()
    client = AgentClient(
        tenant_id=tenant_id,
        name="widget-client-2",
        slug="widget-client-2",
        agent_type_id=uuid.uuid4(),
        key_type=AgentClientKeyType.secret,
        key_hash=SECRET,
        key_prefix="phn_cl_sk_cd",
        status=AgentClientStatus.active,
    )
    db_session.add(client)
    await db_session.flush()

    await _apply_new_family_update(
        db_session,
        "agent_clients",
        client,
        {"name": ""},
        {"rate_limit": 5, "allowed_origins": ["https://acme.test"]},
        tenant_id,
    )
    await db_session.flush()
    await db_session.refresh(client)
    assert client.key_hash == SECRET
    assert client.key_prefix == "phn_cl_sk_cd"
    assert client.rate_limit == 5
    _assert_clean(_serialize_agent_client(client))


# ── Agent API key ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_agent_api_key_result_and_revoke_never_expose_key_material(db_session):
    from app.db.models.agent_api_key import AgentApiKey, ApiKeyStatus

    tenant_id = uuid.uuid4()
    key = AgentApiKey(
        tenant_id=tenant_id,
        name="ci-key",
        key_hash=SECRET,
        key_prefix="phn_ak_ab",
        agent_identity_id=uuid.uuid4(),
        agent_role_id=uuid.uuid4(),
        status=ApiKeyStatus.active,
    )
    db_session.add(key)
    await db_session.flush()
    await db_session.refresh(key)

    record = _serialize_agent_api_key(key)
    _assert_clean(record)
    assert record["status"] == "active"

    await _revoke_agent_api_key(db_session, key, {})
    await db_session.flush()
    await db_session.refresh(key)
    assert key.status == ApiKeyStatus.revoked
    # Revoke is a state change — the hash is retained (never deleted/zeroed).
    assert key.key_hash == SECRET
    _assert_clean(_serialize_agent_api_key(key))


# ── Decision model provider ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_decision_provider_result_reports_has_api_key_only(db_session):
    from app.db.models.system_one_provider_config import (
        SystemOneProviderConfig,
        SystemOneProviderType,
    )

    tenant_id = uuid.uuid4()
    provider = SystemOneProviderConfig(
        tenant_id=tenant_id,
        provider_type=SystemOneProviderType.typesafe,
        display_name="Primary",
        base_url="https://typesafe.example.com/v1",
        default_model="gpt-4o-mini",
        encrypted_api_key=SECRET,
        enabled=True,
        enabled_models=["gpt-4o-mini"],
    )
    db_session.add(provider)
    await db_session.flush()
    await db_session.refresh(provider)

    record = _serialize_decision_model_provider(provider)
    _assert_clean(record)
    assert record["has_api_key"] is True


@pytest.mark.asyncio
async def test_decision_provider_update_omitting_api_key_preserves_it(db_session):
    from app.db.models.system_one_provider_config import (
        SystemOneProviderConfig,
        SystemOneProviderType,
    )

    tenant_id = uuid.uuid4()
    provider = SystemOneProviderConfig(
        tenant_id=tenant_id,
        provider_type=SystemOneProviderType.typesafe,
        display_name="Preserve Me",
        base_url="https://typesafe.example.com/v1",
        default_model="gpt-4o-mini",
        encrypted_api_key=SECRET,
        enabled=True,
        enabled_models=["gpt-4o-mini"],
    )
    db_session.add(provider)
    await db_session.flush()

    await _apply_new_family_update(
        db_session,
        "decision_model_providers",
        provider,
        {"name": "Preserve Me Renamed"},
        {"enabled": False},  # deliberately no api_key
        tenant_id,
    )
    await db_session.flush()
    await db_session.refresh(provider)
    assert provider.encrypted_api_key == SECRET
    assert provider.display_name == "Preserve Me Renamed"
    assert provider.enabled is False
    _assert_clean(_serialize_decision_model_provider(provider))


# ── Tenant identity provider ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_tenant_identity_provider_result_never_exposes_client_secret(
    db_session,
):
    from app.db.models.identity_provider_config import IdentityProviderConfig
    from app.services.tenancy.default_tenant_roles import DefaultTenantRole

    tenant_id = await _root_tenant_id(db_session)
    config = IdentityProviderConfig(
        tenant_id=tenant_id,
        provider_scope="user",
        provider_type="keycloak",
        display_name="Tenant KC",
        issuer_url="https://auth.example.com/realms/acme",
        client_id="confidential-client",
        ui_client_id="public-client",
        encrypted_client_secret=SECRET,
        scopes="openid profile email",
        default_tenant_role=DefaultTenantRole.agent_viewer,
        is_enabled=True,
    )
    db_session.add(config)
    await db_session.flush()
    await db_session.refresh(config)

    record = _serialize_tenant_identity_provider(config)
    _assert_clean(record)
    assert record["has_client_secret"] is True
    assert record["public_client_id"] == "public-client"


def test_identity_provider_update_payload_omits_an_absent_client_secret() -> None:
    """The write payload must not invent a credential value when none is sent."""
    payload = _identity_provider_update_payload({"scopes": "openid profile"}, "")
    assert payload is not None
    assert "client_secret" not in payload

    payload = _identity_provider_update_payload(
        {"client_secret": "brand-new-value"}, ""
    )
    assert payload == {"client_secret": "brand-new-value"}


@pytest.mark.asyncio
async def test_tenant_identity_provider_update_preserves_client_secret(db_session):
    from app.db.models.identity_provider_config import IdentityProviderConfig

    tenant_id = await _root_tenant_id(db_session)
    config = IdentityProviderConfig(
        tenant_id=tenant_id,
        provider_scope="user",
        provider_type="keycloak",
        display_name="Tenant KC 2",
        issuer_url="https://auth.example.com/realms/acme2",
        client_id="confidential-client",
        encrypted_client_secret=SECRET,
        scopes="openid profile email",
        is_enabled=True,
    )
    db_session.add(config)
    await db_session.flush()

    # A display-name-only update must preserve the stored secret.
    await _apply_new_family_update(
        db_session,
        "tenant_identity_providers",
        config,
        {"name": "Tenant KC Renamed"},
        {},
        tenant_id,
    )
    await db_session.flush()
    await db_session.refresh(config)
    assert config.encrypted_client_secret == SECRET
    assert config.display_name == "Tenant KC Renamed"


# ── Tenant invitation ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_tenant_invitation_result_withholds_the_acceptance_token(db_session):
    from app.db.models.tenant import TenantRole
    from app.db.models.tenant_invitation import (
        TenantInvitation,
        TenantInvitationStatus,
    )

    tenant_id = uuid.uuid4()
    invitation = TenantInvitation(
        tenant_id=tenant_id,
        email="invitee@example.com",
        token_hash=SECRET,
        tenant_role=TenantRole.member,
        status=TenantInvitationStatus.pending,
        is_single_use=True,
    )
    db_session.add(invitation)
    await db_session.flush()
    await db_session.refresh(invitation)

    record = _serialize_tenant_invitation(invitation)
    _assert_clean(record)
    assert record["email"] == "invitee@example.com"
    assert record["status"] == "pending"


# ── Schema-level: a secret is never a READABLE field ────────────────────────

_SECRET_FRAGMENTS = (
    "secret",
    "password",
    "token",
    "key_hash",
    "api_key",
    "encrypted",
    "credentials",
)


def _props(tool_name: str) -> dict:
    from app.services.agents.system_tool_registry import SystemToolRegistry

    tool = SystemToolRegistry.get(tool_name)
    assert tool is not None, tool_name
    return tool.parameters.get("properties", {})


def test_credential_bearing_read_schemas_expose_no_secret_property() -> None:
    """list/get are the readable surface — they must carry no secret field."""
    for tool_name in (
        "list_notification_channels",
        "get_notification_channel",
        "list_notification_recipient_groups",
        "get_notification_recipient_group",
        "list_mcp_sessions",
        "get_mcp_session",
        "list_agent_clients",
        "get_agent_client",
        "list_agent_api_keys",
        "get_agent_api_key",
        "list_decision_model_providers",
        "get_decision_model_provider",
        "list_tenant_identity_providers",
        "get_tenant_identity_provider",
        "list_tenant_invitations",
        "get_tenant_invitation",
    ):
        props = set(_props(tool_name))
        props.discard("data")  # none of these are write tools
        for name in props:
            lowered = name.lower()
            assert not any(f in lowered for f in _SECRET_FRAGMENTS), (
                tool_name,
                name,
            )


def test_write_only_secret_fields_are_declared_write_only() -> None:
    """A credential field may exist on a write schema — only as write-only."""
    providers = _props("create_decision_model_provider")["data"]["properties"]
    assert "api_key" in providers
    assert "write-only" in providers["api_key"]["description"].lower()

    idps = _props("create_tenant_identity_provider")["data"]["properties"]
    assert "client_secret" in idps
    assert "never echoed" in idps["client_secret"]["description"].lower()

    # Families that mint a one-time value carry NO credential field at all.
    for tool_name in (
        "create_agent_client",
        "create_agent_api_key",
        "create_tenant_invitation",
    ):
        props = set(_props(tool_name)["data"]["properties"])
        assert not any(
            f in name.lower() for name in props for f in _SECRET_FRAGMENTS
        ), (tool_name, props)
