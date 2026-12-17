"""Fetch OpenAPI specifications from a saved or user-supplied URL.

Used by the initial import and upgrade flows so administrators can point at a
hosted OpenAPI document (for example a vendor's published spec). The resolved
URL is stored on the version so future upgrades can retrieve the latest
document again.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

import httpx

from app.core.ssl_context import get_ssl_context
from app.core.url_sanitizer import UnsafeURLError, sanitize_base_url
from app.db.models.api_integration import ApiSpecSourceFormat

#: Maximum accepted specification size (bytes).
MAX_SPEC_BYTES = 5 * 1024 * 1024

#: Bounded timeout (seconds) for retrieving a specification URL.
_TIMEOUT_SECONDS = 20.0


class SpecFetchError(Exception):
    """Structured failure when a specification URL is invalid or unreachable."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "spec_fetch_error",
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code

    def to_detail(self) -> dict[str, object]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": [],
        }


@dataclass(frozen=True)
class FetchedSpec:
    content: str
    source_url: str
    source_format: ApiSpecSourceFormat


def normalize_spec_url(url: str | None) -> str:
    """Validate and normalise a specification URL.

    Requires an absolute ``http``/``https`` URL with no embedded credentials.
    """
    text = str(url or "").strip()
    if not text:
        raise SpecFetchError("Provide a specification URL.", code="missing_url")
    if len(text) > 2000:
        raise SpecFetchError(
            "The specification URL is too long (maximum 2000 characters).",
            code="invalid_url",
        )
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError as exc:
        raise SpecFetchError(
            "The specification URL is not a valid URL.", code="invalid_url"
        ) from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise SpecFetchError(
            "The specification URL must be an absolute http:// or https:// URL.",
            code="invalid_url",
        )
    try:
        return sanitize_base_url(text)
    except UnsafeURLError as exc:
        raise SpecFetchError(
            f"The specification URL must not embed credentials: {exc}",
            code="unsafe_url",
        ) from exc


def detect_spec_format(
    content: str,
    *,
    url: str | None = None,
    content_type: str | None = None,
) -> ApiSpecSourceFormat:
    """Best-effort JSON/YAML detection from content type, extension or body."""
    ct = (content_type or "").lower()
    path = urllib.parse.urlsplit(url or "").path.lower()
    if "yaml" in ct or path.endswith((".yaml", ".yml")):
        return ApiSpecSourceFormat.yaml
    if "json" in ct or path.endswith(".json"):
        return ApiSpecSourceFormat.json
    stripped = content.lstrip()
    return (
        ApiSpecSourceFormat.json
        if stripped.startswith(("{", "["))
        else ApiSpecSourceFormat.yaml
    )


async def fetch_spec_from_url(url: str) -> FetchedSpec:
    """Retrieve an OpenAPI document from a validated URL with bounded limits."""
    clean_url = normalize_spec_url(url)
    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT_SECONDS,
            verify=get_ssl_context(),
            follow_redirects=False,
        ) as client:
            response = await client.get(
                clean_url,
                headers={
                    "Accept": "application/json, application/yaml, text/yaml, */*"
                },
            )
    except httpx.TimeoutException as exc:
        raise SpecFetchError(
            "Timed out retrieving the specification from the URL.",
            code="spec_fetch_timeout",
        ) from exc
    except httpx.HTTPError as exc:
        # Do not include the raw exception (it may echo the URL).
        raise SpecFetchError(
            f"Could not retrieve the specification from the URL ({type(exc).__name__}).",
            code="spec_fetch_failed",
        ) from exc

    if response.status_code in (301, 302, 303, 307, 308):
        raise SpecFetchError(
            f"The specification URL redirected (HTTP {response.status_code}); "
            "provide the final URL.",
            code="spec_fetch_redirect",
        )
    if response.status_code >= 400:
        raise SpecFetchError(
            "Could not retrieve the specification from the URL "
            f"(HTTP {response.status_code}).",
            code="spec_fetch_http_error",
        )
    content = response.text
    if len(content.encode("utf-8")) > MAX_SPEC_BYTES:
        raise SpecFetchError(
            "The specification document is too large (maximum 5 MB).",
            code="spec_fetch_too_large",
        )
    if not content.strip():
        raise SpecFetchError(
            "The specification URL returned an empty document.",
            code="spec_fetch_empty",
        )
    return FetchedSpec(
        content=content,
        source_url=clean_url,
        source_format=detect_spec_format(
            content,
            url=clean_url,
            content_type=response.headers.get("content-type"),
        ),
    )
