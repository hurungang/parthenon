"""Small shared helpers for the platform-email backend test suites.

Not a test module (the file is not named ``test_*``).  Every helper operates on
an existing async session; the caller owns the transaction exactly like the API
routes do.
"""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.platform_email_integration import PlatformEmailProviderFamily
from app.services.email.platform_email_integration_service import (
    PlatformEmailIntegrationService,
    PlatformEmailIntegrationView,
)

try:  # typing-only import guards
    from app.services.email.platform_mail_dispatcher import (
        PlatformMailOutcome,
        PlatformMailOutcomeStatus,
    )
except Exception:  # pragma: no cover - import cycle safety
    PlatformMailOutcome = object  # type: ignore[assignment]
    PlatformMailOutcomeStatus = object  # type: ignore[assignment]

SMTP_SETTINGS = {
    "smtp_host": "smtp.test.local",
    "smtp_port": "2525",
    "smtp_username": "relay-user",
    "use_tls": "true",
}
SMTP_CREDENTIAL = "test-relay-password"


async def save_smtp_integration(
    db: AsyncSession,
    *,
    enabled: bool = True,
    sender_address: str = "platform@example.test",
    sender_name: str | None = "Platform Mail",
    settings: dict[str, str] | None = None,
    credential: str | None = SMTP_CREDENTIAL,
) -> PlatformEmailIntegrationView:
    """Create (or update) an SMTP integration with valid defaults."""
    return await PlatformEmailIntegrationService(db).save_integration(
        enabled=enabled,
        provider_family=PlatformEmailProviderFamily.smtp,
        sender_address=sender_address,
        sender_name=sender_name,
        settings=dict(SMTP_SETTINGS if settings is None else settings),
        credential=credential,
    )


async def save_api_integration(
    db: AsyncSession,
    *,
    provider_family: PlatformEmailProviderFamily = PlatformEmailProviderFamily.sendgrid,
    enabled: bool = True,
    sender_address: str = "platform@example.test",
    sender_name: str | None = None,
    credential: str | None = "test-api-key",
) -> PlatformEmailIntegrationView:
    """Create (or update) a SendGrid/Resend integration with valid defaults."""
    return await PlatformEmailIntegrationService(db).save_integration(
        enabled=enabled,
        provider_family=provider_family,
        sender_address=sender_address,
        sender_name=sender_name,
        settings={},
        credential=credential,
    )


async def read_property_plaintexts(db: AsyncSession) -> dict[str, str]:
    """Decrypt every stored property (test-only; production never does this)."""
    from app.services.email.platform_email_repository import (
        PlatformEmailIntegrationRepository,
    )
    from app.services.email.platform_email_secrets import (
        decrypt_integration_property,
    )

    repo = PlatformEmailIntegrationRepository(db)
    integration = await repo.get_integration()
    assert integration is not None
    values: dict[str, str] = {}
    for prop in await repo.list_properties(integration.id):
        values[prop.key] = await decrypt_integration_property(
            prop.encrypted_value, prop.id, db
        )
    return values


def unique_email(prefix: str = "platform-user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.test"


class FakeDispatcher:
    """Boundary double for :class:`PlatformMailDispatcher`.

    Records every ``send`` call and returns a scripted typed outcome.  The
    verification service only consumes the outcome status and delivery id.
    """

    def __init__(self, outcome=None) -> None:
        from app.services.email.platform_mail_dispatcher import (
            PlatformMailOutcome,
            PlatformMailOutcomeStatus,
        )

        self.outcome = outcome or PlatformMailOutcome(
            status=PlatformMailOutcomeStatus.sent,
            delivery_id=uuid.uuid4(),
        )
        self.calls: list[dict] = []

    async def send(self, **kwargs):  # noqa: ANN003
        self.calls.append(kwargs)
        return self.outcome


class FakeDispatcherFactory:
    """Callable factory matching ``EmailVerificationService``'s seam."""

    def __init__(self, outcome=None) -> None:
        self.dispatcher = FakeDispatcher(outcome)

    def __call__(self, _db):  # noqa: ANN001
        return self.dispatcher

