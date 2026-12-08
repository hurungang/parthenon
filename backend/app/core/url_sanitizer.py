"""Shared URL sanitiser for configured base addresses.

A configured base address (MCP server ``base_url``, model provider
``api_base_url``, decision provider ``base_url``) must never carry a second,
unprotected copy of a credential. Two credential shapes are detected:

1. **userinfo** — ``scheme://user:pass@host`` (RFC 3986 userinfo);
2. **credential-bearing query parameters** — for example
   ``?password=...``, ``?token=...``, ``?api_key=...``, ``?sig=...``.

Two modes exist:

``reject`` (default; used by every API write)
    Raise :class:`UnsafeURLError` with an actionable message so the caller can
    return a structured validation error. Nothing is persisted.

``strip`` (migration / backfill)
    Remove the userinfo and credential query parameters and return the clean
    URL plus a list of warnings describing what was removed. Used by the
    operator backfill so legacy rows can be normalised without rejecting the
    whole row.

Ordinary URLs (no userinfo, no credential query parameters) are returned
byte-for-byte unchanged. The helper is deliberately dependency-free apart from
the standard library so it is safe to import from schemas, services, and CLI
commands.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

#: Query-parameter names treated as credential-bearing (case-insensitive).
CREDENTIAL_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "clientsecret",
        "token",
        "access_token",
        "refreshtoken",
        "refresh_token",
        "api_key",
        "apikey",
        "api-key",
        "private_key",
        "privatekey",
        "auth",
        "authorization",
        "credential",
        "credentials",
        "sig",
        "signature",
    }
)

#: Valid modes for :func:`reject_or_strip_embedded_credentials`.
MODE_REJECT = "reject"
MODE_STRIP = "strip"
_VALID_MODES = frozenset({MODE_REJECT, MODE_STRIP})


class UnsafeURLError(ValueError):
    """Raised when a base address embeds a credential and mode is ``reject``."""


@dataclass(frozen=True, slots=True)
class SanitizedURL:
    """Result of a strip-mode sanitisation.

    ``warnings`` names what was removed (never the credential value itself).
    """

    url: str
    warnings: tuple[str, ...] = ()

    def __bool__(self) -> bool:  # convenience: truthy when changed
        return bool(self.warnings)


def _has_userinfo(parts: urllib.parse.SplitResult) -> bool:
    netloc = parts.netloc
    return "@" in netloc


def _strip_userinfo(parts: urllib.parse.SplitResult) -> urllib.parse.SplitResult:
    """Remove the userinfo component, preserving host/port casing exactly."""
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return parts._replace(netloc=netloc)


def _credential_query_keys(query: str) -> list[str]:
    """Return the credential-bearing query keys present in ``query``."""
    if not query:
        return []
    found: list[str] = []
    for key, _value in urllib.parse.parse_qsl(query, keep_blank_values=True):
        if key.lower() in CREDENTIAL_QUERY_PARAMS and key not in found:
            found.append(key)
    return found


def _strip_credential_query(query: str) -> str:
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return urllib.parse.urlencode(
        [(k, v) for k, v in pairs if k.lower() not in CREDENTIAL_QUERY_PARAMS]
    )


def _split(value: str) -> urllib.parse.SplitResult | None:
    """Split a value, returning ``None`` when it is not a parseable URL.

    A value with no scheme or no network location is treated as "not a URL"
    and is returned unchanged by the sanitiser (ordinary non-URL strings used
    in tests and legacy rows must not be rewritten).
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    if not parts.scheme or not parts.netloc:
        return None
    return parts


def reject_or_strip_embedded_credentials(
    value: str,
    *,
    mode: str = MODE_REJECT,
) -> SanitizedURL:
    """Detect credentials embedded in a URL and reject or strip them.

    Args:
        value: The URL to inspect.
        mode: ``"reject"`` (default) raises :class:`UnsafeURLError` when a
            credential is found; ``"strip"`` removes it and returns warnings.

    Returns:
        A :class:`SanitizedURL` whose ``url`` is the original value when no
        credential is found, or the sanitised value in strip mode.

    Raises:
        UnsafeURLError: in reject mode when userinfo or a credential query
            parameter is present. The message names the offending shape but
            never echoes the credential value.
        ValueError: when ``mode`` is not one of ``reject``/``strip``.
    """
    if mode not in _VALID_MODES:
        raise ValueError(f"unknown URL sanitation mode: {mode!r}")

    parts = _split(value)
    if parts is None:
        return SanitizedURL(url=value)

    has_userinfo = _has_userinfo(parts)
    credential_keys = _credential_query_keys(parts.query)
    if not has_userinfo and not credential_keys:
        return SanitizedURL(url=value)

    if mode == MODE_REJECT:
        problems: list[str] = []
        if has_userinfo:
            problems.append("a username/password (userinfo) component")
        if credential_keys:
            problems.append(
                "a credential-bearing query parameter ("
                + ", ".join(sorted(credential_keys))
                + ")"
            )
        raise UnsafeURLError(
            "Base address must not embed credentials: it contains "
            + " and ".join(problems)
            + ". Remove the credential from the URL and store it in the "
            "dedicated secret field instead."
        )

    # strip mode
    warnings: list[str] = []
    sanitized = parts
    if has_userinfo:
        sanitized = _strip_userinfo(parts)
        warnings.append("removed embedded username/password (userinfo) from base address")
    if credential_keys:
        sanitized = sanitized._replace(
            query=_strip_credential_query(sanitized.query)
        )
        warnings.append(
            "removed credential-bearing query parameter(s): "
            + ", ".join(sorted(credential_keys))
        )
    return SanitizedURL(url=urllib.parse.urlunsplit(sanitized), warnings=tuple(warnings))


def sanitize_base_url(value: str, *, mode: str = MODE_REJECT) -> str:
    """Return a credential-free base address.

    Rejects (default) or strips embedded credentials. Ordinary URLs are
    returned unchanged. See :func:`reject_or_strip_embedded_credentials`.
    """
    return reject_or_strip_embedded_credentials(value, mode=mode).url


def strip_embedded_credentials(value: str) -> SanitizedURL:
    """Convenience wrapper for strip mode (migration / backfill helper)."""
    return reject_or_strip_embedded_credentials(value, mode=MODE_STRIP)
