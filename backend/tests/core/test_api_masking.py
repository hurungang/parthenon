"""Unit tests for the shared API masking helper (Phase 5.5).

The helper is the single disclosure rule: credential responses emit a
configured indicator, never the value or its ciphertext.
"""
from __future__ import annotations

from app.core.api_masking import (
    configured_indicator,
    is_secret_key,
    sanitize_credential_payload,
    secret_indicators,
    strip_secret_keys,
)


class TestConfiguredIndicator:
    def test_none_and_blank_are_not_configured(self):
        assert configured_indicator(None) is False
        assert configured_indicator("") is False
        assert configured_indicator("   ") is False
        assert configured_indicator([]) is False
        assert configured_indicator({}) is False

    def test_envelope_legacy_and_plaintext_are_configured(self):
        assert configured_indicator("phnv1$p$1$primary$abc") is True
        assert configured_indicator("Zm9vYmFy") is True
        assert configured_indicator("plain-secret") is True

    def test_empty_bytes_and_sequences_are_not_configured(self):
        assert configured_indicator(b"") is False
        assert configured_indicator(b"x") is True
        assert configured_indicator(()) is False
        assert configured_indicator(("a",)) is True


class TestSecretKeys:
    def test_secret_shaped_keys(self):
        for key in (
            "client_secret",
            "api_key",
            "encrypted_api_key",
            "encrypted_client_secret",
            "access_token",
            "refresh_token",
            "password",
            "authorization",
            "credentials",
        ):
            assert is_secret_key(key), key

    def test_non_secret_oauth_parameters(self):
        for key in (
            "client_id",
            "token_endpoint",
            "authorization_endpoint",
            "has_client_secret",
            "grant_type",
            "scopes",
        ):
            assert not is_secret_key(key), key


class TestStripSecretKeys:
    def test_nested_blob_is_stripped(self):
        blob = {
            "client_id": "c",
            "client_secret": "s3cr3t",
            "nested": {"api_key": "k", "scope": "openid"},
            "items": [{"password": "p", "name": "n"}],
        }
        stripped = strip_secret_keys(blob)
        assert stripped == {
            "client_id": "c",
            "nested": {"scope": "openid"},
            "items": [{"name": "n"}],
        }
        # Input is not mutated.
        assert blob["client_secret"] == "s3cr3t"

    def test_indicators_and_strip_combined(self):
        payload = {
            "client_id": "c",
            "client_secret": "s3cr3t",
            "encrypted_api_key": "phnv1$x",
        }
        clean = sanitize_credential_payload(
            payload,
            indicator_fields={"client_secret": "has_client_secret"},
        )
        assert clean["client_id"] == "c"
        assert "client_secret" not in clean
        assert "encrypted_api_key" not in clean
        assert clean["has_client_secret"] is True
        assert clean["has_encrypted_api_key"] is True

    def test_secret_indicators_only(self):
        assert secret_indicators({"client_secret": "x", "client_id": "c"}) == {
            "has_client_secret": True
        }
