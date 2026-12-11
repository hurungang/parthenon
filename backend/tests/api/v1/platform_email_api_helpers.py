"""Shared helpers for the platform-email API / admission test modules.

Not a test module.  Builds a real FastAPI app against the sqlite test engine
(``get_db`` override), optionally bypassing the JWT middleware with a fixed
identity, and seeds the state each suite needs.
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager, nullcontext
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.core.resource_types import RT_PLATFORM_SETTINGS
from app.db.models.platform_setting import PlatformSetting
from app.db.session import get_db
from app.main import create_app
from app.middleware.auth import JWTAuthMiddleware
from app.services.email.platform_email_integration_service import (
    PlatformEmailIntegrationService,
)
from tests.services.platform_email_helpers import (
    SMTP_SETTINGS,
    save_api_integration,
    save_smtp_integration,
)


def session_factory(test_engine):
    return async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )


def _allow():
    def override():
        return {"sub": "platform-admin-test", "roles": ["admin"]}

    return override


def _jwt_bypass(identity: dict | None):
    if identity is None:
        return nullcontext()

    async def patched_dispatch(self, request, call_next):
        request.state.identity = identity
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


@asynccontextmanager
async def api_client(
    test_engine,
    *,
    identity: dict | None = None,
    platform_admin: bool = False,
):
    app = create_app()
    if platform_admin:
        for action in ("create", "read", "update", "delete", "manage"):
            app.dependency_overrides[
                require_permission(RT_PLATFORM_SETTINGS, action)
            ] = _allow()

    SessionLocal = session_factory(test_engine)

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    with _jwt_bypass(identity):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


async def enable_tenancy(test_engine) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(PlatformSetting).where(
                    PlatformSetting.key == "multi_tenancy_enabled"
                )
            )
        ).scalar_one_or_none()
        if row is None:
            db.add(
                PlatformSetting(
                    key="multi_tenancy_enabled",
                    value={"enabled": True},
                    category="tenancy",
                    is_tenant_agnostic=True,
                )
            )
        else:
            row.value = {"enabled": True}
        await db.commit()
    import app.services.tenancy.platform_settings_service as settings_module

    settings_module._service = None


async def disable_tenancy(test_engine) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await db.execute(
            PlatformSetting.__table__.delete().where(
                PlatformSetting.key == "multi_tenancy_enabled"
            )
        )
        await db.commit()
    import app.services.tenancy.platform_settings_service as settings_module

    settings_module._service = None


async def configure_smtp(test_engine, *, enabled: bool = True) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await save_smtp_integration(db, enabled=enabled, settings=dict(SMTP_SETTINGS))
        await db.commit()


async def configure_sendgrid(test_engine, *, enabled: bool = True) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await save_api_integration(db, enabled=enabled)
        await db.commit()


async def remove_integration(test_engine) -> None:
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await PlatformEmailIntegrationService(db).remove_integration()
        await db.commit()


def registration_payload(*, email: str | None = None) -> dict:
    suffix = uuid.uuid4().hex[:10]
    return {
        "email": email or f"owner-{suffix}@e2e.test",
        "password": "Sup3rSecret1",
        "organization_name": f"Org {suffix}",
        "slug": f"org-{suffix}",
    }


async def configure_integration_failure(test_engine) -> None:
    """Leave the deployment unable to send (failing), still configured."""
    from datetime import datetime, timezone

    from app.db.models.platform_email_delivery import (
        PlatformEmailConsumer,
        PlatformEmailDeliveryStatus,
    )
    from app.services.email.platform_email_delivery_service import (
        PlatformEmailDeliveryService,
    )
    from app.services.email.platform_email_repository import (
        PlatformEmailIntegrationRepository,
    )

    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await save_smtp_integration(db)
        integration = await PlatformEmailIntegrationRepository(db).get_integration()
        service = PlatformEmailDeliveryService(db)
        record = await service.begin_attempt(
            consumer=PlatformEmailConsumer.test_send,
            recipient_address="ops@example.test",
            sender_address=integration.sender_address,
            integration_id=integration.id,
        )
        await service.complete_attempt(record.id, success=False, error="provider down")
        await db.commit()
