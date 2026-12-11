"""Platform email integration API tests (real route + sqlite DB).

Covers the operator surface behind ``/platform/settings/email-integration``:

* not-configured read is a successful view (never an error);
* save / read / disable / remove happy paths;
* validation failures write nothing;
* test-send success and failure move derived availability and record exactly one
  attempt;
* delivery record filters, newest-first ordering and metadata-only shape;
* route ordering: the read resolves the integration, not
  ``/platform/settings/{key}``;
* ``platform::settings`` permission denial discloses no configuration detail.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.api.deps import require_permission  # noqa: E402
from app.core.resource_types import RT_PLATFORM_SETTINGS  # noqa: E402
from app.db.models.platform_email_delivery import (  # noqa: E402
    PlatformEmailConsumer,
    PlatformEmailDelivery,
    PlatformEmailDeliveryStatus,
)
from app.db.models.platform_email_integration import (  # noqa: E402
    PlatformEmailIntegration,
    PlatformEmailIntegrationProperty,
)
from app.db.models.tenant_audit_event import TenantAuditEvent  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.middleware.auth import JWTAuthMiddleware  # noqa: E402
from app.services.email import platform_mail_dispatcher as dispatcher_module  # noqa: E402
from app.services.notifications.providers.base import ChannelDeliveryResult  # noqa: E402
from tests.services.platform_email_helpers import (  # noqa: E402
    SMTP_CREDENTIAL,
    SMTP_SETTINGS,
)

pytestmark = pytest.mark.asyncio

BASE_URL = "http://test"
SMTP_BODY = {
    "enabled": True,
    "provider_family": "smtp",
    "sender_address": "platform@example.test",
    "sender_name": "Platform Mail",
    "settings": dict(SMTP_SETTINGS),
    "credential": SMTP_CREDENTIAL,
}


class RecordingProvider:
    def __init__(self, result: ChannelDeliveryResult | None = None):
        self.result = result or ChannelDeliveryResult(success=True)
        self.calls: list[dict] = []

    async def send(self, recipients, subject, body, properties):  # noqa: ANN001
        self.calls.append(
            {
                "recipients": list(recipients),
                "subject": subject,
                "body": body,
                "properties": dict(properties),
            }
        )
        return self.result


def _allow():
    def override():
        return {"sub": "platform-admin-test", "roles": ["admin"]}

    return override


def _deny():
    async def override():
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Permission denied")

    return override


@pytest.fixture
def _bypass_auth():
    from unittest.mock import patch

    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "platform-admin-test"}
        return await call_next(request)

    with patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch):
        yield


@pytest.fixture(autouse=True)
def _fresh_settings_singleton():
    import app.services.tenancy.platform_settings_service as settings_module

    settings_module._service = None
    yield
    settings_module._service = None


@pytest_asyncio.fixture(autouse=True)
async def _clean_platform_email(test_engine):
    yield
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        await db.execute(PlatformEmailDelivery.__table__.delete())
        await db.execute(PlatformEmailIntegrationProperty.__table__.delete())
        await db.execute(PlatformEmailIntegration.__table__.delete())
        await db.execute(TenantAuditEvent.__table__.delete())
        await db.commit()


def _client(test_engine, _bypass_auth, *, allow: bool = True):
    app = create_app()
    for action in ("create", "read", "update", "delete", "manage"):
        app.dependency_overrides[require_permission(RT_PLATFORM_SETTINGS, action)] = (
            _allow() if allow else _deny()
        )
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db():
        async with SessionLocal() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db
    return AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL)


@pytest_asyncio.fixture
async def client(test_engine, _bypass_auth):
    async with _client(test_engine, _bypass_auth) as c:
        yield c


@pytest_asyncio.fixture
async def denied_client(test_engine, _bypass_auth):
    async with _client(test_engine, _bypass_auth, allow=False) as c:
        yield c


async def _deliveries(test_engine) -> list[PlatformEmailDelivery]:
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        return list(
            (
                await db.execute(
                    select(PlatformEmailDelivery)
                    .order_by(PlatformEmailDelivery.created_at)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )


async def _integration_count(test_engine) -> int:
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        return len(
            (await db.execute(select(PlatformEmailIntegration))).scalars().all()
        )


class TestRead:
    async def test_not_configured_read_is_a_successful_view(self, client):
        response = await client.get("/api/v1/platform/settings/email-integration")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is False
        assert body["enabled"] is False
        assert body["provider_family"] is None
        assert body["availability"]["status"] == "not_configured"
        assert "settings" in body and "secret_configured" in body

    async def test_route_ordering_is_not_swallowed_by_setting_by_key(self, client):
        """The generic ``/platform/settings/{key}`` route must not capture
        ``email-integration`` and return a setting 404."""
        response = await client.get("/api/v1/platform/settings/email-integration")
        assert response.status_code == 200
        body = response.json()
        assert "configured" in body
        assert "availability" in body
        # A setting-by-key read would return a "key/value" shape instead.
        assert "key" not in body
        assert "value" not in body


class TestSave:
    async def test_smtp_save_returns_configured_view_without_secrets(self, client):
        response = await client.put(
            "/api/v1/platform/settings/email-integration", json=SMTP_BODY
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is True
        assert body["enabled"] is True
        assert body["provider_family"] == "smtp"
        assert body["sender_address"] == "platform@example.test"
        assert body["settings"]["smtp_host"] == "smtp.test.local"
        assert body["secret_configured"] == {"smtp_password": True}
        assert body["availability"]["status"] == "configured_unverified"

        serialized = response.text
        assert SMTP_CREDENTIAL not in serialized
        assert "phnv1$" not in serialized

    async def test_reopen_prepopulates_non_secrets_and_keeps_credential_blank(
        self, client
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        response = await client.get("/api/v1/platform/settings/email-integration")
        body = response.json()
        assert body["settings"] == SMTP_SETTINGS
        assert body["secret_configured"]["smtp_password"] is True
        assert "credential" not in body

    async def test_update_without_credential_preserves_it(self, client, test_engine):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        update = {k: v for k, v in SMTP_BODY.items() if k != "credential"}
        update["sender_name"] = "Renamed"
        response = await client.put(
            "/api/v1/platform/settings/email-integration", json=update
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["secret_configured"]["smtp_password"] is True
        assert body["sender_name"] == "Renamed"
        assert await _integration_count(test_engine) == 1

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda body: body.update({"sender_address": "bad"}),
            lambda body: body.update({"settings": {**SMTP_SETTINGS, "smtp_port": "0"}}),
            lambda body: body.update({"settings": {**SMTP_SETTINGS, "smtp_host": ""}}),
            lambda body: body.update({"provider_family": "postmark"}),
            lambda body: body.update({"settings": {**SMTP_SETTINGS, "unknown_key": "x"}}),
        ],
    )
    async def test_invalid_save_writes_nothing(self, client, test_engine, mutate):
        body = {k: (dict(v) if isinstance(v, dict) else v) for k, v in SMTP_BODY.items()}
        mutate(body)
        response = await client.put(
            "/api/v1/platform/settings/email-integration", json=body
        )
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        if isinstance(detail, dict):
            assert detail["error"] == "invalid_platform_email_configuration"
            assert detail["fields"]
        # An unknown provider family is rejected by the request schema itself;
        # either way nothing is persisted.
        assert await _integration_count(test_engine) == 0

    async def test_disable_keeps_configuration_and_reads_not_configured(self, client):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        response = await client.put(
            "/api/v1/platform/settings/email-integration",
            json={"enabled": False},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is True
        assert body["enabled"] is False
        assert body["availability"]["status"] == "not_configured"
        assert body["provider_family"] == "smtp"

        reenabled = await client.put(
            "/api/v1/platform/settings/email-integration",
            json={"enabled": True},
        )
        assert reenabled.json()["enabled"] is True
        assert reenabled.json()["provider_family"] == "smtp"


class TestRemove:
    async def test_remove_requires_explicit_confirmation(self, client, test_engine):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        response = await client.delete(
            "/api/v1/platform/settings/email-integration"
        )
        assert response.status_code == 400
        assert await _integration_count(test_engine) == 1

    async def test_remove_returns_not_configured_and_allows_recreate(
        self, client, test_engine
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        response = await client.delete(
            "/api/v1/platform/settings/email-integration", params={"confirm": True}
        )
        assert response.status_code == 200, response.text
        assert response.json()["configured"] is False
        assert response.json()["availability"]["status"] == "not_configured"
        assert await _integration_count(test_engine) == 0

        recreated = await client.put(
            "/api/v1/platform/settings/email-integration",
            json={**SMTP_BODY, "provider_family": "sendgrid", "settings": {},
                  "credential": "new-key"},
        )
        assert recreated.status_code == 200
        assert recreated.json()["provider_family"] == "sendgrid"


class TestTestSend:
    async def test_success_moves_availability_and_records_one_attempt(
        self, client, test_engine, monkeypatch
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        provider = RecordingProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: provider
        )

        response = await client.post(
            "/api/v1/platform/settings/email-integration/test-send",
            json={"recipient": "operator@example.test"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "sent"
        assert body["delivery_id"]
        assert body["availability"]["status"] == "working"
        assert body["availability"]["last_success_at"] is not None
        assert len(provider.calls) == 1
        assert provider.calls[0]["recipients"] == ["operator@example.test"]

        rows = await _deliveries(test_engine)
        assert len(rows) == 1
        assert rows[0].consumer is PlatformEmailConsumer.test_send
        assert rows[0].status is PlatformEmailDeliveryStatus.delivered

        read = await client.get("/api/v1/platform/settings/email-integration")
        assert read.json()["last_tested_at"] is not None
        assert read.json()["availability"]["status"] == "working"

    async def test_failure_reports_reason_and_moves_to_failing(
        self, client, test_engine, monkeypatch
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        provider = RecordingProvider(
            ChannelDeliveryResult(success=False, error="550 mailbox unavailable")
        )
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: provider
        )

        response = await client.post(
            "/api/v1/platform/settings/email-integration/test-send",
            json={"recipient": "operator@example.test"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "failed"
        assert "550 mailbox unavailable" in body["error"]
        assert body["availability"]["status"] == "failing"
        assert "550" in body["availability"]["last_failure_reason"]
        rows = await _deliveries(test_engine)
        assert len(rows) == 1
        assert rows[0].status is PlatformEmailDeliveryStatus.failed
        assert rows[0].error and "550" in rows[0].error

    async def test_invalid_recipient_is_rejected_before_dispatch(
        self, client, test_engine, monkeypatch
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        provider = RecordingProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: provider
        )
        response = await client.post(
            "/api/v1/platform/settings/email-integration/test-send",
            json={"recipient": "not-an-email"},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["fields"]["recipient"]
        assert provider.calls == []
        assert await _deliveries(test_engine) == []

    async def test_not_configured_test_send_is_refused_honestly(
        self, client, test_engine, monkeypatch
    ):
        provider = RecordingProvider()
        monkeypatch.setattr(
            dispatcher_module, "select_platform_email_provider", lambda _family: provider
        )
        response = await client.post(
            "/api/v1/platform/settings/email-integration/test-send",
            json={"recipient": "operator@example.test"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "unavailable"
        assert body["availability"]["status"] == "not_configured"
        assert provider.calls == []
        rows = await _deliveries(test_engine)
        assert len(rows) == 1
        assert rows[0].integration_id is None
        assert rows[0].status is PlatformEmailDeliveryStatus.failed


class TestDeliveries:
    async def test_filters_paging_and_newest_first_without_content(
        self, client, test_engine
    ):
        await client.put("/api/v1/platform/settings/email-integration", json=SMTP_BODY)
        SessionLocal = async_sessionmaker(
            bind=test_engine, class_=AsyncSession, expire_on_commit=False
        )
        now = datetime.now(timezone.utc)
        async with SessionLocal() as db:
            integration = (
                await db.execute(select(PlatformEmailIntegration))
            ).scalar_one()
            db.add_all(
                [
                    PlatformEmailDelivery(
                        integration_id=integration.id,
                        consumer=PlatformEmailConsumer.test_send,
                        recipient_address="a@example.test",
                        sender_address=integration.sender_address,
                        status=PlatformEmailDeliveryStatus.delivered,
                        delivered_at=now - timedelta(minutes=5),
                        created_at=now - timedelta(minutes=5),
                    ),
                    PlatformEmailDelivery(
                        integration_id=integration.id,
                        consumer=PlatformEmailConsumer.registration_verification,
                        recipient_address="b@example.test",
                        sender_address=integration.sender_address,
                        status=PlatformEmailDeliveryStatus.failed,
                        error="rejected",
                        delivered_at=now,
                        created_at=now,
                    ),
                ]
            )
            await db.commit()

        response = await client.get(
            "/api/v1/platform/settings/email-integration/deliveries"
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert [row["recipient_address"] for row in body["items"]] == [
            "b@example.test",
            "a@example.test",
        ]
        assert body["limit"] == 50 and body["offset"] == 0

        filtered = await client.get(
            "/api/v1/platform/settings/email-integration/deliveries",
            params={"consumer": "test_send", "status": "delivered"},
        )
        items = filtered.json()["items"]
        assert len(items) == 1
        assert items[0]["recipient_address"] == "a@example.test"

        paged = await client.get(
            "/api/v1/platform/settings/email-integration/deliveries",
            params={"limit": 1, "offset": 1},
        )
        assert [row["recipient_address"] for row in paged.json()["items"]] == [
            "a@example.test"
        ]

        # Metadata only: no body/subject/link/token/credential keys.
        forbidden = {"body", "subject", "link", "token", "credential", "subject_text"}
        for row in body["items"]:
            assert forbidden.isdisjoint(row.keys())
            assert SMTP_CREDENTIAL not in str(row)

    async def test_invalid_filters_are_rejected(self, client):
        bad_consumer = await client.get(
            "/api/v1/platform/settings/email-integration/deliveries",
            params={"consumer": "nope"},
        )
        assert bad_consumer.status_code == 422
        bad_status = await client.get(
            "/api/v1/platform/settings/email-integration/deliveries",
            params={"status": "nope"},
        )
        assert bad_status.status_code == 422


class TestPermissionDenial:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("get", "/api/v1/platform/settings/email-integration"),
            ("put", "/api/v1/platform/settings/email-integration"),
            ("delete", "/api/v1/platform/settings/email-integration?confirm=true"),
            ("post", "/api/v1/platform/settings/email-integration/test-send"),
            ("get", "/api/v1/platform/settings/email-integration/deliveries"),
        ],
    )
    async def test_every_route_is_refused_for_a_denied_caller(
        self, denied_client, method, path
    ):
        kwargs = {}
        if method in ("put", "post"):
            kwargs["json"] = SMTP_BODY if method == "put" else {"recipient": "a@b.test"}
        response = await getattr(denied_client, method)(path, **kwargs)
        assert response.status_code == 403
        text = response.text.lower()
        assert "permission denied" in text
        # No configuration detail leaks in the refusal.
        assert "smtp" not in text
        assert "platform@example.test" not in text
        assert "smtp_password" not in text
        assert "configured" not in text
