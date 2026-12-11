"""Communication Hub → Control Center platform-token validation.

The hub holds no database connection, so it cannot enforce the
``credential_version`` generation itself.  It delegates the whole platform-token
check to Control Center's internal route and treats every non-acceptance as a
rejection (**fail closed**): an unreachable/unconfigured CC, a non-200, a
``valid: false`` verdict (stale generation / invalid signature) or a missing
claims payload all return ``None`` — a platform token is never accepted just
because the validator could not answer.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.communication_hub.mcp import cc_client
from app.communication_hub.middleware import oauth_bearer_auth

pytestmark = pytest.mark.asyncio


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    def __init__(self, *, response=None, raises: Exception | None = None):
        self._response = response
        self._raises = raises

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):  # noqa: ANN002
        return False

    async def post(self, url, json=None, headers=None):  # noqa: ANN001
        if self._raises is not None:
            raise self._raises
        return self._response


def _request():
    # A minimal request with no certificate manager (tests must not fall back
    # to the insecure development path).
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))


@pytest.fixture(autouse=True)
def _cc_url(monkeypatch):
    monkeypatch.setenv("CONTROL_CENTER_URL", "https://cc.test")
    # The token success path must not depend on a real cert; stub the client
    # builder so the transport kwargs are inert.
    monkeypatch.setattr(
        cc_client, "build_cc_client", lambda request, base: ({}, {})
    )


async def test_valid_verdict_returns_claims(monkeypatch):
    response = _FakeResponse(
        200, {"valid": True, "claims": {"sub": "platform_account:x", "tenant": "root"}}
    )
    monkeypatch.setattr(
        cc_client, "internal_httpx_client", lambda **kw: _FakeClient(response=response)
    )
    claims = await cc_client.validate_platform_token_via_control_center(
        _request(), "some.token.value"
    )
    assert claims == {"sub": "platform_account:x", "tenant": "root"}


async def test_stale_generation_verdict_is_rejected(monkeypatch):
    response = _FakeResponse(200, {"valid": False, "reason": "stale_credential_generation"})
    monkeypatch.setattr(
        cc_client, "internal_httpx_client", lambda **kw: _FakeClient(response=response)
    )
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


async def test_invalid_token_verdict_is_rejected(monkeypatch):
    response = _FakeResponse(200, {"valid": False, "reason": "invalid_token"})
    monkeypatch.setattr(
        cc_client, "internal_httpx_client", lambda **kw: _FakeClient(response=response)
    )
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


async def test_non_200_is_rejected(monkeypatch):
    response = _FakeResponse(503, {})
    monkeypatch.setattr(
        cc_client, "internal_httpx_client", lambda **kw: _FakeClient(response=response)
    )
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


async def test_missing_claims_payload_is_rejected(monkeypatch):
    response = _FakeResponse(200, {"valid": True, "claims": None})
    monkeypatch.setattr(
        cc_client, "internal_httpx_client", lambda **kw: _FakeClient(response=response)
    )
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


async def test_unreachable_control_center_fails_closed(monkeypatch):
    monkeypatch.setattr(
        cc_client,
        "internal_httpx_client",
        lambda **kw: _FakeClient(raises=RuntimeError("connection refused")),
    )
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


async def test_unconfigured_control_center_fails_closed(monkeypatch):
    monkeypatch.delenv("CONTROL_CENTER_URL", raising=False)
    assert (
        await cc_client.validate_platform_token_via_control_center(
            _request(), "some.token.value"
        )
        is None
    )


# ── Routing hint / middleware dispatch ──────────────────────────────────────


def test_platform_account_marker_is_an_unverified_routing_hint():
    from app.services.tenancy.platform_account_auth_service import (
        create_platform_account_token,
    )
    from app.db.models.platform_user import PlatformUser
    from app.db.models.tenant import Tenant

    user = PlatformUser(
        sub="platform_account:abc",
        email="marker@example.test",
        display_name="Marker",
        credential_version=0,
    )
    tenant = Tenant(name="Root", slug="root", is_system_tenant=True)
    platform_token = create_platform_account_token(user=user, tenant=tenant)
    assert cc_client.has_platform_account_marker(platform_token) is True
    assert cc_client.has_platform_account_marker("not-a-jwt") is False


async def test_middleware_routes_platform_tokens_to_cc(monkeypatch):
    called: dict = {}

    def _marker(token):  # noqa: ANN001
        return True

    async def _via_cc(request, token):  # noqa: ANN001
        called["cc"] = token
        return {"sub": "platform_account:x", "tenant": "root"}

    monkeypatch.setattr(oauth_bearer_auth, "has_platform_account_marker", _marker)
    monkeypatch.setattr(
        oauth_bearer_auth, "validate_platform_token_via_control_center", _via_cc
    )
    claims = await oauth_bearer_auth._validate_token(_request(), "platform.jwt.value")
    assert claims == {"sub": "platform_account:x", "tenant": "root"}
    assert called["cc"] == "platform.jwt.value"


async def test_middleware_routes_oidc_tokens_locally(monkeypatch):
    class _Oidc:
        async def validate_token(self, token):  # noqa: ANN001
            return {"sub": "oidc-user"}

    monkeypatch.setattr(oauth_bearer_auth, "has_platform_account_marker", lambda _t: False)
    monkeypatch.setattr(oauth_bearer_auth, "get_oidc_client", lambda: _Oidc())
    claims = await oauth_bearer_auth._validate_token(_request(), "oidc.jwt.value")
    assert claims == {"sub": "oidc-user"}
