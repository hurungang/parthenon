"""Account-lifecycle mail for platform-issued accounts.

Composes and sends the two password-lifecycle messages:

* :meth:`PlatformAccountMailService.send_reset_link` — the single-use reset
  link (the **only** place the raw token appears); consumer
  ``password_reset``;
* :meth:`PlatformAccountMailService.send_change_notice` — a no-link
  "your password changed" notice; consumer ``password_changed``.

Mail is delivered by :class:`~app.services.email.platform_mail_dispatcher.PlatformMailDispatcher`
over the singleton platform email integration.  This service deliberately does
**not** designate a root-tenant notification channel, does not call
``NotificationService``, and writes no ``NotificationLog``; the platform-scoped
``PlatformEmailDelivery`` record (which stores no body) is the delivery
evidence.  This supersedes the predecessor's root-tenant-channel design.

Outcome vocabulary
------------------
The dispatcher reports ``sent`` / ``unconfirmed`` / ``unavailable`` /
``failed``.  The lifecycle flows and their UI speak the predecessor's
``sent`` / ``unavailable`` / ``failed`` vocabulary, so this service maps:

===============  =====================================================
Dispatcher       Lifecycle outcome
===============  =====================================================
``sent``         ``sent``
``unconfirmed``  ``unconfirmed`` — honest "accepted, not confirmed" value
                 the UI renders distinctly (never silently promoted to
                 ``sent``)
``unavailable``  ``unavailable``
``failed``       ``failed``
(no attempt)     ``not_attempted`` — no account / throttled / no send
===============  =====================================================

Redaction
---------
The raw token and the reset link are never logged and never persisted:
the dispatcher delivery record has no body column, and this module logs only
the account id, consumer and outcome.  The message body is handed to the
provider in memory only.
"""
from __future__ import annotations

import enum
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models.platform_email_delivery import PlatformEmailConsumer
from app.db.models.platform_user import PlatformUser
from app.services.email.platform_mail_dispatcher import (
    PlatformMailDispatcher,
    PlatformMailOutcome,
    PlatformMailOutcomeStatus,
)

logger = logging.getLogger(__name__)

#: Frontend route that redeems a reset token (query parameter below).
RESET_LINK_PATH = "/reset-password"

#: Query-string parameter carrying the raw token on the reset page.
RESET_LINK_TOKEN_PARAM = "token"

RESET_EMAIL_SUBJECT = "Reset your Parthenon password"
PASSWORD_CHANGED_EMAIL_SUBJECT = "Your Parthenon password was changed"


class PasswordMailOutcome(str, enum.Enum):
    """Lifecycle-facing delivery outcome (see the module docstring mapping)."""

    sent = "sent"
    unconfirmed = "unconfirmed"
    unavailable = "unavailable"
    failed = "failed"
    not_attempted = "not_attempted"


_DISPATCHER_TO_LIFECYCLE: dict[PlatformMailOutcomeStatus, PasswordMailOutcome] = {
    PlatformMailOutcomeStatus.sent: PasswordMailOutcome.sent,
    # Preserved as its own honest value: a provider-accepted send with no
    # delivery confirmation must not be presented as a confirmed ``sent``.
    PlatformMailOutcomeStatus.unconfirmed: PasswordMailOutcome.unconfirmed,
    PlatformMailOutcomeStatus.unavailable: PasswordMailOutcome.unavailable,
    PlatformMailOutcomeStatus.failed: PasswordMailOutcome.failed,
}


@dataclass(frozen=True)
class PasswordMailResult:
    """The true outcome of one lifecycle mail attempt."""

    outcome: PasswordMailOutcome
    detail: str | None = None
    delivery_id: uuid.UUID | None = None

    @property
    def is_sent(self) -> bool:
        """``True`` for a confirmed or unconfirmed provider acceptance."""
        return self.outcome in (
            PasswordMailOutcome.sent,
            PasswordMailOutcome.unconfirmed,
        )

    @property
    def is_failure(self) -> bool:
        """``True`` for an attempted send that did not succeed."""
        return self.outcome in (
            PasswordMailOutcome.unavailable,
            PasswordMailOutcome.failed,
        )


def frontend_base_url() -> str:
    """The configured browser-facing origin, without a trailing slash."""
    return (get_settings().frontend_base_url or "").rstrip("/")


def build_reset_link(raw_token: str) -> str:
    """Build the absolute single-use reset link handed to the provider.

    The base URL comes from ``settings.frontend_base_url``
    (``FRONTEND_BASE_URL``, defaulting to the Vite dev server).  The raw token
    is URL-quoted and never logged.
    """
    token = quote(raw_token, safe="")
    return (
        f"{frontend_base_url()}{RESET_LINK_PATH}"
        f"?{RESET_LINK_TOKEN_PARAM}={token}"
    )


def compose_reset_message(
    *,
    recipient_email: str,
    raw_token: str,
    ttl_minutes: int,
) -> tuple[str, str]:
    """Return ``(subject, body)`` for the reset-link mail.

    Plain text, no user-supplied content beyond the account's own address, no
    workspace/tenant enumeration detail.
    """
    link = build_reset_link(raw_token)
    body = (
        "We received a request to reset the password for the Parthenon "
        f"account {recipient_email}.\n\n"
        "Open this link to choose a new password:\n"
        f"{link}\n\n"
        f"This link can be used once and expires in {ttl_minutes} minutes.\n\n"
        "If you did not request a password reset, you can ignore this email "
        "— your password will not change.\n\n"
        "Parthenon"
    )
    return RESET_EMAIL_SUBJECT, body


def compose_change_notice(*, recipient_email: str) -> tuple[str, str]:
    """Return ``(subject, body)`` for the no-link password-changed notice.

    Carries no link, token, password or credential material, and no workspace
    enumeration detail.
    """
    body = (
        "The password for the Parthenon account "
        f"{recipient_email} was just changed.\n\n"
        "Sessions signed in with the previous password are no longer valid. "
        "If you made this change, no further action is needed.\n\n"
        "If you did not make this change, reset your password immediately and "
        "contact your administrator.\n\n"
        "Parthenon"
    )
    return PASSWORD_CHANGED_EMAIL_SUBJECT, body


class PlatformAccountMailService:
    """Composes and sends password-lifecycle mail via the platform dispatcher."""

    def __init__(
        self,
        dispatcher_factory: Callable[[AsyncSession], PlatformMailDispatcher]
        | None = None,
    ) -> None:
        # Injection seam for focused tests; production resolves the dispatcher
        # against the caller's session.
        self._dispatcher_factory = dispatcher_factory or PlatformMailDispatcher

    def _dispatcher(self, db: AsyncSession) -> PlatformMailDispatcher:
        return self._dispatcher_factory(db)

    def _to_result(self, outcome: PlatformMailOutcome) -> PasswordMailResult:
        return PasswordMailResult(
            outcome=_DISPATCHER_TO_LIFECYCLE.get(
                outcome.status, PasswordMailOutcome.failed
            ),
            detail=outcome.error,
            delivery_id=outcome.delivery_id,
        )

    async def send_reset_link(
        self,
        db: AsyncSession,
        *,
        account: PlatformUser,
        raw_token: str,
        ttl_minutes: int,
        request_id: uuid.UUID | None = None,
    ) -> PasswordMailResult:
        """Send the reset-link mail; ``request_id`` is the delivery correlation."""
        subject, body = compose_reset_message(
            recipient_email=account.email,
            raw_token=raw_token,
            ttl_minutes=ttl_minutes,
        )
        outcome = await self._dispatcher(db).send(
            consumer=PlatformEmailConsumer.password_reset,
            recipient=account.email,
            subject=subject,
            body=body,
            platform_user_id=account.id,
            correlation_id=request_id,
        )
        result = self._to_result(outcome)
        # Never log the body, link or token — only the account and the outcome.
        logger.info(
            "password_reset mail account_id=%s outcome=%s delivery_id=%s",
            account.id,
            result.outcome.value,
            result.delivery_id,
        )
        return result

    async def send_change_notice(
        self,
        db: AsyncSession,
        *,
        account: PlatformUser,
    ) -> PasswordMailResult:
        """Send the no-link password-changed notice; never blocks the change."""
        subject, body = compose_change_notice(recipient_email=account.email)
        outcome = await self._dispatcher(db).send(
            consumer=PlatformEmailConsumer.password_changed,
            recipient=account.email,
            subject=subject,
            body=body,
            platform_user_id=account.id,
            correlation_id=None,
        )
        result = self._to_result(outcome)
        logger.info(
            "password_changed mail account_id=%s outcome=%s delivery_id=%s",
            account.id,
            result.outcome.value,
            result.delivery_id,
        )
        return result
