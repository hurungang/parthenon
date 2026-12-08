"""Unit tests for the shared URL sanitiser.

Covers userinfo and credential-bearing query detection, reject versus strip
behaviour, and the guarantee that ordinary URLs are returned unchanged.
"""
from __future__ import annotations

import pytest

from app.core.url_sanitizer import (
    CREDENTIAL_QUERY_PARAMS,
    SanitizedURL,
    UnsafeURLError,
    reject_or_strip_embedded_credentials,
    sanitize_base_url,
    strip_embedded_credentials,
)


class TestOrdinaryURLs:
    @pytest.mark.parametrize(
        "url",
        [
            "https://api.openai.com/v1",
            "http://proxy:4000",
            "https://host.example.test/mcp?transport=sse",
            "https://generativelanguage.googleapis.com/v1beta",
            # "key" is intentionally NOT in the credential query set: Gemini
            # style ?key= addresses are ordinary configuration, not secrets.
            "https://example.test/v1?key=value&model=x",
        ],
    )
    def test_ordinary_urls_are_returned_unchanged(self, url: str) -> None:
        assert sanitize_base_url(url) == url
        result = reject_or_strip_embedded_credentials(url, mode="strip")
        assert result.url == url
        assert result.warnings == ()

    def test_non_url_value_is_returned_unchanged(self) -> None:
        assert sanitize_base_url("not a url") == "not a url"
        assert sanitize_base_url("") == ""

    def test_query_parameter_ordering_is_preserved_when_untouched(self) -> None:
        url = "https://example.test/x?a=1&b=2&c=3"
        assert sanitize_base_url(url) == url


class TestRejectMode:
    def test_userinfo_is_rejected(self) -> None:
        with pytest.raises(UnsafeURLError) as exc:
            sanitize_base_url("https://user:sup3rs3cr3t-value@api.example.test/v1")
        message = str(exc.value)
        assert "userinfo" in message
        # The credential value is never echoed.
        assert "sup3rs3cr3t-value" not in message

    def test_username_only_userinfo_is_rejected(self) -> None:
        with pytest.raises(UnsafeURLError):
            sanitize_base_url("https://user@api.example.test/v1")

    @pytest.mark.parametrize(
        "param",
        ["password", "token", "api_key", "client_secret", "sig", "authorization"],
    )
    def test_credential_query_parameter_is_rejected(self, param: str) -> None:
        with pytest.raises(UnsafeURLError) as exc:
            sanitize_base_url(f"https://api.example.test/v1?{param}=super-secret")
        message = str(exc.value)
        assert "query parameter" in message
        assert "super-secret" not in message

    def test_reject_is_the_default_mode(self) -> None:
        with pytest.raises(UnsafeURLError):
            reject_or_strip_embedded_credentials(
                "https://u:p@api.example.test/v1"
            )

    def test_unknown_mode_rejected(self) -> None:
        with pytest.raises(ValueError):
            reject_or_strip_embedded_credentials(
                "https://api.example.test/v1", mode="nonsense"
            )


class TestStripMode:
    def test_strip_userinfo_returns_warning(self) -> None:
        result = strip_embedded_credentials(
            "https://user:sup3rs3cr3t-value@api.example.test/v1/x"
        )
        assert isinstance(result, SanitizedURL)
        assert result.url == "https://api.example.test/v1/x"
        assert len(result.warnings) == 1
        assert "userinfo" in result.warnings[0]
        assert "sup3rs3cr3t-value" not in result.warnings[0]

    def test_strip_preserves_host_and_port(self) -> None:
        result = strip_embedded_credentials("https://u:p@Host.Example.TEST:8443/v1")
        assert result.url == "https://Host.Example.TEST:8443/v1"

    def test_strip_credential_query_parameter_keeps_other_params(self) -> None:
        result = strip_embedded_credentials(
            "https://api.example.test/v1?a=1&token=secret&b=2"
        )
        assert "token" not in result.url
        assert "a=1" in result.url
        assert "b=2" in result.url
        assert "secret" not in result.url
        assert any("token" in w for w in result.warnings)

    def test_strip_both_userinfo_and_query(self) -> None:
        result = strip_embedded_credentials(
            "https://u:p@api.example.test/v1?api_key=k&model=x"
        )
        assert result.url == "https://api.example.test/v1?model=x"
        assert len(result.warnings) == 2

    def test_sanitize_base_url_strip_mode(self) -> None:
        assert (
            sanitize_base_url("https://u:p@api.example.test/v1", mode="strip")
            == "https://api.example.test/v1"
        )


def test_credential_query_param_set_is_lowercase() -> None:
    assert all(key == key.lower() for key in CREDENTIAL_QUERY_PARAMS)


class TestSchemaAdoption:
    """Each provider write schema rejects credential-bearing addresses."""

    def test_model_config_create_rejects_userinfo(self) -> None:
        from pydantic import ValidationError

        from app.schemas.agents import ModelConfigCreate

        with pytest.raises(ValidationError):
            ModelConfigCreate(
                display_name="x",
                provider_type="openai",
                api_base_url="https://user:pass@api.example.test/v1",
            )

    def test_model_config_update_rejects_credential_query(self) -> None:
        from pydantic import ValidationError

        from app.schemas.agents import ModelConfigUpdate

        with pytest.raises(ValidationError):
            ModelConfigUpdate(api_base_url="https://api.example.test/v1?api_key=abc")

    def test_decision_provider_rejects_userinfo(self) -> None:
        from pydantic import ValidationError

        from app.schemas.system_one import SystemOneProviderCreate

        with pytest.raises(ValidationError):
            SystemOneProviderCreate(
                display_name="x",
                base_url="https://user:pass@api.example.test/v1",
                api_key="sk-test",
            )

    def test_mcp_server_create_rejects_userinfo(self) -> None:
        from pydantic import ValidationError

        from app.schemas.mcp_hub import McpServerCreate

        with pytest.raises(ValidationError):
            McpServerCreate(
                name="server",
                slug="server",
                base_url="https://user:pass@mcp.example.test",
            )

    def test_ordinary_urls_are_accepted(self) -> None:
        from app.schemas.mcp_hub import McpServerCreate

        server = McpServerCreate(
            name="server",
            slug="server",
            base_url="http://mcp.example.test:8080/mcp?transport=sse",
        )
        assert server.base_url == "http://mcp.example.test:8080/mcp?transport=sse"
