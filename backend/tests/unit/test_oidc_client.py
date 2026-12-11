"""Unit tests for OIDCClient JWT validation."""
import os
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("OIDC_PROVIDER_URL", "http://localhost:8080/realms/parthenon")

from app.core.oidc_client import OIDCClient, OIDCError, is_oidc_candidate


class TestOIDCClient:
    """Tests for OIDCClient JWT validation."""

    def _make_client(self) -> OIDCClient:
        client = OIDCClient(issuer_url="http://localhost:8080/realms/parthenon")
        client.clear_cache()
        return client

    @pytest.mark.asyncio
    async def test_validate_token_raises_on_invalid_jwt_header(self) -> None:
        client = self._make_client()
        with pytest.raises(OIDCError, match="Invalid JWT header"):
            await client.validate_token("not.a.valid.jwt")

    def test_is_oidc_candidate_accepts_asymmetric_kid_token(self) -> None:
        import base64
        import json

        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "RS256", "kid": "abc"}).encode()
        ).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(json.dumps({"sub": "u"}).encode()).rstrip(b"=").decode()
        assert is_oidc_candidate(f"{header}.{payload}.sig") is True

    @pytest.mark.parametrize(
        "header",
        [
            {"alg": "HS256"},  # platform-account / super-admin / local token
            {"alg": "HS256", "kid": "default"},
            {"alg": "RS256"},  # no kid — cannot be resolved from JWKS
            {"alg": "none", "kid": "abc"},
        ],
    )
    def test_is_oidc_candidate_rejects_non_oidc_tokens(self, header: dict[str, Any]) -> None:
        import base64
        import json

        encoded = base64.urlsafe_b64encode(json.dumps(header).encode()).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(json.dumps({"sub": "u"}).encode()).rstrip(b"=").decode()
        assert is_oidc_candidate(f"{encoded}.{payload}.sig") is False

    def test_is_oidc_candidate_rejects_malformed_token(self) -> None:
        assert is_oidc_candidate("not-a-jwt") is False

    @pytest.mark.asyncio
    async def test_validate_token_skips_jwks_for_hs256_token(self) -> None:
        """A kid-less HS256 token must fail fast without touching the network.

        Regression: every platform-account request previously logged
        ``Unknown key id: default`` and refreshed JWKS three times because the
        OIDC tier treated the local token as an OIDC JWT.
        """
        client = self._make_client()
        import base64
        import json

        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "HS256", "typ": "JWT"}).encode()
        ).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(
            json.dumps({"sub": "platform_account:x", "platform_account": True}).encode()
        ).rstrip(b"=").decode()
        token = f"{header}.{payload}.sig"

        with patch("httpx.AsyncClient.get", side_effect=AssertionError("no network")):
            with pytest.raises(OIDCError, match="not an OIDC JWT"):
                await client.validate_token(token)

    @pytest.mark.asyncio
    async def test_validate_token_raises_when_jwks_fetch_fails(self) -> None:
        client = self._make_client()
        # Create a fake token with a valid header structure
        import base64, json

        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "RS256", "kid": "test-kid"}).encode()
        ).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(
            json.dumps({"sub": "user123", "exp": time.time() + 3600}).encode()
        ).rstrip(b"=").decode()
        fake_token = f"{header}.{payload}.fakesig"

        with patch("httpx.AsyncClient.get", side_effect=Exception("network error")):
            with pytest.raises(OIDCError, match="Failed to fetch JWKS"):
                await client.validate_token(fake_token)

    @pytest.mark.asyncio
    async def test_validate_token_raises_on_expired_claims(self) -> None:
        """Test that expired tokens raise OIDCError."""
        client = self._make_client()
        import base64, json

        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "RS256", "kid": "test-kid"}).encode()
        ).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(
            json.dumps({"sub": "user123", "exp": time.time() - 1000}).encode()
        ).rstrip(b"=").decode()
        fake_token = f"{header}.{payload}.fakesig"

        # Mock JWKS fetch to return a fake key
        mock_jwks = {"test-kid": {"kty": "RSA", "use": "sig"}}
        mock_decoded = {"sub": "user123", "exp": time.time() - 1000}

        with patch.object(client, "_get_jwks", return_value=mock_jwks):
            with patch("jose.jwt.decode", return_value=mock_decoded):
                with pytest.raises(OIDCError, match="expired"):
                    await client.validate_token(fake_token)

    @pytest.mark.asyncio
    async def test_validate_token_succeeds_with_valid_claims(self) -> None:
        """Test that valid tokens return claims dict."""
        client = self._make_client()
        import base64, json

        header = base64.urlsafe_b64encode(
            json.dumps({"alg": "RS256", "kid": "test-kid"}).encode()
        ).rstrip(b"=").decode()
        payload = base64.urlsafe_b64encode(
            json.dumps({"sub": "user123", "exp": time.time() + 3600}).encode()
        ).rstrip(b"=").decode()
        fake_token = f"{header}.{payload}.fakesig"

        mock_jwks = {"test-kid": {"kty": "RSA", "use": "sig"}}
        valid_claims = {"sub": "user123", "exp": time.time() + 3600}

        with patch.object(client, "_get_jwks", return_value=mock_jwks):
            with patch("jose.jwt.decode", return_value=valid_claims):
                result = await client.validate_token(fake_token)
                assert result["sub"] == "user123"

    def test_clear_cache_resets_jwks(self) -> None:
        """Test that clear_cache empties the JWKS cache."""
        client = self._make_client()
        client._jwks_keys = {"some-kid": {"kty": "RSA"}}
        client._jwks_expiry = time.monotonic() + 300

        client.clear_cache()

        assert client._jwks_keys == {}
        assert client._jwks_expiry == 0.0
