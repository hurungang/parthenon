"""The single outbound entry point for platform email.

:class:`PlatformMailDispatcher` resolves the singleton integration, decrypts the
credential **only for this call**, sends exactly one message through the reused
provider implementation, writes exactly one ``PlatformEmailDelivery`` record and
updates the integration's health facts.  It creates no ``NotificationChannel``,
no recipient group, no ``NotificationLog`` and resolves no tenant.

Every failure mode (not configured, disabled, decryption failure, unknown
provider family, provider exception) is a **returned outcome**, never an
exception escaping into the caller.

The dispatcher does not commit: the caller owns the transaction so a lifecycle
send and its delivery evidence commit together.
"""
from __future__ import annotations

import enum
import logging
import uuid
from dataclasses import dataclass

from opentelemetry import trace
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.log_redaction import redact_text
from app.db.models.platform_email_delivery import PlatformEmailConsumer
from app.db.models.platform_email_integration import PlatformEmailIntegration
from app.services.email.platform_email_delivery_service import (
    PlatformEmailDeliveryService,
)
from app.services.email.platform_email_providers import (
    UnsupportedPlatformEmailProviderError,
    build_provider_properties,
    select_platform_email_provider,
)
from app.services.email.platform_email_repository import (
    PlatformEmailIntegrationRepository,
)
from app.services.email.platform_email_secrets import decrypt_integration_property
from app.services.tenancy.platform_account_auth_service import normalize_email

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

_MAX_REPORTED_ERROR_LENGTH = 500


class PlatformMailOutcomeStatus(str, enum.Enum):
    """Typed send result.  ``unconfirmed`` is reserved for provider-accepted
    sends that carry no delivery confirmation."""

    sent = "sent"
    unconfirmed = "unconfirmed"
    unavailable = "unavailable"
    failed = "failed"


@dataclass(frozen=True)
class PlatformMailOutcome:
    """Typed result of one platform mail attempt."""

    status: PlatformMailOutcomeStatus
    error: str | None = None
    delivery_id: uuid.UUID | None = None
    provider: str | None = None

    @property
    def sent(self) -> bool:
        return self.status is PlatformMailOutcomeStatus.sent


def _safe_reason(message: str | None) -> str | None:
    if not message:
        return None
    return redact_text(message)[:_MAX_REPORTED_ERROR_LENGTH]


class PlatformMailDispatcher:
    """Resolve → decrypt → send once → record → report the true outcome."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db
        self._repo = PlatformEmailIntegrationRepository(db)
        self._delivery = PlatformEmailDeliveryService(db)

    async def send(
        self,
        *,
        consumer: PlatformEmailConsumer,
        recipient: str,
        subject: str,
        body: str,
        platform_user_id: uuid.UUID | None = None,
        correlation_id: uuid.UUID | None = None,
    ) -> PlatformMailOutcome:
        """Send one platform email and return the true outcome.

        Never raises into the caller for the failure modes this seam owns.
        """
        with tracer.start_as_current_span(
            "platform_email.dispatch",
            attributes={"platform_email.consumer": consumer.value},
        ):
            try:
                return await self._send(
                    consumer=consumer,
                    recipient=recipient,
                    subject=subject,
                    body=body,
                    platform_user_id=platform_user_id,
                    correlation_id=correlation_id,
                )
            except Exception:  # defensive: never escape into callers
                # Never log a provider payload or a credential-bearing message.
                logger.warning(
                    "platform_email dispatch failed consumer=%s",
                    consumer.value,
                )
                return PlatformMailOutcome(
                    status=PlatformMailOutcomeStatus.failed,
                    error="The platform email could not be sent.",
                )

    async def _send(
        self,
        *,
        consumer: PlatformEmailConsumer,
        recipient: str,
        subject: str,
        body: str,
        platform_user_id: uuid.UUID | None,
        correlation_id: uuid.UUID | None,
    ) -> PlatformMailOutcome:
        normalized_recipient = normalize_email(recipient)
        if not normalized_recipient:
            return await self._record_unavailable(
                consumer=consumer,
                recipient=recipient,
                integration=None,
                reason="A recipient address is required.",
                platform_user_id=platform_user_id,
                correlation_id=correlation_id,
            )

        integration = await self._repo.get_integration()
        if integration is None:
            return await self._record_unavailable(
                consumer=consumer,
                recipient=normalized_recipient,
                integration=None,
                reason="Platform email is not configured.",
                platform_user_id=platform_user_id,
                correlation_id=correlation_id,
            )
        if not integration.enabled:
            return await self._record_unavailable(
                consumer=consumer,
                recipient=normalized_recipient,
                integration=integration,
                reason="Platform email is disabled.",
                platform_user_id=platform_user_id,
                correlation_id=correlation_id,
            )

        # Resolve the provider before any network call.
        try:
            provider = select_platform_email_provider(
                integration.provider_family
            )
        except UnsupportedPlatformEmailProviderError:
            return await self._record_failure(
                consumer=consumer,
                recipient=normalized_recipient,
                integration=integration,
                reason="The configured email provider is not supported.",
                platform_user_id=platform_user_id,
                correlation_id=correlation_id,
            )

        # Decrypt the provider's properties only for this call.
        values: dict[str, str] = {}
        decryption_failed = False
        for prop in await self._repo.list_properties(integration.id):
            try:
                values[prop.key] = await decrypt_integration_property(
                    prop.encrypted_value, prop.id, self._db
                )
            except Exception:
                decryption_failed = True
                break
        if decryption_failed:
            return await self._record_failure(
                consumer=consumer,
                recipient=normalized_recipient,
                integration=integration,
                reason="The stored email credential could not be read.",
                platform_user_id=platform_user_id,
                correlation_id=correlation_id,
            )

        provider_properties = build_provider_properties(
            integration.provider_family,
            values,
            sender_address=integration.sender_address,
            sender_name=integration.sender_name,
        )

        record = await self._delivery.begin_attempt(
            consumer=consumer,
            recipient_address=normalized_recipient,
            sender_address=integration.sender_address,
            integration_id=integration.id,
            platform_user_id=platform_user_id,
            correlation_id=correlation_id,
        )

        try:
            result = await provider.send(
                recipients=[normalized_recipient],
                subject=subject,
                body=body,
                properties=provider_properties,
            )
        except Exception:
            reason = "The email provider raised an error."
            await self._delivery.complete_attempt(
                record.id, success=False, error=reason
            )
            logger.warning(
                "platform_email delivery failed consumer=%s delivery_id=%s",
                consumer.value,
                record.id,
            )
            return PlatformMailOutcome(
                status=PlatformMailOutcomeStatus.failed,
                error=reason,
                delivery_id=record.id,
                provider=integration.provider_family.value,
            )

        if result.success:
            await self._delivery.complete_attempt(record.id, success=True)
            return PlatformMailOutcome(
                status=PlatformMailOutcomeStatus.sent,
                delivery_id=record.id,
                provider=integration.provider_family.value,
            )

        reason = _safe_reason(result.error) or "The email provider rejected the message."
        await self._delivery.complete_attempt(
            record.id, success=False, error=reason
        )
        logger.warning(
            "platform_email delivery failed consumer=%s delivery_id=%s",
            consumer.value,
            record.id,
        )
        return PlatformMailOutcome(
            status=PlatformMailOutcomeStatus.failed,
            error=reason,
            delivery_id=record.id,
            provider=integration.provider_family.value,
        )

    # ── Refusal / failure evidence ───────────────────────────────────────────

    async def _record_unavailable(
        self,
        *,
        consumer: PlatformEmailConsumer,
        recipient: str,
        integration: PlatformEmailIntegration | None,
        reason: str,
        platform_user_id: uuid.UUID | None,
        correlation_id: uuid.UUID | None,
    ) -> PlatformMailOutcome:
        """Record an attempt made while no usable integration existed.

        The record carries a **null integration reference** so it can never
        taint a newly created integration's derived availability.
        """
        record = await self._delivery.begin_attempt(
            consumer=consumer,
            recipient_address=recipient,
            sender_address=integration.sender_address if integration else None,
            integration_id=None,
            platform_user_id=platform_user_id,
            correlation_id=correlation_id,
        )
        await self._delivery.complete_attempt(
            record.id, success=False, error=reason
        )
        logger.warning(
            "platform_email unavailable consumer=%s delivery_id=%s",
            consumer.value,
            record.id,
        )
        return PlatformMailOutcome(
            status=PlatformMailOutcomeStatus.unavailable,
            error=reason,
            delivery_id=record.id,
        )

    async def _record_failure(
        self,
        *,
        consumer: PlatformEmailConsumer,
        recipient: str,
        integration: PlatformEmailIntegration,
        reason: str,
        platform_user_id: uuid.UUID | None,
        correlation_id: uuid.UUID | None,
    ) -> PlatformMailOutcome:
        """Record an attempt against the CURRENT integration (a real config fault)."""
        record = await self._delivery.begin_attempt(
            consumer=consumer,
            recipient_address=recipient,
            sender_address=integration.sender_address,
            integration_id=integration.id,
            platform_user_id=platform_user_id,
            correlation_id=correlation_id,
        )
        await self._delivery.complete_attempt(
            record.id, success=False, error=reason
        )
        logger.warning(
            "platform_email delivery failed consumer=%s delivery_id=%s",
            consumer.value,
            record.id,
        )
        return PlatformMailOutcome(
            status=PlatformMailOutcomeStatus.failed,
            error=reason,
            delivery_id=record.id,
            provider=integration.provider_family.value,
        )
