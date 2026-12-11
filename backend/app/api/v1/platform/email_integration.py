"""Platform settings API — the platform email integration.

Dedicated route group under ``/platform/settings/email-integration``:

- ``GET    ""``            — read the singleton view (configured indicators only);
- ``PUT    ""``            — create / update / disable;
- ``DELETE ""``            — remove the integration and its credential;
- ``POST   /test-send``    — one real message to an operator-chosen address;
- ``GET    /deliveries``   — the platform delivery record (metadata only).

**Registration ordering is critical.**  The generic platform settings router
declares ``/{key}``, which matches any single segment.  This router MUST be
included *before* that router (see ``app/api/v1/__init__.py``) so
``email-integration`` is not swallowed as a setting key.

All routes reuse ``platform::settings``: ``read`` for reads, ``manage`` for
writes.  No new resource type and no new platform permission are introduced.
Responses never contain a credential value, fragment or length — only per-secret
*configured* indicators.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.deps import require_permission
from app.core.log_redaction import redact_text
from app.core.resource_types import RT_PLATFORM_SETTINGS
from app.db.models.platform_email_delivery import (
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import PlatformEmailProviderFamily
from app.db.session import DbSession
from app.services.email.platform_email_integration_service import (
    PlatformEmailConfigError,
    PlatformEmailIntegrationService,
    PlatformEmailIntegrationView,
)
from app.services.email.platform_mail_dispatcher import PlatformMailDispatcher
from app.services.tenancy.platform_account_auth_service import (
    is_valid_email,
    normalize_email,
)

PlatformEmailIntegrationRouter = APIRouter(
    prefix="/platform/settings/email-integration",
    tags=["Platform: Email Integration"],
)

#: Canned operator test message (carries no credential or link).
TEST_SEND_SUBJECT = "Parthenon platform email test"
TEST_SEND_BODY = (
    "This is a test message from the Parthenon platform email integration.\n\n"
    "If you received this, the platform can send account lifecycle email."
)


# ── Schemas ──────────────────────────────────────────────────────────────────


class PlatformEmailAvailabilityRead(BaseModel):
    """Derived availability plus the facts it is derived from."""

    status: str
    last_success_at: Optional[datetime] = None
    last_failure_at: Optional[datetime] = None
    last_failure_reason: Optional[str] = None
    last_tested_at: Optional[datetime] = None


class PlatformEmailIntegrationRead(BaseModel):
    """Integration view — configured indicators only, never a value."""

    configured: bool
    enabled: bool
    provider_family: Optional[str] = None
    sender_address: Optional[str] = None
    sender_name: Optional[str] = None
    settings: dict[str, str] = Field(default_factory=dict)
    secret_configured: dict[str, bool] = Field(default_factory=dict)
    availability: PlatformEmailAvailabilityRead
    last_tested_at: Optional[datetime] = None


class PlatformEmailIntegrationWrite(BaseModel):
    """Create / update / disable input.

    A disable-only request may supply just ``enabled=false``; the stored
    configuration is preserved.  ``credential`` is optional on update — omitting
    it keeps the stored value and it is never echoed back.
    """

    enabled: bool = True
    provider_family: Optional[PlatformEmailProviderFamily] = None
    sender_address: Optional[str] = Field(default=None, max_length=320)
    sender_name: Optional[str] = Field(default=None, max_length=200)
    settings: dict[str, str] = Field(default_factory=dict)
    credential: Optional[str] = Field(default=None, repr=False)


class PlatformEmailTestSendRequest(BaseModel):
    """Operator-chosen test recipient."""

    recipient: str = Field(..., min_length=1, max_length=320)


class PlatformEmailTestSendResponse(BaseModel):
    """True send outcome plus the refreshed derived availability."""

    status: str
    error: Optional[str] = None
    delivery_id: Optional[uuid.UUID] = None
    availability: PlatformEmailAvailabilityRead


class PlatformEmailDeliveryRead(BaseModel):
    """Delivery record row — metadata only (no body, link, token or credential)."""

    id: uuid.UUID
    consumer: str
    recipient_address: str
    sender_address: Optional[str] = None
    status: str
    error: Optional[str] = None
    platform_user_id: Optional[uuid.UUID] = None
    correlation_id: Optional[uuid.UUID] = None
    created_at: datetime
    delivered_at: Optional[datetime] = None


class PlatformEmailDeliveryListResponse(BaseModel):
    items: list[PlatformEmailDeliveryRead]
    limit: int
    offset: int


# ── Helpers ──────────────────────────────────────────────────────────────────


def _actor_id(request: Request) -> Optional[uuid.UUID]:
    """PlatformUser id of the caller (set by the auth middleware sync)."""
    value = getattr(request.state, "platform_user_id", None)
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _actor_ip(request: Request) -> Optional[str]:
    return request.client.host if request.client else None


def _availability_read(
    view: PlatformEmailIntegrationView,
) -> PlatformEmailAvailabilityRead:
    availability = view.availability
    return PlatformEmailAvailabilityRead(
        status=availability.status.value,
        last_success_at=availability.last_success_at,
        last_failure_at=availability.last_failure_at,
        last_failure_reason=availability.last_failure_reason,
        last_tested_at=availability.last_tested_at,
    )


def _to_read(view: PlatformEmailIntegrationView) -> PlatformEmailIntegrationRead:
    return PlatformEmailIntegrationRead(
        configured=view.configured,
        enabled=view.enabled,
        provider_family=view.provider_family,
        sender_address=view.sender_address,
        sender_name=view.sender_name,
        settings=view.settings,
        secret_configured=view.secret_configured,
        availability=_availability_read(view),
        last_tested_at=view.last_tested_at,
    )


def _delivery_to_read(row: PlatformEmailDelivery) -> PlatformEmailDeliveryRead:
    return PlatformEmailDeliveryRead(
        id=row.id,
        consumer=row.consumer.value,
        recipient_address=row.recipient_address,
        sender_address=row.sender_address,
        status=row.status.value,
        error=row.error,
        platform_user_id=row.platform_user_id,
        correlation_id=row.correlation_id,
        created_at=row.created_at,
        delivered_at=row.delivered_at,
    )


# ── Endpoints ────────────────────────────────────────────────────────────────


@PlatformEmailIntegrationRouter.get("", response_model=PlatformEmailIntegrationRead)
async def read_platform_email_integration(
    db: DbSession,
    _: dict = Depends(require_permission(RT_PLATFORM_SETTINGS, "read")),
) -> PlatformEmailIntegrationRead:
    """Read the singleton view; a not-configured deployment returns that view."""
    service = PlatformEmailIntegrationService(db)
    return _to_read(await service.get_view())


@PlatformEmailIntegrationRouter.put("", response_model=PlatformEmailIntegrationRead)
async def save_platform_email_integration(
    body: PlatformEmailIntegrationWrite,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_PLATFORM_SETTINGS, "manage")),
) -> PlatformEmailIntegrationRead:
    """Create / update / disable the singleton integration."""
    service = PlatformEmailIntegrationService(db)
    try:
        view = await service.save_integration(
            enabled=body.enabled,
            provider_family=body.provider_family,
            sender_address=body.sender_address,
            sender_name=body.sender_name,
            settings=body.settings,
            credential=body.credential,
            actor_id=_actor_id(request),
            actor_ip=_actor_ip(request),
        )
    except PlatformEmailConfigError as exc:
        # Reject incomplete input without persisting a half-configured row.
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_platform_email_configuration",
                "fields": exc.field_errors,
            },
        ) from exc

    await db.commit()
    return _to_read(view)


@PlatformEmailIntegrationRouter.delete(
    "", response_model=PlatformEmailIntegrationRead
)
async def remove_platform_email_integration(
    request: Request,
    db: DbSession,
    confirm: bool = Query(
        default=False,
        description="Must be true to remove the integration and destroy its credential.",
    ),
    _: dict = Depends(require_permission(RT_PLATFORM_SETTINGS, "manage")),
) -> PlatformEmailIntegrationRead:
    """Remove the integration (destroys the credential; delivery rows survive)."""
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="Removal requires explicit confirmation (confirm=true).",
        )
    service = PlatformEmailIntegrationService(db)
    view = await service.remove_integration(
        actor_id=_actor_id(request),
        actor_ip=_actor_ip(request),
    )
    await db.commit()
    return _to_read(view)


@PlatformEmailIntegrationRouter.post(
    "/test-send", response_model=PlatformEmailTestSendResponse
)
async def test_send_platform_email(
    body: PlatformEmailTestSendRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_PLATFORM_SETTINGS, "manage")),
) -> PlatformEmailTestSendResponse:
    """Send one real message and report the true outcome (never a retry)."""
    recipient = normalize_email(body.recipient)
    if not is_valid_email(recipient):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_platform_email_configuration",
                "fields": {"recipient": "Enter a valid email address."},
            },
        )

    dispatcher = PlatformMailDispatcher(db)
    outcome = await dispatcher.send(
        consumer=PlatformEmailConsumer.test_send,
        recipient=recipient,
        subject=TEST_SEND_SUBJECT,
        body=TEST_SEND_BODY,
    )
    # Persist the attempt + health facts first, then audit separately so an
    # audit failure can never undo the delivery evidence.
    await db.commit()

    service = PlatformEmailIntegrationService(db)
    await service.record_tested(
        actor_id=_actor_id(request),
        actor_ip=_actor_ip(request),
        recipient_address=recipient,
        outcome=outcome,
    )
    await db.commit()

    view = await service.get_view()
    return PlatformEmailTestSendResponse(
        status=outcome.status.value,
        error=redact_text(outcome.error) if outcome.error else None,
        delivery_id=outcome.delivery_id,
        availability=_availability_read(view),
    )


@PlatformEmailIntegrationRouter.get(
    "/deliveries", response_model=PlatformEmailDeliveryListResponse
)
async def list_platform_email_deliveries(
    db: DbSession,
    consumer: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    limit: int = Query(default=50),
    offset: int = Query(default=0),
    _: dict = Depends(require_permission(RT_PLATFORM_SETTINGS, "read")),
) -> PlatformEmailDeliveryListResponse:
    """Read the delivery record newest first, filtered and paged."""
    consumer_enum: PlatformEmailConsumer | None = None
    if consumer:
        try:
            consumer_enum = PlatformEmailConsumer(consumer)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail="Unknown delivery consumer."
            ) from exc

    status_enum: PlatformEmailDeliveryStatus | None = None
    if status:
        try:
            status_enum = PlatformEmailDeliveryStatus(status)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail="Unknown delivery status."
            ) from exc

    service = PlatformEmailIntegrationService(db)
    rows = await service.list_deliveries(
        consumer=consumer_enum,
        status=status_enum,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    capped_limit = min(max(int(limit), 1), 200)
    capped_offset = max(int(offset), 0)
    return PlatformEmailDeliveryListResponse(
        items=[_delivery_to_read(row) for row in rows],
        limit=capped_limit,
        offset=capped_offset,
    )
