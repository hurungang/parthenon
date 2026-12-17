"""Shared tool catalogue, tool test and MCP Hub isolation tests (Task 5.9).

Covers projected API tools in ``GET /mcp/tools`` with owner kind/status
metadata, availability filtering for disabled/absent operations while rows and
grants remain, tool-permission route reuse, the shared tool-test route and
MCP Hub server endpoints excluding ``kind=api`` rows.
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.core.resource_types import RT_INTEGRATION_MCP_HUB
from app.db.models.identity import Role, RoleType
from app.db.models.mcp_hub import McpServer, McpTool, ToolPermission
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.main import create_app
from app.middleware.auth import JWTAuthMiddleware
from app.services.api_integration.service import ApiIntegrationService
from tests.services._api_integration_helpers import (
    create_session,
    get_operation,
    get_tools,
    get_versions,
    make_spec_v2,
    prepare_activatable,
    setup_integration,
)

BASE = "/api/v1/mcp"


def _allow_dep():
    async def _dep():
        return {"user_id": "test-user", "permissions": ["*::*"]}

    return _dep


def _bypass_jwt():
    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "test-admin", "roles": ["admin"]}
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


@pytest.fixture(autouse=True)
def _bypass_jwt_auth():
    with _bypass_jwt():
        yield


@pytest_asyncio.fixture
async def shared_env(test_engine):
    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_db(request: Request):
        from app.db.tenant_scoping import (
            apply_tenant_scope,
            register_tenant_scope_listener,
        )

        async with SessionLocal() as session:
            raw = request.headers.get("x-test-tenant")
            if raw:
                tenant_id = uuid.UUID(raw)
            else:
                root = (
                    await session.execute(
                        select(Tenant.id).where(Tenant.is_system_tenant.is_(True))
                    )
                ).scalar_one_or_none()
                tenant_id = root or uuid.uuid4()
            register_tenant_scope_listener()
            apply_tenant_scope(session, tenant_id)
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            else:
                await session.commit()

    app = create_app()
    app.dependency_overrides[get_db] = override_db
    for action in ("read", "manage", "create", "update", "delete", "execute"):
        app.dependency_overrides[
            require_permission(RT_INTEGRATION_MCP_HUB, action)
        ] = _allow_dep()

    suffix = uuid.uuid4().hex[:8]
    async with SessionLocal() as s:
        tenant = Tenant(
            id=uuid.uuid4(),
            name=f"Shared Catalogue {suffix}",
            slug=f"shared-{suffix}",
            is_system_tenant=False,
        )
        s.add(tenant)
        await s.commit()

    yield {
        "app": app,
        "tenant": tenant,
        "headers": {"x-test-tenant": str(tenant.id)},
        "SessionLocal": SessionLocal,
    }


async def _seed_active(env, *, slug=None):
    SessionLocal = env["SessionLocal"]
    tenant = env["tenant"]
    async with SessionLocal() as s:
        server = await setup_integration(s, tenant.id, slug=slug)
        version, session = await prepare_activatable(s, tenant.id, server)
        await ApiIntegrationService().activate_integration(s, tenant.id, server.id)
        tools = await get_tools(s, server.id)
        await s.commit()
        return (
            server.id,
            version.id,
            session.id,
            [(t.id, t.name, t.original_name) for t in tools],
        )


async def _all_tools(client, headers):
    resp = await client.get(f"{BASE}/tools", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp


@pytest.mark.asyncio
async def test_projected_api_tools_appear_in_catalogue_with_owner_metadata(shared_env):
    server_id, version_id, _, tools = await _seed_active(shared_env)
    app = shared_env["app"]
    headers = shared_env["headers"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await _all_tools(client, headers)
        body = resp.json()
        assert int(resp.headers["X-Total-Count"]) >= 3
        ours = {
            t["original_name"]: t
            for t in body
            if t["server_id"] == str(server_id)
        }
        assert set(ours) == {"getWidget", "createWidget", "deleteWidget"}
        get_tool = ours["getWidget"]
        assert get_tool["server_kind"] == "api"
        assert get_tool["server_status"] == "active"
        assert get_tool["availability"] == "available"
        assert get_tool["is_available"] is True
        assert get_tool["name"].endswith("____getWidget")
        assert get_tool["description"] == "Fetch one widget by id."
        assert get_tool["input_schema"]["properties"]["widget_id"]["type"] == "string"

        # GET single tool resolves with the same owner metadata.
        single = await client.get(
            f"{BASE}/tools/{get_tool['id']}", headers=headers
        )
        assert single.status_code == 200
        assert single.json()["server_kind"] == "api"
        assert single.json()["availability"] == "available"


@pytest.mark.asyncio
async def test_disabled_operation_hidden_from_catalogue_but_rows_and_grants_preserved(
    shared_env,
):
    server_id, version_id, _, tools = await _seed_active(shared_env)
    app = shared_env["app"]
    headers = shared_env["headers"]
    SessionLocal = shared_env["SessionLocal"]
    tenant = shared_env["tenant"]

    # Create role + grant on a projected tool.
    async with SessionLocal() as s:
        tool_row = next(t for t in await get_tools(s, server_id) if t.original_name == "getWidget")
        tool_id = tool_row.id
        role = Role(
            id=uuid.uuid4(), tenant_id=tenant.id,
            name=f"cat-role-{uuid.uuid4().hex[:8]}",
            role_type=RoleType.agent, is_active=True,
        )
        s.add(role)
        await s.flush()
        s.add(ToolPermission(tool_id=tool_id, role_id=role.id))
        await s.commit()
        role_id = role.id

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Grant route works on projected tool (idempotent existing row listed).
        listed = await client.get(
            f"{BASE}/tools/{tool_id}/permissions", headers=headers
        )
        assert listed.status_code == 200
        assert any(p["role_id"] == str(role_id) for p in listed.json())

    # Disable the operation via in-place cursor service.
    async with SessionLocal() as s:
        server = await ApiIntegrationService().require_integration(
            s, tenant.id, server_id
        )
        await ApiIntegrationService().update_version_operations(
            s, tenant.id, server_id, version_id,
            [{"operation_key": "getWidget", "is_selected": False}],
        )
        await s.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await _all_tools(client, headers)
        body = resp.json()
        assert all(t["id"] != str(tool_id) for t in body)
        # Single-tool resolution still answers (availability unavailable).
        single = await client.get(f"{BASE}/tools/{tool_id}", headers=headers)
        assert single.status_code == 200
        assert single.json()["availability"] == "unavailable"
        assert single.json()["is_available"] is False
        # Test route reports API tool unavailable.
        test_resp = await client.post(
            f"{BASE}/tools/{tool_id}/test",
            json={"tool_input": {"widget_id": "w1"}},
            headers=headers,
        )
        assert test_resp.status_code == 200
        assert test_resp.json()["success"] is False
        assert "not available" in test_resp.json()["error"]

    # Row + grant retained while disabled.
    async with SessionLocal() as s:
        row = await s.get(McpTool, tool_id)
        assert row is not None and row.is_active is False
        grant = (await s.execute(
            select(ToolPermission).where(ToolPermission.tool_id == tool_id)
        )).scalar_one_or_none()
        assert grant is not None

    # Re-enable restores catalogue availability with the same row id.
    async with SessionLocal() as s:
        await ApiIntegrationService().update_version_operations(
            s, tenant.id, server_id, version_id,
            [{"operation_key": "getWidget", "is_selected": True}],
        )
        await s.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await _all_tools(client, headers)
        ours = [t for t in resp.json() if t["id"] == str(tool_id)]
        assert len(ours) == 1
        assert ours[0]["availability"] == "available"
        # Grant route still sees the preserved grant.
        listed = await client.get(
            f"{BASE}/tools/{tool_id}/permissions", headers=headers
        )
        assert any(p["role_id"] == str(role_id) for p in listed.json())


@pytest.mark.asyncio
async def test_tool_test_route_executes_through_shared_dispatch(shared_env, monkeypatch):
    server_id, version_id, _, tools = await _seed_active(shared_env)
    tool_id = next(tid for tid, name, _ in tools if name.endswith("____getWidget"))
    from app.services.api_integration.rest_executor import RestExecutor

    exec_mock = AsyncMock(return_value={"success": True, "status_code": 200, "body": {"id": "w1"}})
    monkeypatch.setattr(RestExecutor, "execute", exec_mock)
    app = shared_env["app"]
    headers = shared_env["headers"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.post(
            f"{BASE}/tools/{tool_id}/test",
            json={"tool_input": {"widget_id": "w1"}},
            headers=headers,
        )
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["success"] is True
        assert body["result"]["body"] == {"id": "w1"}
        exec_mock.assert_awaited_once()

        # Schema-invalid input is rejected before executor.
        exec_mock.reset_mock()
        bad = await client.post(
            f"{BASE}/tools/{tool_id}/test",
            json={"tool_input": {}},
            headers=headers,
        )
        assert bad.status_code == 200
        assert bad.json()["success"] is False
        assert "widget_id" in bad.json()["error"]
        exec_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_mcp_hub_server_routes_exclude_kind_api_rows(shared_env):
    server_id, _, _, _ = await _seed_active(shared_env)
    app = shared_env["app"]
    headers = shared_env["headers"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.get(f"{BASE}/servers/{server_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.put(
                f"{BASE}/servers/{server_id}",
                json={"name": "Should not touch"},
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.delete(f"{BASE}/servers/{server_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.get(f"{BASE}/servers/{server_id}/tools", headers=headers)
        ).status_code == 404
        assert (
            await client.post(
                f"{BASE}/servers/{server_id}/sync", headers=headers
            )
        ).status_code == 404
        assert (
            await client.get(f"{BASE}/servers/{server_id}/sessions", headers=headers)
        ).status_code == 404
        assert (
            await client.post(
                f"{BASE}/servers/{server_id}/sessions",
                json={"name": "api-session", "auth_type": "none"},
                headers=headers,
            )
        ).status_code == 404

        # List omits the API-kind server.
        listed = await client.get(
            f"{BASE}/servers", params={"limit": 100}, headers=headers
        )
        assert listed.status_code == 200
        assert all(item["id"] != str(server_id) for item in listed.json())


@pytest.mark.asyncio
async def test_tool_permission_grant_and_revoke_routes_on_projected_tool(shared_env):
    server_id, version_id, _, tools = await _seed_active(shared_env)
    tool_id = next(tid for tid, name, _ in tools if name.endswith("____createWidget"))
    SessionLocal = shared_env["SessionLocal"]
    tenant = shared_env["tenant"]
    async with SessionLocal() as s:
        role = Role(
            id=uuid.uuid4(), tenant_id=tenant.id,
            name=f"grant-role-{uuid.uuid4().hex[:8]}",
            role_type=RoleType.agent, is_active=True,
        )
        s.add(role)
        await s.commit()
        role_id = role.id

    app = shared_env["app"]
    headers = shared_env["headers"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        grant = await client.post(
            f"{BASE}/tools/{tool_id}/permissions",
            json={"role_id": str(role_id)},
            headers=headers,
        )
        assert grant.status_code == 201, grant.text
        perm_id = grant.json()["id"]
        dup = await client.post(
            f"{BASE}/tools/{tool_id}/permissions",
            json={"role_id": str(role_id)},
            headers=headers,
        )
        assert dup.status_code == 409
        listed = await client.get(
            f"{BASE}/tools/{tool_id}/permissions", headers=headers
        )
        assert [p["id"] for p in listed.json()] == [perm_id]
        revoke = await client.delete(
            f"{BASE}/tools/{tool_id}/permissions/{perm_id}", headers=headers
        )
        assert revoke.status_code == 204
        assert (
            await client.get(f"{BASE}/tools/{tool_id}/permissions", headers=headers)
        ).json() == []
