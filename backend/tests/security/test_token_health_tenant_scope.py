"""Tenant containment for MCP-session token health (dashboard regression).

``McpSession`` has no ``tenant_id`` column — it inherits scope through its
parent ``McpServer`` only when the query joins that parent. The dashboard
token-health summary and the token-health service listing used to select
``McpSession`` on its own, so the tenant choke point could not constrain them
and every workspace saw every other workspace's sessions (including expired
refresh tokens) even when it had no MCP servers of its own.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.db.models.mcp_hub import (  # noqa: E402
    McpServer,
    McpSession,
    McpSessionAuthType,
)
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.session import Base  # noqa: E402
from app.db.tenant_scoping import (  # noqa: E402
    apply_tenant_scope,
    register_tenant_scope_listener,
)

TENANT_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TENANT_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


@pytest_asyncio.fixture
async def engine():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    register_tenant_scope_listener()
    yield engine
    await engine.dispose()


def _session_factory(engine):
    return async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )


async def _seed(engine) -> tuple[uuid.UUID, uuid.UUID]:
    SessionLocal = _session_factory(engine)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    async with SessionLocal() as db:
        db.add_all(
            [
                Tenant(id=TENANT_A, name="Tenant A", slug="tenant-a"),
                Tenant(id=TENANT_B, name="Tenant B", slug="tenant-b"),
            ]
        )
        await db.flush()

        server_a = McpServer(
            id=uuid.uuid4(),
            tenant_id=TENANT_A,
            name="A server",
            slug="a-server",
            base_url="http://a.example.com",
        )
        server_b = McpServer(
            id=uuid.uuid4(),
            tenant_id=TENANT_B,
            name="B server",
            slug="b-server",
            base_url="http://b.example.com",
        )
        db.add_all([server_a, server_b])
        await db.flush()

        session_a = McpSession(
            id=uuid.uuid4(),
            server_id=server_a.id,
            name="a-expired-session",
            auth_type=McpSessionAuthType.oauth2,
            is_active=True,
            requires_reauth=True,
            oauth_refresh_expires_at=past,
        )
        session_b = McpSession(
            id=uuid.uuid4(),
            server_id=server_b.id,
            name="b-expired-session",
            auth_type=McpSessionAuthType.oauth2,
            is_active=True,
            requires_reauth=True,
            oauth_refresh_expires_at=past,
        )
        db.add_all([session_a, session_b])
        await db.commit()
        return session_a.id, session_b.id


async def test_session_health_listing_is_tenant_contained(engine):
    session_a_id, session_b_id = await _seed(engine)
    from app.services.token_health import TokenHealthService

    SessionLocal = _session_factory(engine)

    async with SessionLocal() as db:
        apply_tenant_scope(db, TENANT_B)
        states = await TokenHealthService(db).list_session_states()
        assert [s.id for s in states] == [session_b_id], (
            "tenant B must see only its own MCP session health"
        )

    async with SessionLocal() as db:
        apply_tenant_scope(db, TENANT_A)
        states = await TokenHealthService(db).list_session_states()
        assert [s.id for s in states] == [session_a_id]


async def test_dashboard_session_summary_is_tenant_contained(engine):
    session_a_id, session_b_id = await _seed(engine)
    from app.api.v1.dashboard import _summarize_sessions

    SessionLocal = _session_factory(engine)
    now = datetime.now(timezone.utc)

    async with SessionLocal() as db:
        apply_tenant_scope(db, TENANT_B)
        summary = await _summarize_sessions(db, now)
        assert [item.id for item in summary.items] == [session_b_id], (
            "tenant B's dashboard must show only its own MCP session health"
        )

    async with SessionLocal() as db:
        apply_tenant_scope(db, TENANT_A)
        summary = await _summarize_sessions(db, now)
        assert [item.id for item in summary.items] == [session_a_id]
