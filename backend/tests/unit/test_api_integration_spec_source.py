"""Unit tests for URL-based specification retrieval helpers."""
from __future__ import annotations

import httpx
import pytest

from app.services.api_integration import spec_source
from app.services.api_integration.spec_source import (
    SpecFetchError,
    detect_spec_format,
    fetch_spec_from_url,
    normalize_spec_url,
)


def test_normalize_spec_url_validation():
    assert normalize_spec_url(" https://example.test/openapi.json ") == (
        "https://example.test/openapi.json"
    )
    with pytest.raises(SpecFetchError) as exc:
        normalize_spec_url("ftp://example.test/openapi.json")
    assert exc.value.code == "invalid_url"
    with pytest.raises(SpecFetchError) as exc2:
        normalize_spec_url("https://user:pass@example.test/openapi.json")
    assert exc2.value.code == "unsafe_url"
    with pytest.raises(SpecFetchError) as exc3:
        normalize_spec_url("https://example.test/openapi.json?api_key=secret")
    assert exc3.value.code == "unsafe_url"


def test_detect_spec_format():
    assert detect_spec_format('{"openapi":"3.0.0"}') .value == "json"
    assert detect_spec_format("openapi: 3.0.0\n") .value == "yaml"
    assert detect_spec_format("{}", url="https://x.test/spec.yaml").value == "yaml"


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


class _FakeAsyncClient:
    def __init__(self, response, *, exc=None):
        self.response = response
        self.exc = exc

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None):
        if self.exc is not None:
            raise self.exc
        return self.response


@pytest.mark.asyncio
async def test_fetch_spec_from_url_success_and_failures(monkeypatch):
    def factory_ok(*args, **kwargs):
        return _FakeAsyncClient(
            _FakeResponse(
                200,
                text='{"openapi":"3.0.0"}',
                headers={"content-type": "application/json"},
            )
        )

    monkeypatch.setattr(spec_source.httpx, "AsyncClient", factory_ok)
    fetched = await fetch_spec_from_url("https://example.test/openapi.json")
    assert fetched.source_url == "https://example.test/openapi.json"
    assert fetched.source_format.value == "json"
    assert fetched.content.startswith('{"openapi"')

    def factory_redirect(*args, **kwargs):
        return _FakeAsyncClient(_FakeResponse(302, text="", headers={}))

    monkeypatch.setattr(spec_source.httpx, "AsyncClient", factory_redirect)
    with pytest.raises(SpecFetchError) as exc:
        await fetch_spec_from_url("https://example.test/openapi.json")
    assert exc.value.code == "spec_fetch_redirect"

    def factory_error(*args, **kwargs):
        return _FakeAsyncClient(
            _FakeResponse(404, text="not found"), exc=None
        )

    monkeypatch.setattr(spec_source.httpx, "AsyncClient", factory_error)
    with pytest.raises(SpecFetchError) as exc2:
        await fetch_spec_from_url("https://example.test/openapi.json")
    assert exc2.value.code == "spec_fetch_http_error"
