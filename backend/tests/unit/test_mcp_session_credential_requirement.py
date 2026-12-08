"""Credential-requirement declaration on MCP session surfaces (Phase 5.1/5.5)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.api.v1.mcp_hub import _resolve_session_credential_requirement
from app.db.models.mcp_hub import (
    CredentialRequirement,
    McpSessionAuthType,
)
from app.schemas.mcp_hub import (
    McpSessionCreate,
    McpSessionRead,
    McpSessionUpdate,
    McpToolRead,
    derive_credential_requirement,
)


@pytest.mark.parametrize(
    "auth_type,expected",
    [
        (McpSessionAuthType.oauth2, CredentialRequirement.platform_held),
        (McpSessionAuthType.passthrough, CredentialRequirement.per_identity),
        (McpSessionAuthType.none, CredentialRequirement.none),
        (McpSessionAuthType.api_key, CredentialRequirement.platform_held),
        (McpSessionAuthType.bearer_token, CredentialRequirement.platform_held),
        (McpSessionAuthType.basic_auth, CredentialRequirement.platform_held),
    ],
)
def test_derive_credential_requirement(auth_type, expected):
    assert derive_credential_requirement(auth_type) is expected


def test_existing_payload_without_field_still_validates():
    schema = McpSessionCreate(name="legacy", auth_type=McpSessionAuthType.api_key)
    assert schema.credential_requirement is None
    assert (
        _resolve_session_credential_requirement(
            schema.auth_type, schema.credential_requirement
        )
        is CredentialRequirement.platform_held
    )


def test_oauth2_session_omitting_field_resolves_platform_held():
    """Stored, platform-refreshed OAuth2 credentials are platform-held."""
    schema = McpSessionCreate(name="oauth", auth_type=McpSessionAuthType.oauth2)
    assert (
        _resolve_session_credential_requirement(
            schema.auth_type, schema.credential_requirement
        )
        is CredentialRequirement.platform_held
    )


def test_none_session_resolves_none_requirement():
    schema = McpSessionCreate(name="no-auth", auth_type=McpSessionAuthType.none)
    assert (
        _resolve_session_credential_requirement(
            schema.auth_type, schema.credential_requirement
        )
        is CredentialRequirement.none
    )


def test_passthrough_must_declare_per_identity():
    with pytest.raises(ValidationError, match="per-identity credentials"):
        McpSessionCreate(
            name="incoherent",
            auth_type=McpSessionAuthType.passthrough,
            credential_requirement=CredentialRequirement.platform_held,
        )


@pytest.mark.parametrize(
    "auth_type",
    [
        McpSessionAuthType.oauth2,
        McpSessionAuthType.api_key,
        McpSessionAuthType.bearer_token,
        McpSessionAuthType.basic_auth,
    ],
)
def test_stored_credential_session_rejects_per_identity(auth_type):
    """Stored-credential sessions are platform-held by definition."""
    with pytest.raises(ValidationError, match="platform-held"):
        McpSessionCreate(
            name="incoherent",
            auth_type=auth_type,
            credential_requirement=CredentialRequirement.per_identity,
        )


def test_passthrough_must_declare_per_identity_on_update():
    with pytest.raises(ValidationError, match="per-identity credentials"):
        McpSessionUpdate(
            auth_type=McpSessionAuthType.passthrough,
            credential_requirement=CredentialRequirement.platform_held,
        )


def test_oauth2_update_rejects_per_identity():
    with pytest.raises(ValidationError, match="platform-held"):
        McpSessionUpdate(
            auth_type=McpSessionAuthType.oauth2,
            credential_requirement=CredentialRequirement.per_identity,
        )


def test_update_without_fields_is_valid():
    assert McpSessionUpdate().credential_requirement is None


def test_session_read_reports_effective_requirement():
    now = datetime.now(tz=timezone.utc)
    read = McpSessionRead(
        id=uuid.uuid4(),
        server_id=uuid.uuid4(),
        name="s",
        description=None,
        auth_type=McpSessionAuthType.oauth2,
        credential_requirement=CredentialRequirement.platform_held,
        identity_subject=None,
        is_active=True,
        is_default=False,
        identity_binding=None,
        credential_config=None,
        created_at=now,
        updated_at=now,
    )
    assert read.credential_requirement is CredentialRequirement.platform_held


def test_tool_read_exposes_override():
    now = datetime.now(tz=timezone.utc)
    read = McpToolRead(
        id=uuid.uuid4(),
        server_id=uuid.uuid4(),
        name="srv____tool",
        original_name="tool",
        description=None,
        input_schema=None,
        requires_per_identity_credentials=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    assert read.requires_per_identity_credentials is True
