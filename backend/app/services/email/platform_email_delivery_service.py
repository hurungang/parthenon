"""Delivery evidence for platform email.

One append-only ``PlatformEmailDelivery`` row per attempt: opened ``pending``,
closed exactly once to ``delivered`` or ``failed`` with the terminal timestamp
and a redacted provider reason.  A delivery record never receives a body,
subject, link, token or credential.

Closing an attempt and stamping the integration's write-through health facts
happen in the **same transaction** (the caller owns the commit) so the settings
view and the delivery evidence cannot diverge:

* a success clears the previous failure reason and stamps ``last_success_at``;
* a failure stamps ``last_failure_at`` and the redacted reason;
* the **test** consumer also stamps ``last_tested_at`` — a lifecycle send never
  masquerades as a test.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.log_redaction import redact_text
from app.db.models.platform_email_delivery import (
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import PlatformEmailIntegration


class PlatformEmailDeliveryAlreadyClosedError(Exception):
    """The delivery record was already transitioned to a terminal status."""

    def __init__(self, delivery_id: uuid.UUID) -> None:
        self.delivery_id = delivery_id
        super().__init__(f"Platform email delivery {delivery_id} is already closed")


class PlatformEmailDeliveryService:
    """Opens and closes one delivery attempt per platform email send."""

    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    async def begin_attempt(
        self,
        *,
        consumer: PlatformEmailConsumer,
        recipient_address: str,
        sender_address: str | None,
        integration_id: uuid.UUID | None,
        platform_user_id: uuid.UUID | None = None,
        correlation_id: uuid.UUID | None = None,
    ) -> PlatformEmailDelivery:
        """Write the ``pending`` attempt record.

        ``integration_id`` is nullable by design: attempts made while no
        integration existed (or while it was disabled) carry a null reference
        so support can still answer "did it send?" without letting those
        attempts colour the current integration's derived availability.
        """
        record = PlatformEmailDelivery(
            integration_id=integration_id,
            consumer=consumer,
            recipient_address=recipient_address,
            sender_address=sender_address,
            status=PlatformEmailDeliveryStatus.pending,
            platform_user_id=platform_user_id,
            correlation_id=correlation_id,
        )
        self._db.add(record)
        await self._db.flush()
        return record

    async def complete_attempt(
        self,
        delivery_id: uuid.UUID,
        *,
        success: bool,
        error: str | None = None,
    ) -> PlatformEmailDelivery:
        """Transition the attempt once to ``delivered`` / ``failed``.

        The conditional update only matches a ``pending`` row, so a second
        close cannot rewrite evidence.  On a real transition the integration's
        health facts are stamped in the same unit of work.

        Raises:
            PlatformEmailDeliveryAlreadyClosedError: when the record is no
                longer pending.
        """
        completed_at = datetime.now(timezone.utc)
        terminal_status = (
            PlatformEmailDeliveryStatus.delivered
            if success
            else PlatformEmailDeliveryStatus.failed
        )
        safe_error = (
            None
            if success
            else redact_text(error or "The email provider rejected the message.")
        )

        stmt = (
            update(PlatformEmailDelivery)
            .where(
                PlatformEmailDelivery.id == delivery_id,
                PlatformEmailDelivery.status
                == PlatformEmailDeliveryStatus.pending,
            )
            .values(
                status=terminal_status,
                error=safe_error,
                delivered_at=completed_at,
            )
            .returning(PlatformEmailDelivery)
            .execution_options(synchronize_session=False)
        )
        result = await self._db.execute(stmt)
        record = result.scalar_one_or_none()
        if record is None:
            raise PlatformEmailDeliveryAlreadyClosedError(delivery_id)

        if record.integration_id is not None:
            await self._stamp_integration_health(
                record,
                success=success,
                completed_at=completed_at,
            )
        return record

    async def _stamp_integration_health(
        self,
        record: PlatformEmailDelivery,
        *,
        success: bool,
        completed_at: datetime,
    ) -> None:
        """Write the health facts for a completed attempt (same transaction)."""
        values: dict[str, object] = {}
        if success:
            values["last_success_at"] = completed_at
            values["last_failure_reason"] = None
        else:
            values["last_failure_at"] = completed_at
            values["last_failure_reason"] = record.error
        if record.consumer == PlatformEmailConsumer.test_send:
            values["last_tested_at"] = completed_at

        await self._db.execute(
            update(PlatformEmailIntegration)
            .where(PlatformEmailIntegration.id == record.integration_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
