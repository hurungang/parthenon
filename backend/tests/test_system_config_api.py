"""Unit tests for System Config API routes.

These tests mock the service layer and validate route-level logic
(validation, auth enforcement, response shapes) without needing a
running database.
"""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


# Create a minimal test client with a single test app
@pytest.fixture(scope="module")
def test_app():
    """Create a lightweight FastAPI test application with only the system config routes."""
    import os
    os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only")
    os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
    os.environ.setdefault("ENVIRONMENT", "test")

    from fastapi import FastAPI
    from app.api.v1.system_config import SystemConfigRouter, AuthRouter
    from app.middleware.auth import JWTAuthMiddleware

    app = FastAPI()
    # No auth middleware added — tests mock auth at the handler level
    app.include_router(SystemConfigRouter, prefix="/api/v1")
    app.include_router(AuthRouter, prefix="/api/v1")

    # The IdP configuration/probe routes carry manifest permission
    # dependencies; this harness has no identity middleware, so stub them
    # (authentication is mocked per test exactly as before).
    from app.api.v1 import system_config as _system_config

    app.dependency_overrides[_system_config._IDP_READ] = lambda: None
    app.dependency_overrides[_system_config._IDP_MANAGE] = lambda: None
    return app


@pytest.fixture
def client(test_app):
    return TestClient(test_app)


@pytest.fixture
def super_admin_token() -> str:
    """Create a valid super admin JWT for testing."""
    from jose import jwt
    import time
    payload = {
        "sub": "super_admin:admin",
        "username": "admin",
        "is_super_admin": True,
        "iat": int(time.time()),
        "exp": int(time.time()) + 900,
    }
    return jwt.encode(payload, "test-secret-key-for-testing-only", algorithm="HS256")


# ── Identity Provider endpoints ───────────────────────────────────────────

class TestListProviders:
    def test_list_returns_data(self, client):
        """Should return providers list (via mock)."""
        from app.db.models.identity_provider_config import IdentityProviderConfig

        mock_config = IdentityProviderConfig(
            id=uuid.uuid4(),
            provider_scope="user",
            provider_type="keycloak",
            display_name="Test KC",
            issuer_url="https://auth.example.com",
            client_id="client-id",
            encrypted_client_secret="enc-test",
            scopes="openid",
            is_enabled=True,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )

        with patch(
            "app.api.v1.system_config.OIDCConfigService.list_providers",
            AsyncMock(return_value=[mock_config]),
        ):
            response = client.get("/api/v1/system/identity-providers")
            assert response.status_code == 200
            data = response.json()
            assert data["total"] >= 1
            # S31 — the stored secret is never returned; an indicator is.
            body = data["items"][0]
            assert "encrypted_client_secret" not in body
            assert "enc-test" not in response.text
            assert body["has_client_secret"] is True


class TestCreateProvider:
    def test_create_needs_body(self, client):
        """Should fail with empty body."""
        response = client.post(
            "/api/v1/system/identity-providers",
            # No auth middleware, so _require_auth will raise 401
            # But with no body, FastAPI validation kicks in first with 422
        )
        assert response.status_code in (401, 422)


# ── Super Admin endpoints ─────────────────────────────────────────────────

class TestSuperAdminStatus:
    def test_status_returns_data(self, client):
        """Super admin status should be accessible."""
        with patch(
            "app.services.super_admin_auth_service.super_admin_enabled",
            return_value=True,
        ):
            with patch(
                "app.services.super_admin_auth_service.super_admin_username",
                return_value="admin",
            ):
                with patch(
                    "app.services.super_admin_auth_service.is_env_controlled",
                    return_value=True,
                ):
                    response = client.get("/api/v1/system/super-admin/status")
                    assert response.status_code == 200
                    data = response.json()
                    assert "is_enabled" in data


# ── Auth endpoints ────────────────────────────────────────────────────────

class TestSuperAdminLogin:
    def test_login_needs_body(self, client):
        """Should return 422 for missing body."""
        response = client.post("/api/v1/auth/super-admin/login")
        assert response.status_code == 422

    def test_login_returns_error(self, client):
        """Should return 401 for invalid credentials."""
        from app.services.super_admin_auth_service import SuperAdminAuthError

        with patch(
            "app.services.super_admin_auth_service.super_admin_login",
            side_effect=SuperAdminAuthError("Invalid"),
        ):
            response = client.post(
                "/api/v1/auth/super-admin/login",
                json={"username": "admin", "password": "wrong"},
            )
            assert response.status_code == 401


# ── OIDC Test endpoints ──────────────────────────────────────────────────

class TestOidcTest:
    def test_test_connection_route_exists(self, client):
        """Verify the test connection endpoint exists (requires auth)."""
        response = client.post(
            "/api/v1/system/identity-providers/test",
            json={"issuer_url": "https://auth.example.com"},
        )
        # Should be 401 (no auth) or 422 (missing body)
        assert response.status_code in (401, 422)

    def test_test_connection_with_mock(self, client):
        """Should return test results with mocked service and auth bypass."""
        with patch(
            "app.api.v1.system_config._require_auth",
            MagicMock(return_value=None),
        ):
            with patch(
                "app.api.v1.system_config.OIDCConfigService.test_connection",
                AsyncMock(return_value={
                    "success": False,
                    "steps": [{"step": "discovery_fetch", "status": "failed", "detail": "unreachable"}],
                    "discovery_doc": None,
                }),
            ):
                response = client.post(
                    "/api/v1/system/identity-providers/test",
                    json={"issuer_url": "https://auth.example.com"},
                )
                assert response.status_code == 200
                data = response.json()
                assert "success" in data
                assert "steps" in data


# ═══════════════════════════════════════════════════════════════════════════
# expand-cc-assistant-tool-coverage — tenant::identity_providers route guards
# (S33)
# ═══════════════════════════════════════════════════════════════════════════


def _route_dependencies(app, path: str, method: str) -> set[int]:
    """Identity set of the dependency callables on one route."""
    for route in app.routes:
        if getattr(route, "path", None) != path:
            continue
        if method.upper() not in getattr(route, "methods", set()):
            continue
        return {id(dep.call) for dep in route.dependant.dependencies}
    raise AssertionError(f"route not found: {method} {path}")


def test_public_discovery_probe_is_never_gated(test_app):
    """The login-page provider list stays anonymous and ungated."""
    from app.api.v1 import system_config as sc

    deps = _route_dependencies(test_app, "/api/v1/system/identity-providers", "GET")
    for guard in (sc._IDP_READ, sc._IDP_MANAGE, sc._require_authenticated):
        assert id(guard) not in deps, guard


def test_authenticated_routes_carry_the_manifest_guards(test_app):
    from app.api.v1 import system_config as sc

    expected = {
        ("/api/v1/system/identity-providers/{scope}", "GET"): sc._IDP_READ,
        ("/api/v1/system/identity-providers", "POST"): sc._IDP_MANAGE,
        ("/api/v1/system/identity-providers/{scope}", "PUT"): sc._IDP_MANAGE,
        ("/api/v1/system/identity-providers/{scope}", "DELETE"): sc._IDP_MANAGE,
        ("/api/v1/system/identity-providers/{scope}/toggle", "PATCH"): sc._IDP_MANAGE,
        ("/api/v1/system/identity-providers/test", "POST"): sc._IDP_MANAGE,
        ("/api/v1/system/identity-providers/test-login", "POST"): sc._IDP_MANAGE,
    }
    for (path, method), guard in expected.items():
        deps = _route_dependencies(test_app, path, method)
        assert id(guard) in deps, (method, path)
        assert id(sc._require_authenticated) in deps, (method, path)


def test_get_by_scope_without_read_is_403(test_app):
    from fastapi import HTTPException

    from app.api.v1 import system_config as sc

    def _deny():
        raise HTTPException(status_code=403, detail="permission denied")

    original_read = test_app.dependency_overrides.get(sc._IDP_READ)
    original_auth = test_app.dependency_overrides.get(sc._require_authenticated)
    test_app.dependency_overrides[sc._IDP_READ] = _deny
    test_app.dependency_overrides[sc._require_authenticated] = lambda: None
    try:
        with TestClient(test_app) as client:
            response = client.get("/api/v1/system/identity-providers/user")
        assert response.status_code == 403
    finally:
        if original_read is None:
            test_app.dependency_overrides.pop(sc._IDP_READ, None)
        else:
            test_app.dependency_overrides[sc._IDP_READ] = original_read
        if original_auth is None:
            test_app.dependency_overrides.pop(sc._require_authenticated, None)
        else:
            test_app.dependency_overrides[sc._require_authenticated] = original_auth


def test_write_without_manage_is_403(test_app):
    from fastapi import HTTPException

    from app.api.v1 import system_config as sc

    def _deny():
        raise HTTPException(status_code=403, detail="permission denied")

    original = test_app.dependency_overrides.get(sc._IDP_MANAGE)
    test_app.dependency_overrides[sc._IDP_MANAGE] = _deny
    test_app.dependency_overrides[sc._require_authenticated] = lambda: None
    try:
        with TestClient(test_app) as client:
            response = client.post(
                "/api/v1/system/identity-providers",
                json={
                    "provider_scope": "user",
                    "provider_type": "keycloak",
                    "display_name": "x",
                    "issuer_url": "https://auth.example.com",
                    "client_id": "cid",
                    "public_client_id": "pub",
                },
            )
        assert response.status_code == 403
    finally:
        if original is None:
            test_app.dependency_overrides.pop(sc._IDP_MANAGE, None)
        else:
            test_app.dependency_overrides[sc._IDP_MANAGE] = original
        test_app.dependency_overrides.pop(sc._require_authenticated, None)


def test_unauthenticated_config_read_is_401(test_app):
    """Authentication runs BEFORE the permission dependency → clean 401."""
    from fastapi import HTTPException

    from app.api.v1 import system_config as sc

    def _unauthenticated():
        raise HTTPException(status_code=401, detail="Not authenticated")

    original_auth = test_app.dependency_overrides.get(sc._require_authenticated)
    test_app.dependency_overrides[sc._require_authenticated] = _unauthenticated
    try:
        with TestClient(test_app) as client:
            response = client.get("/api/v1/system/identity-providers/user")
        assert response.status_code == 401
    finally:
        test_app.dependency_overrides.pop(sc._require_authenticated, None)
        if original_auth is not None:
            test_app.dependency_overrides[sc._require_authenticated] = original_auth
