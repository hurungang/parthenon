"""Internal MCP proxy kind-based dispatch tests (Task 5.6 / S38–S45).

Verifies the shared wire contract dispatches ``kind=mcp`` to the existing
MCP engine path and ``kind=api`` to the REST executor, rejects unknown /
inactive / draft / disabled / absent tools fail-closed before any outbound
HTTP call, validates input schema, preserves tenant scoping, and fails closed
without a service certificate.
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.core.tenant_context import TenantContext
from app.db.models.agents import AgentRole, AgentRoleMcpSession
from app.db.models.api_integration import (
    ApiOperationSyncStatus,
    ApiVersionStatus,
)
from app.db.models.mcp_hub import (
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpTool,
)
from app.db.session import get_db
from app.services.api_integration.service import ApiIntegrationService
from tests.services._api_integration_helpers import (
    create_session,
    get_operation,
    get_tools,
    get_versions,
    make_tenant,
    prepare_activatable,
    setup_integration,
)

PROXY_URL = "/api/v1/internal/mcp/proxy-tool"


def _build_app(db, tenant_ctx: TenantContext, *, bypass_cert: bool = True) -> FastAPI:
    from app.api.v1.internal.mcp_proxy import InternalMcpProxyRouter

    app = FastAPI()
    app.include_router(InternalMcpProxyRouter, prefix="/api/v1")

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    if bypass_cert:
        app.dependency_overrides[require_service_certificate] = lambda: None
        app.dependency_overrides[require_internal_tenant_context] = lambda: tenant_ctx
    return app


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _active_api(db):
    tenant = await make_tenant(db)
    server = await setup_integration(db, tenant.id)
    version, session = await prepare_activatable(db, tenant.id, server)
    await ApiIntegrationService().activate_integration(db, tenant.id, server.id)
    tool = next(
        t for t in await get_tools(db, server.id) if t.original_name == "getWidget"
    )
    tenant_ctx = TenantContext(tenant_id=tenant.id, slug=tenant.slug, name=tenant.name)
    return tenant, server, version, session, tool, tenant_ctx


@pytest.mark.asyncio
async def test_api_kind_dispatches_to_rest_executor_with_same_wire_contract(
    db_session, monkeypatch
):
    tenant, server, version, session, tool, tenant_ctx = await _active_api(db_session)
    executor_mock = AsyncMock(
        return_value={"success": True, "status_code": 200, "body": {"id": "w1"}}
    )
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute",
        executor_mock,
    )
    app = _build_app(db_session, tenant_ctx)
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL,
            json={"tool_name": tool.name, "tool_args": {"widget_id": "w1"}},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {
        "success": True,
        "status_code": 200,
        "body": {"id": "w1"},
    }
    executor_mock.assert_awaited_once()
    kwargs = executor_mock.await_args.kwargs
    assert kwargs["tool"].id == tool.id
    assert kwargs["tool_input"] == {"widget_id": "w1"}
    assert kwargs["resolved_session"].id == session.id


@pytest.mark.asyncio
async def test_api_dispatch_input_validation_rejects_before_executor(
    db_session, monkeypatch
):
    tenant, server, version, session, tool, tenant_ctx = await _active_api(db_session)
    executor_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute",
        executor_mock,
    )
    app = _build_app(db_session, tenant_ctx)
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL,
            json={"tool_name": tool.name, "tool_args": {}},
        )
    assert resp.status_code == 422
    assert "widget_id" in resp.json()["detail"]
    executor_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_api_dispatch_rejects_unknown_disabled_draft_and_absent_tools(
    db_session, monkeypatch
):
    tenant, server, version, session, tool, tenant_ctx = await _active_api(db_session)
    tool_name = tool.name
    executor_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute",
        executor_mock,
    )
    app = _build_app(db_session, tenant_ctx)
    async with await _client(app) as client:
        # Unknown tool
        resp = await client.post(
            PROXY_URL, json={"tool_name": "nope____missing", "tool_args": {}}
        )
        assert resp.status_code == 404

        # Draft/inactive integration: mutate server status, keep tool active.
        server.status = McpServerStatus.inactive
        await db_session.flush()
        resp = await client.post(
            PROXY_URL, json={"tool_name": tool_name, "tool_args": {"widget_id": "w1"}}
        )
        assert resp.status_code == 404
        server.status = McpServerStatus.active
        await db_session.flush()

        # Disabled operation (tool.is_active false).
        tool.is_active = False
        await db_session.flush()
        resp = await client.post(
            PROXY_URL, json={"tool_name": tool_name, "tool_args": {"widget_id": "w1"}}
        )
        assert resp.status_code == 404
        tool.is_active = True
        await db_session.flush()

        # Absent projection link.
        original_op_id = tool.api_operation_id
        tool.api_operation_id = None
        await db_session.flush()
        resp = await client.post(
            PROXY_URL, json={"tool_name": tool_name, "tool_args": {"widget_id": "w1"}}
        )
        assert resp.status_code == 404
        tool.api_operation_id = original_op_id
        await db_session.flush()

        # Operation exists but unselected in the active version.
        op = await get_operation(db_session, version.id, "getWidget")
        op.is_selected = False
        await db_session.flush()
        resp = await client.post(
            PROXY_URL, json={"tool_name": tool_name, "tool_args": {"widget_id": "w1"}}
        )
        assert resp.status_code == 404

    executor_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_api_dispatch_resolves_integration_default_session(db_session, monkeypatch):
    tenant, server, version, session, tool, tenant_ctx = await _active_api(db_session)
    executor_mock = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute",
        executor_mock,
    )
    # No agent_role_id supplied: default/sole active integration session is used.
    app = _build_app(db_session, tenant_ctx)
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL,
            json={"tool_name": tool.name, "tool_args": {"widget_id": "w1"}},
        )
    assert resp.status_code == 200
    assert executor_mock.await_args.kwargs["resolved_session"].id == session.id


@pytest.mark.asyncio
async def test_api_dispatch_tenant_scoped_resolution_fails_cross_tenant(
    db_session, monkeypatch
):
    from app.db.tenant_scoping import apply_tenant_scope, register_tenant_scope_listener

    tenant, server, version, session, tool, tenant_ctx = await _active_api(db_session)
    other = await make_tenant(db_session, "other")
    executor_mock = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute",
        executor_mock,
    )
    register_tenant_scope_listener()
    apply_tenant_scope(db_session, other.id)
    app = _build_app(db_session, TenantContext(
        tenant_id=other.id, slug=other.slug, name=other.name
    ))
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL,
            json={"tool_name": tool.name, "tool_args": {"widget_id": "w1"}},
        )
    assert resp.status_code == 404
    executor_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_mcp_kind_takes_existing_engine_path(db_session, monkeypatch):
    tenant = await make_tenant(db_session)
    server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name="MCP Server",
        slug="mcp-test",
        kind=McpServerKind.mcp,
        base_url="https://mcp.test",
        status=McpServerStatus.active,
    )
    db_session.add(server)
    await db_session.flush()
    mcp_session = McpSession(
        id=uuid.uuid4(),
        server_id=server.id,
        name="s1",
        auth_type="api_key",
        is_active=True,
        is_default=True,
    )
    tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        server_id=server.id,
        name="mcp-test____ping",
        original_name="ping",
        description="ping",
        input_schema={"type": "object", "properties": {}},
        is_active=True,
    )
    role = AgentRole(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"r-{uuid.uuid4().hex[:8]}"
    )
    db_session.add_all([mcp_session, tool, role])
    await db_session.flush()
    db_session.add(AgentRoleMcpSession(
        role_id=role.id, mcp_session_id=mcp_session.id, server_id=server.id
    ))
    await db_session.flush()

    engine_mock = AsyncMock(return_value={"content": [{"type": "text", "text": "pong"}]})
    monkeypatch.setattr(
        "app.services.mcp.proxy.McpProxyEngine.call_tool", engine_mock
    )
    api_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.api_integration.rest_executor.RestExecutor.execute", api_mock
    )
    tenant_ctx = TenantContext(tenant_id=tenant.id, slug=tenant.slug, name=tenant.name)
    app = _build_app(db_session, tenant_ctx)
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL,
            json={
                "tool_name": "mcp-test____ping",
                "tool_args": {},
                "agent_role_id": str(role.id),
            },
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"] == {"content": [{"type": "text", "text": "pong"}]}
    engine_mock.assert_awaited_once()
    assert engine_mock.await_args.kwargs["session_id"] == str(mcp_session.id)
    api_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_proxy_endpoint_fails_closed_without_service_certificate(db_session):
    tenant_ctx = TenantContext(
        tenant_id=uuid.uuid4(), slug="no-cert", name="no-cert"
    )
    app = _build_app(db_session, tenant_ctx, bypass_cert=False)
    async with await _client(app) as client:
        resp = await client.post(
            PROXY_URL, json={"tool_name": "x____y", "tool_args": {}}
        )
    assert resp.status_code in (401, 403, 422)
