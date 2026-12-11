"""Derived availability for the platform email integration.

Availability is a **pure function of stored facts** — there is deliberately no
stored status column and no code path that can assert a health claim.  The
resolver applies the documented precedence in order and stops at the first
match:

1. no integration row → ``not_configured``;
2. row exists but ``enabled`` is false → ``not_configured`` (short-circuits
   before send history: a disabled integration never reports ``working``);
3. enabled and the latest terminal attempt succeeded → ``working``;
4. enabled and the latest terminal attempt failed → ``failing``;
5. enabled and no terminal attempt (or only a ``pending`` one) →
   ``configured_unverified``.

Terminal attempts are ordered by completion time (``delivered_at`` falling back
to ``created_at``), newest first; at an equal timestamp the **failed** attempt
wins (the conservative reading).  Only attempts belonging to the **current**
integration count, so attempts recorded while no integration existed (or while
it was disabled) — which carry a null integration reference — cannot make a
fresh integration look failing.

This single function is used by the platform settings view and every
visitor-facing availability read so the operator and the visitor see the same
fact.

A configuration change that **resets the health facts** (provider family,
sender or credential change) clears both health timestamps.  While both are
empty the integration reports ``configured_unverified``: attempts recorded under
the previous configuration cannot colour the new one, and only a fresh
terminal attempt (which stamps the health facts again) can earn ``working`` or
``failing``.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.platform_email_delivery import (
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import PlatformEmailIntegration
from app.services.email.platform_email_repository import (
    PlatformEmailIntegrationRepository,
)


class PlatformEmailAvailability(str, enum.Enum):
    """Closed four-value availability vocabulary."""

    not_configured = "not_configured"
    configured_unverified = "configured_unverified"
    working = "working"
    failing = "failing"


#: One stable, deployment-level reason why self-serve registration is closed.
#: Callers must not invent their own wording: the probe, the refusal and every
#: visitor-facing surface use exactly this vocabulary.
class RegistrationUnavailableReason(str, enum.Enum):
    """Why registration is closed, derived from the same availability fact."""

    not_configured = "not_configured"
    failing = "failing"


#: The single honest message shown for every visitor when the gate is closed.
REGISTRATION_UNAVAILABLE_MESSAGE = (
    "Self-serve registration is unavailable because verification email cannot "
    "be sent right now. Please try again later, or contact your administrator "
    "to have an account created."
)


class RegistrationUnavailableError(Exception):
    """Typed deployment-level refusal raised before any registration write.

    Carries the single stable reason code and its one visitor-facing message;
    ``status_code`` maps to an HTTP 503 (the deployment cannot currently send
    verification mail).
    """

    def __init__(
        self,
        reason: RegistrationUnavailableReason,
        message: str = REGISTRATION_UNAVAILABLE_MESSAGE,
        *,
        status_code: int = 503,
    ) -> None:
        self.reason = reason
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class PlatformEmailAvailabilityView:
    """Derived availability plus the facts it is derived from."""

    status: PlatformEmailAvailability
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_failure_reason: str | None = None
    last_tested_at: datetime | None = None

    @property
    def is_configured(self) -> bool:
        """True when an enabled integration can send (not ``not_configured``)."""
        return self.status is not PlatformEmailAvailability.not_configured

    @property
    def is_working(self) -> bool:
        return self.status is PlatformEmailAvailability.working

    @property
    def is_failing(self) -> bool:
        return self.status is PlatformEmailAvailability.failing


async def _latest_terminal_attempt(
    db: AsyncSession,
    integration_id: object,
) -> PlatformEmailDelivery | None:
    """The newest terminal attempt belonging to *integration_id*."""
    completion = func.coalesce(
        PlatformEmailDelivery.delivered_at,
        PlatformEmailDelivery.created_at,
    )
    failure_first = case(
        (
            PlatformEmailDelivery.status
            == PlatformEmailDeliveryStatus.failed,
            0,
        ),
        else_=1,
    )
    stmt = (
        select(PlatformEmailDelivery)
        .where(
            PlatformEmailDelivery.integration_id == integration_id,
            PlatformEmailDelivery.status.in_(
                (
                    PlatformEmailDeliveryStatus.delivered,
                    PlatformEmailDeliveryStatus.failed,
                )
            ),
        )
        .order_by(
            completion.desc(),
            failure_first.asc(),
            PlatformEmailDelivery.created_at.desc(),
        )
        .limit(1)
        # Force fresh column values: delivery attempts may have been closed by
        # Core UPDATEs in this same session (test-send, lifecycle sends), and a
        # stale identity-map row would report the pre-close ``pending`` status.
        .execution_options(populate_existing=True)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def resolve_platform_email_availability(
    db: AsyncSession,
    integration: PlatformEmailIntegration | None = None,
) -> PlatformEmailAvailabilityView:
    """Resolve the derived availability for the singleton integration."""
    if integration is None:
        integration = await PlatformEmailIntegrationRepository(
            db
        ).get_integration(with_properties=False)

    if integration is None:
        return PlatformEmailAvailabilityView(
            PlatformEmailAvailability.not_configured
        )

    facts = {
        "last_success_at": integration.last_success_at,
        "last_failure_at": integration.last_failure_at,
        "last_failure_reason": integration.last_failure_reason,
        "last_tested_at": integration.last_tested_at,
    }

    if not integration.enabled:
        # Short-circuit: a disabled integration keeps its configuration but
        # never reports a health claim — the product must not imply mail goes
        # out.
        return PlatformEmailAvailabilityView(
            PlatformEmailAvailability.not_configured,
            **facts,
        )

    # A configuration change that resets the health facts clears both
    # timestamps (a provider-family, sender or credential change).  "No success
    # and no failure fact since the reset" means nothing has been proven since
    # the integration was reconfigured: attempts recorded under the previous
    # configuration must not colour the new one.
    if integration.last_success_at is None and integration.last_failure_at is None:
        return PlatformEmailAvailabilityView(
            PlatformEmailAvailability.configured_unverified,
            **facts,
        )

    latest = await _latest_terminal_attempt(db, integration.id)
    if latest is None:
        # No attempt row is visible (for example a historical record); the
        # write-through health facts are still authoritative.
        if integration.last_failure_at is not None and (
            integration.last_success_at is None
            or integration.last_failure_at >= integration.last_success_at
        ):
            return PlatformEmailAvailabilityView(
                PlatformEmailAvailability.failing,
                **facts,
            )
        return PlatformEmailAvailabilityView(
            PlatformEmailAvailability.working,
            **facts,
        )
    completion = latest.delivered_at or latest.created_at
    if latest.status == PlatformEmailDeliveryStatus.delivered:
        return PlatformEmailAvailabilityView(
            PlatformEmailAvailability.working,
            **{**facts, "last_success_at": completion},
        )

    return PlatformEmailAvailabilityView(
        PlatformEmailAvailability.failing,
        **{
            **facts,
            "last_failure_at": completion,
            "last_failure_reason": latest.error or facts["last_failure_reason"],
        },
    )


# ── Registration admission predicate (6.1) ───────────────────────────────────


def is_registration_available(
    availability: PlatformEmailAvailability | PlatformEmailAvailabilityView,
) -> bool:
    """True when self-serve registration is open for this deployment.

    Open only when the integration is configured, ``enabled`` and not derivably
    failing — i.e. ``working`` or ``configured_unverified``.  ``not_configured``
    (absent or disabled) and ``failing`` are closed.  This reads the exact fact
    the settings surface and every visitor-facing read use; there is no second
    source and no cached flag.
    """
    status = (
        availability.status
        if isinstance(availability, PlatformEmailAvailabilityView)
        else availability
    )
    return status in (
        PlatformEmailAvailability.working,
        PlatformEmailAvailability.configured_unverified,
    )


def registration_unavailable_reason(
    availability: PlatformEmailAvailability,
) -> RegistrationUnavailableReason | None:
    """The stable refusal reason for a closed gate, or ``None`` when open."""
    if is_registration_available(availability):
        return None
    if availability is PlatformEmailAvailability.failing:
        return RegistrationUnavailableReason.failing
    return RegistrationUnavailableReason.not_configured


async def require_registration_email_available(
    db: AsyncSession,
    integration: PlatformEmailIntegration | None = None,
) -> PlatformEmailAvailabilityView:
    """Enforce the registration gate **before any write**.

    Resolves the derived availability and raises
    :class:`RegistrationUnavailableError` (one stable deployment-level reason
    and message) when registration is closed.  Returns the availability view
    when the gate is open.  A direct service call therefore cannot bypass a
    closed sign-up form.
    """
    availability = await resolve_platform_email_availability(db, integration)
    if not is_registration_available(availability):
        reason = registration_unavailable_reason(
            availability.status
        ) or RegistrationUnavailableReason.not_configured
        raise RegistrationUnavailableError(reason)
    return availability
