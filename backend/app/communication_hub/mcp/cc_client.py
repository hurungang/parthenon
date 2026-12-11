"""mTLS-authenticated HTTP client helper for Communication Hub → Control Center calls.

The Communication Hub has no direct database access. Every call this package
makes to Control Center is authenticated with the CH service certificate
(over HTTPS) or a client-certificate header (development fallback), mirroring
the existing internal tool-routing and skill-resolution code paths.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from app.core.internal_http import internal_httpx_client
from app.core.ssl_context import get_ssl_context

logger = logging.getLogger(__name__)

#: CC-internal platform-token validation (signature + credential generation).
_PLATFORM_TOKEN_VALIDATE_PATH = "/api/v1/internal/auth/validate-platform-token"

#: Claim marking a platform-issued (email + password) account token.
_PLATFORM_ACCOUNT_CLAIM = "platform_account"


def get_control_center_url() -> str:
    """Return the Control Center base URL without a trailing slash."""
    return os.environ.get("CONTROL_CENTER_URL", "").rstrip("/")


def has_platform_account_marker(token: str) -> bool:
    """Whether a JWT carries the platform-account marker (UNVERIFIED read).

    Only a routing hint — the token is not authenticated by this check.  Used
    to decide whether the local OIDC path should fall through to Control
    Center's platform-token validation.  Never trust the value for
    authorization.
    """
    try:
        from jose import jwt

        claims = jwt.get_unverified_claims(token)
    except Exception:  # noqa: BLE001 — not a decodable JWT
        return False
    return bool(claims.get(_PLATFORM_ACCOUNT_CLAIM))


async def validate_platform_token_via_control_center(
    request: Any, token: str
) -> dict[str, Any] | None:
    """Validate a platform-issued token at Control Center; None = reject.

    The hub holds no database connection, so the credential-generation check
    (and the signature check) happen at Control Center.  Failure semantics are
    **fail closed**: an unreachable/unconfigured Control Center, a non-200
    response, or a ``valid: false`` verdict all return ``None`` — a platform
    token is never accepted just because the validator could not answer.

    Uses ``internal_httpx_client`` (the single approved egress factory) so the
    verified tenant header set is forwarded automatically; no hand-built
    client, no hand-merged tenant headers.  The token is never logged.
    """
    cc_base = get_control_center_url()
    if not cc_base:
        logger.error(
            "Platform token validation: CONTROL_CENTER_URL not configured — rejecting"
        )
        return None
    try:
        client_kwargs, headers = build_cc_client(request, cc_base)
        async with internal_httpx_client(**client_kwargs) as client:
            response = await client.post(
                f"{cc_base}{_PLATFORM_TOKEN_VALIDATE_PATH}",
                json={"token": token},
                headers=headers,
            )
        if response.status_code != 200:
            logger.warning(
                "Platform token validation: CC returned HTTP %d — rejecting",
                response.status_code,
            )
            return None
        payload = response.json()
        if not payload.get("valid"):
            logger.info(
                "Platform token validation rejected by CC: %s",
                payload.get("reason") or "unspecified",
            )
            return None
        claims = payload.get("claims")
        if not isinstance(claims, dict):
            logger.warning(
                "Platform token validation: CC returned no claims — rejecting"
            )
            return None
        return claims
    except Exception as exc:  # noqa: BLE001 — fail closed
        logger.error(
            "Platform token validation: CC call failed (%s) — rejecting",
            type(exc).__name__,
        )
        return None


def _allow_insecure_internal_fallback() -> bool:
    environment = os.environ.get("ENVIRONMENT", "").strip().lower()
    opt_in = os.environ.get("ALLOW_INSECURE_INTERNAL_CALL_FALLBACK", "").strip().lower()
    return environment == "development" and opt_in in {"1", "true", "yes", "on"}


def build_cc_client(request: Any, cc_base: str) -> tuple[dict[str, Any], dict[str, str]]:
    """Build transport kwargs and headers for an authenticated CH → CC call.

    Returns ``(client_kwargs, headers)`` suitable for ``httpx.AsyncClient``.
    Uses the CH service certificate when available; otherwise falls back to a
    development-only insecure path (explicitly opted in via env var).
    """
    cert_manager = getattr(request.app.state, "certificate_manager", None)
    client_kwargs: dict[str, Any] = {
        "timeout": 30.0,
        "verify": get_ssl_context(),
    }
    headers: dict[str, str] = {}

    if cert_manager and cert_manager.cert_path and cert_manager.key_path:
        if cc_base.startswith("https://"):
            client_kwargs["cert"] = (str(cert_manager.cert_path), str(cert_manager.key_path))
        else:
            cert_content = Path(cert_manager.cert_path).read_text()
            headers["X-Client-Certificate"] = cert_content.replace("\n", "\\n")
        return client_kwargs, headers

    if _allow_insecure_internal_fallback():
        logger.warning("MCP protocol server using insecure internal fallback (development only)")
        return client_kwargs, headers

    raise RuntimeError("Communication Hub service certificate is required for Control Center internal calls")
