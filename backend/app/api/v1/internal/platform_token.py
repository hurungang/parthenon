"""Internal platform-token validation — mTLS-protected, called by Communication Hub.

Communication Hub validates the user's platform-account token on its ``/mcp*``
surface (``oauth_bearer_auth.py``) and on the management-tool bridge
(``tool_routing.py``) but has **no database access** (top-priority rule: only
Control Center connects to the database).  The credential-generation check that
invalidates tokens after a password reset/change needs the stored generation,
so the hub delegates the whole platform-token check here:

1. Control Center validates the HS256 signature and platform claims;
2. Control Center compares the token's ``credential_version`` claim with
   ``PlatformUser.credential_version`` (the account-wide invalidation point);
3. the validated claims (or a rejection reason) are returned.

The response is ``200`` for both outcomes — the hub must be able to tell
"Control Center says this token is stale" from "Control Center was
unreachable".  An unreachable Control Center is a rejection at the hub
(fail closed); it must never be read as acceptance.

The presented token is never logged and never persisted.  OIDC tokens keep
their existing hub-local path and never reach this route.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import require_service_certificate
from app.db.session import DbSession
from app.services.tenancy.platform_account_auth_service import (
    validate_platform_account_token,
    validate_platform_token_with_generation,
)

logger = logging.getLogger(__name__)

InternalPlatformTokenRouter = APIRouter(prefix="/internal/auth", tags=["internal"])


class PlatformTokenValidateRequest(BaseModel):
    """The raw platform-issued token presented to Communication Hub."""

    token: str = Field(..., min_length=1)


class PlatformTokenValidateResponse(BaseModel):
    """Validation verdict: claims on success, a reason on rejection."""

    valid: bool
    claims: dict[str, Any] | None = None
    reason: str | None = Field(
        default=None,
        description="invalid_token | stale_credential_generation",
    )


@InternalPlatformTokenRouter.post(
    "/validate-platform-token",
    response_model=PlatformTokenValidateResponse,
    dependencies=[Depends(require_service_certificate)],
)
async def validate_platform_token_internal(
    body: PlatformTokenValidateRequest,
    db: DbSession,
) -> PlatformTokenValidateResponse:
    """Validate a platform-issued token including its credential generation.

    Returns the token's claims when it is a valid platform token minted at the
    account's current generation.  A stale generation (password reset/change
    since the token was minted), an invalid signature, or a missing account is
    a rejection.  Reasons are coarse and carry no token material.
    """
    claims = validate_platform_account_token(body.token)
    if claims is None:
        logger.info(
            "Internal platform-token validation rejected: signature/claim check failed"
        )
        return PlatformTokenValidateResponse(valid=False, reason="invalid_token")

    if not await validate_platform_token_with_generation(db, claims):
        logger.info(
            "Internal platform-token validation rejected: stale credential generation"
        )
        return PlatformTokenValidateResponse(
            valid=False, reason="stale_credential_generation"
        )

    return PlatformTokenValidateResponse(valid=True, claims=claims)
