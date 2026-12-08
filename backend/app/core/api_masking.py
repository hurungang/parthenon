"""Shared API masking helpers for credential-bearing responses.

Every surface that returns a credential-bearing object must disclose *only*
a configured / not-configured indicator — never the stored secret, a masked
fragment of it, or its envelope ciphertext. This module is the single place
that decides what a credential surface may return so no router re-implements
its own ad-hoc masking.

Two primitives are exported:

:func:`configured_indicator`
    Turn a stored protected value (envelope ciphertext, legacy ciphertext,
    plaintext, or ``None``) into the boolean "a credential is configured".
:func:`strip_secret_keys`
    Deep-copy a mapping (or list of mappings) without secret/ciphertext
    keys, so a response body can never leak an ``api_key``,
    ``client_secret``, ``encrypted_*`` column, ``token`` or ``password``.

Both are pure and side-effect free; neither imports the database or the
credential vault.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: Key fragments that mark a dict value as a secret or a protected copy of one.
#: Matched case-insensitively against the whole key, so ``client_secret``,
#: ``oauth_client_secret``, ``encrypted_api_key`` and ``api_key`` all match.
_SECRET_KEY_FRAGMENTS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "id_token",
    "token_hash",
    "key_hash",
    "private_key",
    "authorization",
    "credentials",
    "encrypted_",
)


def is_secret_key(key: object) -> bool:
    """True when *key* names a secret or a protected copy of one.

    Ordinary non-secret OAuth parameters (``client_id``, ``token_endpoint``,
    ``authorization_endpoint``) are deliberately **not** matched: only exact
    credential-shaped fragments count.
    """
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    if lowered.startswith("has_"):
        # Boolean configured indicators are response-safe by construction.
        return False
    if lowered.startswith(("is_", "num_", "total_", "secrets_")):
        # Counts, statuses, and summaries about secrets are not secrets.
        return False
    if lowered.endswith(
        ("_count", "_configured", "_reprotected", "_indicator", "_status")
    ):
        return False
    if lowered in ("authorization_url", "token_url", "token_endpoint"):
        # URLs that merely *name* a token are non-secret parameters.
        return False
    if lowered.endswith(("_url", "_endpoint", "_uri")):
        # Discovery parameters (authorization_endpoint, token_endpoint, ...)
        # are non-secret even when their name mentions authorization/token.
        return False
    return any(fragment in lowered for fragment in _SECRET_KEY_FRAGMENTS)


def configured_indicator(value: Any) -> bool:
    """Return the configured/not-configured indicator for a stored value.

    A non-empty envelope, legacy ciphertext, or plaintext means "configured".
    ``None``, empty strings, and empty containers mean "not configured".
    The indicator is a pure bool — it never echoes any character of *value*.
    """
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (bytes, bytearray)):
        return bool(value)
    if isinstance(value, (Mapping, Sequence, set)):
        return len(value) > 0
    return bool(value)


def strip_secret_keys(data: Any) -> Any:
    """Return a copy of *data* with secret/ciphertext keys removed.

    Nested mappings and sequences are processed recursively. Non-mapping
    values are returned unchanged. This is a *strip* (keys are dropped, not
    masked) so a caller can serialise the result without further care.
    """
    if isinstance(data, Mapping):
        return {
            key: strip_secret_keys(value)
            for key, value in data.items()
            if not is_secret_key(key)
        }
    if isinstance(data, list):
        return [strip_secret_keys(item) for item in data]
    if isinstance(data, tuple):
        return tuple(strip_secret_keys(item) for item in data)
    return data


def secret_indicators(
    data: Mapping[str, Any],
    *,
    indicator_fields: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return boolean indicators for the secret keys present in *data*.

    ``indicator_fields`` maps a secret key to the indicator field name to
    emit (for example ``{"client_secret": "has_client_secret"}``). Keys
    without an explicit mapping get ``has_<key>``.
    """
    mapping = dict(indicator_fields or {})
    indicators: dict[str, Any] = {}
    for key, value in data.items():
        if not is_secret_key(key):
            continue
        field = mapping.get(key, f"has_{key}")
        indicators[field] = configured_indicator(value)
    return indicators


def sanitize_credential_payload(
    data: Mapping[str, Any],
    *,
    indicator_fields: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Strip secret keys and add configured indicators in one step."""
    clean = strip_secret_keys(data)
    assert isinstance(clean, dict)  # helper contract: mapping in -> dict out
    clean.update(secret_indicators(data, indicator_fields=indicator_fields))
    return clean
