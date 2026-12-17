"""Service/DB tests for API integration sessions (S28–S37, S114).

Covers the API auth subset, required credential details, default-session
rules, configured-only indicators, omission-preserve vs rotation, deletion
cleanup, credential-config hygiene, inactive sessions and shared-across-
versions semantics.
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.db.models.mcp_hub import McpSession, McpSessionAuthType
from app.services.api_integration.sessions import (
    ApiSessionError,
    ApiSessionService,
    coerce_api_auth_type,
    serialize_session,
    session_is_usable,
    validate_credential_config,
    validate_credentials_for_auth,
)
from app.services.api_integration.versions import ApiIntegrationVersionService
from app.services.mcp.oauth_secret import decrypt_session_credentials
from tests.services._api_integration_helpers import (
    create_session,
    get_versions,
    make_spec_v2,
    make_tenant,
    prepare_activatable,
    setup_integration,
)

SECRET = "sk-session-sentinel-998877"


def _err_codes(exc: ApiSessionError) -> set[str]:
    return {p["code"] for p in exc.errors}


# ── Multiple named sessions & auth subset ────────────────────────────────────


@pytest.mark.asyncio
async def test_multiple_named_sessions_persist_and_duplicate_name_rejected(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()

    s1 = await service.create_session(
        db_session, server, name="prod", auth_type="api_key",
        credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "X-API-Key"},
    )
    s2 = await service.create_session(
        db_session, server, name="staging", auth_type="bearer_token",
        credentials={"token": "tok-123"},
    )
    listed = await service.list_sessions(db_session, server)
    assert {s.name for s in listed} == {"prod", "staging"}
    assert s1.auth_type == McpSessionAuthType.api_key
    assert s2.auth_type == McpSessionAuthType.bearer_token

    with pytest.raises(ApiSessionError) as info:
        await service.create_session(
            db_session, server, name="prod", auth_type="none"
        )
    assert info.value.code == "session_name_exists"
    assert info.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("auth_type", ["oauth2", "passthrough"])
async def test_unsupported_auth_types_rejected_on_create_and_update(db_session, auth_type):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    with pytest.raises(ApiSessionError) as info:
        await service.create_session(
            db_session, server, name="bad", auth_type=auth_type
        )
    assert info.value.code == "unsupported_auth_type"

    session = await service.create_session(
        db_session, server, name="good", auth_type="none"
    )
    with pytest.raises(ApiSessionError) as info2:
        await service.update_session(
            db_session, server, session.id, auth_type=auth_type
        )
    assert info2.value.code == "unsupported_auth_type"


class TestAuthDetailValidation:
    def test_api_key_requires_value(self):
        with pytest.raises(ApiSessionError) as info:
            validate_credentials_for_auth(
                McpSessionAuthType.api_key, {"something_else": "x"}
            )
        assert _err_codes(info.value) == {"invalid_credentials"}

    def test_bearer_requires_token(self):
        with pytest.raises(ApiSessionError):
            validate_credentials_for_auth(McpSessionAuthType.bearer_token, {})
        assert validate_credentials_for_auth(
            McpSessionAuthType.bearer_token, {"token": "t"}
        ) == {"token": "t"}

    def test_basic_requires_username_and_password(self):
        with pytest.raises(ApiSessionError) as info:
            validate_credentials_for_auth(
                McpSessionAuthType.basic_auth, {"username": "u"}
            )
        fields = {p["field"] for p in info.value.errors}
        assert "credentials.password" in fields
        assert validate_credentials_for_auth(
            McpSessionAuthType.basic_auth, {"username": "u", "password": "p"}
        ) == {"username": "u", "password": "p"}

    def test_none_rejects_credentials(self):
        assert validate_credentials_for_auth(McpSessionAuthType.none, None) == {}
        with pytest.raises(ApiSessionError):
            validate_credentials_for_auth(McpSessionAuthType.none, {"token": "x"})

    def test_coerce_rejects_unsupported(self):
        with pytest.raises(ApiSessionError):
            coerce_api_auth_type("oauth2")
        assert coerce_api_auth_type("API_KEY") == McpSessionAuthType.api_key


@pytest.mark.asyncio
async def test_session_missing_credentials_is_unusable_and_blocks_activation(db_session):
    from app.services.api_integration.projector import ActivationPrerequisiteError
    from app.services.api_integration.service import ApiIntegrationService

    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    for op in version.operations:
        op.is_selected = True
    await db_session.flush()

    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="unconfigured", auth_type="api_key"
    )
    assert session_is_usable(session) is False
    payload = serialize_session(session)
    assert payload["credentials_configured"] is False
    assert payload["usable_for_activation"] is False

    with pytest.raises(ActivationPrerequisiteError) as info:
        await ApiIntegrationService().activate_integration(
            db_session, tenant.id, server.id
        )
    assert "session_not_usable" in {p["code"] for p in info.value.errors}

    # None auth needs no secret and is usable.
    none_session = await service.create_session(
        db_session, server, name="no-auth", auth_type="none"
    )
    assert session_is_usable(none_session) is True


# ── Default-session rules ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sole_session_is_default_and_new_default_clears_old(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()

    first = await service.create_session(
        db_session, server, name="one", auth_type="none"
    )
    assert first.is_default is True

    second = await service.create_session(
        db_session, server, name="two", auth_type="none"
    )
    assert second.is_default is False

    updated = await service.update_session(
        db_session, server, second.id, is_default=True
    )
    assert updated.is_default is True
    rows = {s.name: s for s in await service.list_sessions(db_session, server)}
    assert rows["one"].is_default is False
    assert rows["two"].is_default is True


@pytest.mark.asyncio
async def test_default_session_deletion_rules(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    first = await service.create_session(db_session, server, name="one", auth_type="none")
    second = await service.create_session(db_session, server, name="two", auth_type="none")

    with pytest.raises(ApiSessionError) as info:
        await service.delete_session(db_session, server, first.id)
    assert info.value.code == "default_session_protected"
    assert info.value.status_code == 409

    # Designate another default, then delete the former default.
    await service.update_session(db_session, server, second.id, is_default=True)
    result = await service.delete_session(db_session, server, first.id)
    assert result["session_count"] == 1
    assert result["default_session_id"] == str(second.id)
    assert await db_session.get(McpSession, first.id) is None

    # A sole session (default by definition) can always be deleted.
    result2 = await service.delete_session(db_session, server, second.id)
    assert result2["session_count"] == 0
    assert result2["default_session_id"] is None


# ── Indicators, omission, rotation, deletion cleanup, hygiene ────────────────


@pytest.mark.asyncio
async def test_configured_indicator_only_never_secret_or_ciphertext(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="prod", auth_type="api_key",
        credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "X-API-Key"},
    )
    payload = serialize_session(session)
    rendered = json.dumps(payload, default=str)
    assert payload["credentials_configured"] is True
    assert payload["has_credentials"] is True
    assert payload["usable_for_activation"] is True
    assert payload["credential_config"] == {"in": "header", "name": "X-API-Key"}
    assert SECRET not in rendered
    assert "encrypted_credentials" not in rendered
    assert "phnv1$" not in rendered

    # Stored secret is an envelope only, never plaintext.
    assert session.encrypted_credentials
    assert session.encrypted_credentials.startswith("phnv1$")
    assert SECRET not in session.encrypted_credentials


@pytest.mark.asyncio
async def test_omitting_secret_preserves_and_rotation_updates_same_row(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="prod", auth_type="api_key",
        credentials={"api_key": SECRET},
    )
    encrypted_initial = session.encrypted_credentials
    session_id = session.id

    # Update name/description only; credentials omitted.
    updated = await service.update_session(
        db_session, server, session.id, name="prod-renamed",
        description="renamed without creds",
    )
    assert updated.id == session_id
    assert updated.name == "prod-renamed"
    assert updated.encrypted_credentials == encrypted_initial
    plaintext = await decrypt_session_credentials(
        updated.id, updated.encrypted_credentials, server.tenant_id, db_session
    )
    assert json.loads(plaintext) == {"api_key": SECRET}

    # Rotation with a new secret updates the same row (no duplicate).
    rotated = await service.update_session(
        db_session, server, session.id, credentials={"api_key": "sk-rotated-123"}
    )
    assert rotated.id == session_id
    assert rotated.encrypted_credentials != encrypted_initial
    plaintext2 = await decrypt_session_credentials(
        rotated.id, rotated.encrypted_credentials, server.tenant_id, db_session
    )
    assert json.loads(plaintext2) == {"api_key": "sk-rotated-123"}
    count = len(
        (await db_session.execute(
            select(McpSession).where(McpSession.server_id == server.id)
        )).scalars().all()
    )
    assert count == 1


@pytest.mark.asyncio
async def test_delete_session_removes_row_and_protected_credentials(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="temp", auth_type="bearer_token",
        credentials={"token": "temp-token"},
    )
    session_id = session.id
    await service.delete_session(db_session, server, session_id)
    assert await db_session.get(McpSession, session_id) is None
    remaining = await service.list_sessions(db_session, server)
    assert remaining == []


def test_credential_config_hygiene_allows_only_non_secret_metadata():
    cleaned = validate_credential_config(
        {
            "in": "header",
            "name": "X-API-Key",
            "header_name": "H",
            "as_bearer": True,
            "value_template": "Token {api_key}",
        }
    )
    assert cleaned == {
        "in": "header",
        "name": "X-API-Key",
        "header_name": "H",
        "as_bearer": True,
        "value_template": "Token {api_key}",
    }
    with pytest.raises(ApiSessionError) as info:
        validate_credential_config({"api_key": SECRET})
    assert info.value.code == "validation_failed"
    assert SECRET not in json.dumps(info.value.to_detail())
    with pytest.raises(ApiSessionError):
        validate_credential_config({"in": "body"})
    with pytest.raises(ApiSessionError):
        validate_credential_config({"as_bearer": "yes"})
    with pytest.raises(ApiSessionError):
        validate_credential_config({"value_template": "Bearer static-value"})
    with pytest.raises(ApiSessionError):
        validate_credential_config({"value_template": "   "})
    with pytest.raises(ApiSessionError):
        validate_credential_config(["not", "a", "dict"])
    assert validate_credential_config(None) is None


@pytest.mark.asyncio
async def test_inactive_session_is_not_usable_and_can_be_reactivated(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="paused", auth_type="api_key",
        credentials={"api_key": SECRET}, is_active=False,
    )
    assert session_is_usable(session) is False
    assert session.encrypted_credentials  # credentials retained

    reactivated = await service.update_session(
        db_session, server, session.id, is_active=True
    )
    assert session_is_usable(reactivated) is True
    assert reactivated.encrypted_credentials == session.encrypted_credentials


@pytest.mark.asyncio
async def test_switching_to_none_auth_clears_credentials(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    session = await service.create_session(
        db_session, server, name="swap", auth_type="bearer_token",
        credentials={"token": "tok"},
    )
    assert session.encrypted_credentials
    updated = await service.update_session(
        db_session, server, session.id, auth_type="none"
    )
    assert updated.auth_type == McpSessionAuthType.none
    assert updated.encrypted_credentials is None
    assert session_is_usable(updated) is True


@pytest.mark.asyncio
async def test_sessions_are_shared_and_unchanged_across_version_save_activate(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiSessionService()
    await service.create_session(
        db_session, server, name="shared", auth_type="api_key",
        credentials={"api_key": SECRET},
    )
    before = [
        (s.id, s.name, s.auth_type, s.is_default, s.encrypted_credentials)
        for s in await service.list_sessions(db_session, server)
    ]
    version = (await get_versions(db_session, server))[0]
    for op in version.operations:
        op.is_selected = True
    await db_session.flush()

    version_service = ApiIntegrationVersionService()
    await version_service.activate_version(db_session, server, version.id)
    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    await version_service.activate_version(db_session, server, save.version.id)
    await version_service.activate_version(db_session, server, version.id)

    after = [
        (s.id, s.name, s.auth_type, s.is_default, s.encrypted_credentials)
        for s in await service.list_sessions(db_session, server)
    ]
    assert after == before
