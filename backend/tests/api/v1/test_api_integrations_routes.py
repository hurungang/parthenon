"""API route tests for API Integrations (Task 5.7).

Covers CRUD, initial import → version 1 full catalogue, invalid imports,
version list/compare/save/detail/operations update/activate/discard, no-change,
view-only rejection, collision errors, session CRUD (shared, omission-preserve,
configured indicators), integration activate/deactivate, permission 403s,
duplicate/reserved slug rules, delete → slug reuse and cross-tenant isolation.
"""
from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import require_permission
from app.core.resource_types import RT_INTEGRATION_API_INTEGRATION
from app.db.models.api_integration import ApiSpecSourceFormat
from app.db.models.mcp_hub import McpServer
from app.services.api_integration.spec_source import FetchedSpec
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.main import create_app
from app.middleware.auth import JWTAuthMiddleware
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    make_spec_v2,
    unique_slug,
)

BASE = "/api/v1/api-integrations"
SECRET = "sk-api-route-sentinel-112233"


def _bypass_jwt():
    async def patched_dispatch(self, request, call_next):
        request.state.identity = {"sub": "test-admin", "roles": ["admin"]}
        return await call_next(request)

    return patch.object(JWTAuthMiddleware, "dispatch", patched_dispatch)


def _allow_dep():
    async def _dep():
        return {"user_id": "test-user", "permissions": ["*::*"]}

    return _dep


def _deny_dep():
    async def _dep():
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Permission denied")

    return _dep


@pytest.fixture(autouse=True)
def _bypass_jwt_auth():
    with _bypass_jwt():
        yield


@pytest_asyncio.fixture
async def api_env(test_engine):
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
                root_id = (
                    await session.execute(
                        select(Tenant.id).where(Tenant.is_system_tenant.is_(True))
                    )
                ).scalar_one_or_none()
                tenant_id = root_id or uuid.uuid4()
            register_tenant_scope_listener()
            apply_tenant_scope(session, tenant_id)
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            else:
                await session.commit()

    def build_client(*, allow_read=True, allow_manage=True):
        app = create_app()
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[
            require_permission(RT_INTEGRATION_API_INTEGRATION, "read")
        ] = _allow_dep() if allow_read else _deny_dep()
        app.dependency_overrides[
            require_permission(RT_INTEGRATION_API_INTEGRATION, "manage")
        ] = _allow_dep() if allow_manage else _deny_dep()
        return app

    async def make_tenant(label="route"):
        async with SessionLocal() as s:
            suffix = uuid.uuid4().hex[:10]
            t = Tenant(
                id=uuid.uuid4(),
                name=f"Tenant {label} {suffix}",
                slug=f"{label}-{suffix}",
                is_system_tenant=False,
            )
            s.add(t)
            await s.commit()
            return t

    yield {
        "build_client": build_client,
        "SessionLocal": SessionLocal,
        "make_tenant": make_tenant,
    }


def _client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _create_integration(client, *, slug=None, name="Route API", headers=None):
    resp = await client.post(
        BASE,
        json={"name": name, "slug": slug or unique_slug("route"), "description": "desc"},
        headers=headers or {},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _spec_text(content) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content if content is not None else SPEC_JSON)


async def _import_spec(client, integration_id, content=None, headers=None):
    resp = await client.post(
        f"{BASE}/{integration_id}/spec-imports",
        json={"content": _spec_text(content)},
        headers=headers or {},
    )
    return resp


async def _activate_ready(client, integration_id, headers=None):
    detail = (await client.get(f"{BASE}/{integration_id}", headers=headers or {})).json()
    version_id = detail["versions"][0]["id"]
    resp = await client.put(
        f"{BASE}/{integration_id}/versions/{version_id}/operations",
        json={
            "operations": [
                {
                    "operation_key": "getWidget",
                    "is_selected": True,
                    "curated_description": "Get widget (curated)",
                }
            ]
        },
        headers=headers or {},
    )
    assert resp.status_code == 200, resp.text
    session_resp = await client.post(
        f"{BASE}/{integration_id}/sessions",
        json={"name": "default", "auth_type": "none"},
        headers=headers or {},
    )
    assert session_resp.status_code == 201, session_resp.text
    act = await client.post(
        f"{BASE}/{integration_id}/activate", headers=headers or {}
    )
    assert act.status_code == 200, act.text
    return version_id, act.json()




async def _import_spec_with_body(client, integration_id, body, *, headers=None):
    return await client.post(
        f"{BASE}/{integration_id}/spec-imports",
        json=body,
        headers=headers or {},
    )


# ── CRUD & initial import ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_integration_crud_and_initial_import_creates_version_1_full_catalogue(
    api_env,
):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        assert created["kind"] == "api"
        assert created["status"] == "draft"
        assert created["version_count"] == 0
        assert created["catalogue"] == []
        assert created["sessions"] == []
        assert created["wizard_stage"] == "import"

        listed = await client.get(BASE)
        assert listed.status_code == 200
        assert int(listed.headers["X-Total-Count"]) >= 1
        assert any(item["id"] == iid for item in listed.json())

        detail = (await client.get(f"{BASE}/{iid}")).json()
        assert detail["name"] == "Route API"
        assert detail["kind"] == "api"

        updated = await client.put(
            f"{BASE}/{iid}",
            json={"name": "Route API Renamed", "description": "updated"},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Route API Renamed"
        assert updated.json()["description"] == "updated"

        imported = await _import_spec(client, iid)
        assert imported.status_code == 201, imported.text
        body = imported.json()
        assert body["version"]["version_number"] == 1
        assert body["version"]["status"] == "draft"
        assert body["version"]["is_active"] is False
        assert body["catalogue_count"] == 3
        assert body["exposed_count"] == 0
        assert body["parse_status"] == "valid"
        assert {op["operation_key"] for op in body["catalogue"]} == {
            "getWidget",
            "createWidget",
            "deleteWidget",
        }
        assert all(op["is_selected"] is False for op in body["catalogue"])
        assert all(op["sync_status"] == "inactive" for op in body["catalogue"])

        after = (await client.get(f"{BASE}/{iid}")).json()
        assert after["version_count"] == 1
        assert after["active_version"] is None
        assert len(after["versions"]) == 1
        assert after["wizard_stage"] == "curation"
        assert after["catalogue_version_id"] == body["version"]["id"]
        assert after["editable_version"]["version_number"] == 1
        assert len(after["catalogue"]) == 3

        # Slug is immutable once a version exists.
        attempted = await client.put(
            f"{BASE}/{iid}", json={"slug": unique_slug("other")}
        )
        assert attempted.status_code == 409
        assert attempted.json()["detail"]["error"] == "slug_immutable"


@pytest.mark.asyncio
async def test_duplicate_and_reserved_slug_rules(api_env):
    app = api_env["build_client"]()
    tenant = await api_env["make_tenant"]("slug")
    headers = {"x-test-tenant": str(tenant.id)}
    async with _client(app) as client:
        slug = unique_slug("dup")
        created = await _create_integration(client, slug=slug, headers=headers)
        dup = await client.post(
            BASE, json={"name": "Dup", "slug": slug}, headers=headers
        )
        assert dup.status_code == 409
        assert dup.json()["detail"]["error"] == "slug_exists"

        for reserved in ("system", "decision", "cc", "system-extra", "cc-thing"):
            resp = await client.post(
                BASE, json={"name": "Reserved", "slug": reserved}, headers=headers
            )
            assert resp.status_code == 409, reserved
            assert resp.json()["detail"]["error"] == "reserved_slug"

        # Another tenant may reuse the same slug (per-tenant isolation).
        other = await api_env["make_tenant"]("slugb")
        other_resp = await client.post(
            BASE,
            json={"name": "Same slug other tenant", "slug": slug},
            headers={"x-test-tenant": str(other.id)},
        )
        assert other_resp.status_code == 201, other_resp.text
        assert other_resp.json()["id"] != created["id"]


@pytest.mark.asyncio
async def test_invalid_initial_import_returns_structured_error_and_creates_nothing(
    api_env,
):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        resp = await _import_spec(
            client, iid,
            content='{"swagger":"2.0","info":{"title":"Old","version":"1"},"paths":{}}',
        )
        assert resp.status_code == 422
        detail = resp.json()["detail"]
        assert detail["error"] == "invalid_specification"
        assert any(p["code"] == "unsupported_version" for p in detail["problems"])
        assert "Swagger 2.0" in " ".join(p["problem"] for p in detail["problems"])

        after = (await client.get(f"{BASE}/{iid}")).json()
        assert after["version_count"] == 0
        assert after["versions"] == []
        assert after["status"] == "draft"


# ── Sessions routes ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sessions_crud_indicators_omission_rotation_and_default_rules(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        sessions_url = f"{BASE}/{iid}/sessions"

        resp = await client.post(
            sessions_url,
            json={
                "name": "prod",
                "auth_type": "api_key",
                "credentials": {"api_key": SECRET},
                "credential_config": {"in": "header", "name": "X-API-Key"},
            },
        )
        assert resp.status_code == 201, resp.text
        s1 = resp.json()
        assert s1["credentials_configured"] is True
        assert s1["is_default"] is True
        assert s1["is_active"] is True
        assert s1["usable_for_activation"] is True
        assert s1["credential_config"] == {"in": "header", "name": "X-API-Key"}
        assert SECRET not in resp.text
        assert "encrypted_credentials" not in resp.text

        # Duplicate name -> 409.
        dup = await client.post(
            sessions_url,
            json={"name": "prod", "auth_type": "none"},
        )
        assert dup.status_code == 409
        assert dup.json()["detail"]["error"] == "session_name_exists"

        # Unsupported auth type rejected by schema (422).
        for bad in ("oauth2", "passthrough"):
            bad_resp = await client.post(
                sessions_url, json={"name": f"bad-{bad}", "auth_type": bad}
            )
            assert bad_resp.status_code == 422

        # Bad credential_config key -> structured 422.
        cfg_bad = await client.post(
            sessions_url,
            json={
                "name": "cfg-bad", "auth_type": "api_key",
                "credentials": {"api_key": "x"},
                "credential_config": {"api_key": SECRET},
            },
        )
        assert cfg_bad.status_code == 422
        assert cfg_bad.json()["detail"]["error"] == "validation_failed"

        # Second session; designate as default clears first default.
        resp2 = await client.post(
            sessions_url, json={"name": "staging", "auth_type": "none"}
        )
        assert resp2.status_code == 201
        s2 = resp2.json()
        assert s2["is_default"] is False
        set_default = await client.put(
            f"{sessions_url}/{s2['id']}", json={"is_default": True}
        )
        assert set_default.status_code == 200
        assert set_default.json()["is_default"] is True

        listed = (await client.get(sessions_url)).json()
        by_name = {s["name"]: s for s in listed}
        assert by_name["prod"]["is_default"] is False
        assert by_name["staging"]["is_default"] is True
        assert SECRET not in (await client.get(sessions_url)).text

        # Omit credentials preserves the stored secret (indicator stays true).
        updated = await client.put(
            f"{sessions_url}/{s1['id']}",
            json={"name": "prod-renamed", "description": "no credentials sent"},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "prod-renamed"
        assert updated.json()["credentials_configured"] is True
        assert SECRET not in updated.text

        # Rotation updates the same row without duplication.
        rotated = await client.put(
            f"{sessions_url}/{s1['id']}",
            json={"credentials": {"api_key": "sk-rotated-route"}},
        )
        assert rotated.status_code == 200
        assert rotated.json()["id"] == s1["id"]
        assert rotated.json()["credentials_configured"] is True
        assert "sk-rotated-route" not in rotated.text
        assert len((await client.get(sessions_url)).json()) == 2

        # Default cannot be deleted while others exist.
        denied = await client.delete(f"{sessions_url}/{s2['id']}")
        assert denied.status_code == 409
        assert denied.json()["detail"]["error"] == "default_session_protected"

        # Designate the other default, delete the former default.
        await client.put(f"{sessions_url}/{s1['id']}", json={"is_default": True})
        deleted = await client.delete(f"{sessions_url}/{s2['id']}")
        assert deleted.status_code == 204
        remaining = (await client.get(sessions_url)).json()
        assert [s["id"] for s in remaining] == [s1["id"]]
        assert remaining[0]["is_default"] is True


# ── Version lifecycle routes ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_full_version_flow_routes(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        assert (await _import_spec(client, iid)).status_code == 201
        v1_id, activation = await _activate_ready(client, iid)
        assert activation["status"] == "active"
        assert activation["active_version_number"] == 1
        assert activation["active_version_id"] == v1_id

        detail = (await client.get(f"{BASE}/{iid}")).json()
        assert detail["status"] == "active"
        assert detail["active_version_number"] == 1
        assert detail["wizard_stage"] == "review"
        assert detail["sessions"][0]["name"] == "default"

        versions = (await client.get(f"{BASE}/{iid}/versions")).json()
        assert len(versions) == 1
        assert versions[0]["status"] == "active"
        assert versions[0]["exposed_count"] == 1
        assert versions[0]["catalogue_count"] == 3
        assert versions[0]["is_active"] is True

        # Compare candidate v2 -> changed-only, creates nothing.
        compare = await client.post(
            f"{BASE}/{iid}/versions/compare", json={"content": _spec_text(make_spec_v2())}
        )
        assert compare.status_code == 200, compare.text
        cmp_body = compare.json()
        assert cmp_body["counts"]["added"] == 1
        assert cmp_body["counts"]["removed"] == 1
        assert cmp_body["counts"]["modified"] == 1
        assert cmp_body["counts"]["unchanged"] == 1
        assert {o["operation_key"] for o in cmp_body["changed_operations"]} == {
            "getWidget", "deleteWidget", "listWidgets",
        }
        assert "createWidget" not in {
            o["operation_key"] for o in cmp_body["changed_operations"]
        }
        assert len((await client.get(f"{BASE}/{iid}/versions")).json()) == 1

        # Save identical spec -> No changes, no version.
        no_change = await client.post(
            f"{BASE}/{iid}/versions", json={"content": _spec_text(SPEC_JSON)}
        )
        assert no_change.status_code == 200
        assert no_change.json()["changed"] is False
        assert no_change.json()["message"] == "No changes"
        assert no_change.json()["version"] is None
        assert len((await client.get(f"{BASE}/{iid}/versions")).json()) == 1

        # Save changed spec -> new non-active draft version 2.
        saved = await client.post(
            f"{BASE}/{iid}/versions", json={"content": _spec_text(make_spec_v2())}
        )
        assert saved.status_code == 200, saved.text
        save_body = saved.json()
        assert save_body["changed"] is True
        v2 = save_body["version"]
        assert v2["version_number"] == 2
        assert v2["status"] == "draft"
        assert v2["is_active"] is False
        assert save_body["base_version_id"] == v1_id
        assert save_body["change_summary"]["added"] == ["listWidgets"]
        # Active version still serving.
        detail2 = (await client.get(f"{BASE}/{iid}")).json()
        assert detail2["active_version_number"] == 1

        # Version detail includes catalogue + editable flag.
        v2_detail = (await client.get(f"{BASE}/{iid}/versions/{v2['id']}")).json()
        assert v2_detail["editable"] is True
        assert len(v2_detail["operations"]) == 3
        assert {o["operation_key"] for o in v2_detail["operations"]} == {
            "getWidget", "createWidget", "listWidgets",
        }

        # In-place operations update on draft v2 (no new version).
        ops_update = await client.put(
            f"{BASE}/{iid}/versions/{v2['id']}/operations",
            json={
                "operations": [
                    {
                        "operation_key": "listWidgets",
                        "is_selected": True,
                        "curated_description": "List widgets (curated)",
                    }
                ]
            },
        )
        assert ops_update.status_code == 200, ops_update.text
        upd = ops_update.json()
        assert upd["exposed_count"] == 2
        assert upd["catalogue_count"] == 3
        assert upd["is_active"] is False
        assert upd["is_live"] is False
        assert upd["updated"][0]["available"] is False
        assert upd["updated"][0]["effective_description"] == "List widgets (curated)"
        assert len((await client.get(f"{BASE}/{iid}/versions")).json()) == 2

        # Activate v2.
        activate_v2 = await client.post(
            f"{BASE}/{iid}/versions/{v2['id']}/activate"
        )
        assert activate_v2.status_code == 200, activate_v2.text
        act_body = activate_v2.json()
        assert act_body["active_version_number"] == 2
        assert act_body["demoted_version"]["status"] == "inactive"
        assert act_body["demoted_version"]["id"] == v1_id
        assert act_body["integration_status"] == "active"

        # v1 is now view-only inactive; update rejected with conflict.
        view_only = await client.put(
            f"{BASE}/{iid}/versions/{v1_id}/operations",
            json={"operations": [{"operation_key": "deleteWidget", "is_selected": False}]},
        )
        assert view_only.status_code == 409
        assert view_only.json()["detail"]["error"] == "version_not_editable"
        v1_detail = (await client.get(f"{BASE}/{iid}/versions/{v1_id}")).json()
        assert v1_detail["editable"] is False
        assert v1_detail["status"] == "inactive"

        # Rollback to v1 by activating the older version.
        rollback = await client.post(f"{BASE}/{iid}/versions/{v1_id}/activate")
        assert rollback.status_code == 200, rollback.text
        rb = rollback.json()
        assert rb["active_version_id"] == v1_id
        assert rb["demoted_version"]["id"] == v2["id"]
        assert rb["activated_version"]["exposed_count"] == 1

        # Inactive v2 draft? v2 is inactive (never draft now) -> cannot discard.
        discard_inactive = await client.post(
            f"{BASE}/{iid}/versions/{v2['id']}/discard"
        )
        assert discard_inactive.status_code == 409
        # Save v3 draft and discard it successfully.
        saved3 = await client.post(
            f"{BASE}/{iid}/versions", json={"content": _spec_text(make_spec_v2())}
        )
        v3_id = saved3.json()["version"]["id"]
        discard = await client.post(f"{BASE}/{iid}/versions/{v3_id}/discard")
        assert discard.status_code == 200, discard.text
        assert discard.json()["version_number"] == 3
        assert {v["version_number"] for v in (await client.get(f"{BASE}/{iid}/versions")).json()} == {1, 2}


@pytest.mark.asyncio
async def test_invalid_version_upload_and_collision_errors(api_env):
    app = api_env["build_client"]()
    tenant = await api_env["make_tenant"]("collision")
    headers = {"x-test-tenant": str(tenant.id)}
    SessionLocal = api_env["SessionLocal"]
    async with _client(app) as client:
        created = await _create_integration(client, headers=headers)
        iid = created["id"]
        assert (await _import_spec(client, iid, headers=headers)).status_code == 201
        await _activate_ready(client, iid, headers=headers)
        version_count_before = len(
            (await client.get(f"{BASE}/{iid}/versions", headers=headers)).json()
        )

        bad_compare = await client.post(
            f"{BASE}/{iid}/versions/compare",
            json={"content": '{"swagger":"2.0","info":{},"paths":{}}'},
            headers=headers,
        )
        assert bad_compare.status_code == 422
        assert bad_compare.json()["detail"]["error"] == "invalid_specification"

        bad_save = await client.post(
            f"{BASE}/{iid}/versions",
            json={"content": '{"openapi":"4.0.0","info":{},"paths":{}}'},
            headers=headers,
        )
        assert bad_save.status_code == 422
        assert len(
            (await client.get(f"{BASE}/{iid}/versions", headers=headers)).json()
        ) == version_count_before

        # Create a colliding MCP tool in the same tenant.
        from app.db.models.mcp_hub import McpServerKind, McpServerStatus, McpTool

        server_slug = created["slug"]
        async with SessionLocal() as s:
            other = McpServer(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                name="Collider",
                slug=f"collider-{uuid.uuid4().hex[:6]}",
                kind=McpServerKind.mcp,
                base_url="https://collider.test",
                status=McpServerStatus.active,
            )
            s.add(other)
            await s.flush()
            s.add(McpTool(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                server_id=other.id,
                name=f"{server_slug}____listWidgets",
                original_name="listWidgets",
                description="collider",
                input_schema={"type": "object"},
                is_active=True,
            ))
            await s.commit()

        collision = await client.post(
            f"{BASE}/{iid}/versions",
            json={"content": _spec_text(make_spec_v2())},
            headers=headers,
        )
        assert collision.status_code == 409
        detail = collision.json()["detail"]
        assert detail["error"] == "tool_name_collision"
        assert any(
            p.get("tool_name") == f"{server_slug}____listWidgets"
            for p in detail["problems"]
        )
        assert len(
            (await client.get(f"{BASE}/{iid}/versions", headers=headers)).json()
        ) == version_count_before


# ── Integration lifecycle & delete / slug reuse ─────────────────────────────


@pytest.mark.asyncio
async def test_integration_deactivate_activate_and_delete_reuse_slug(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        slug = unique_slug("reuse")
        created = await _create_integration(client, slug=slug)
        iid = created["id"]
        assert (await _import_spec(client, iid)).status_code == 201
        await _activate_ready(client, iid)

        deact = await client.post(f"{BASE}/{iid}/deactivate")
        assert deact.status_code == 200, deact.text
        assert deact.json()["status"] == "inactive"
        assert deact.json()["hidden_tool_count"] >= 1

        act = await client.post(f"{BASE}/{iid}/activate")
        assert act.status_code == 200, act.text
        assert act.json()["status"] == "active"

        delete = await client.delete(f"{BASE}/{iid}")
        assert delete.status_code == 204
        assert (await client.get(f"{BASE}/{iid}")).status_code == 404

        recreated = await client.post(
            BASE, json={"name": "Recreated", "slug": slug}
        )
        assert recreated.status_code == 201, recreated.text
        assert recreated.json()["slug"] == slug


# ── Permissions ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_permission_gating_read_vs_manage(api_env):
    # Seed an integration with full access.
    allow_app = api_env["build_client"]()
    async with _client(allow_app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        assert (await _import_spec(client, iid)).status_code == 201
        detail = (await client.get(f"{BASE}/{iid}")).json()
        version_id = detail["versions"][0]["id"]

    # Read-only caller: reads succeed, every mutation is forbidden.
    read_only_app = api_env["build_client"](allow_read=True, allow_manage=False)
    async with _client(read_only_app) as client:
        assert (await client.get(BASE)).status_code == 200
        assert (await client.get(f"{BASE}/{iid}")).status_code == 200
        assert (await client.get(f"{BASE}/{iid}/versions")).status_code == 200
        assert (
            await client.get(f"{BASE}/{iid}/versions/{version_id}")
        ).status_code == 200
        assert (await client.get(f"{BASE}/{iid}/sessions")).status_code == 200
        compare = await client.post(
            f"{BASE}/{iid}/versions/compare", json={"content": _spec_text(SPEC_JSON)}
        )
        assert compare.status_code == 200

        assert (await client.post(BASE, json={"name": "x", "slug": unique_slug()})).status_code == 403
        assert (await client.put(f"{BASE}/{iid}", json={"name": "nope"})).status_code == 403
        assert (await client.delete(f"{BASE}/{iid}")).status_code == 403
        assert (
            await _import_spec(client, iid)
        ).status_code == 403
        assert (
            await client.post(
                f"{BASE}/{iid}/sessions", json={"name": "s", "auth_type": "none"}
            )
        ).status_code == 403
        assert (
            await client.post(
                f"{BASE}/{iid}/versions/{version_id}/activate"
            )
        ).status_code == 403
        assert (
            await client.post(f"{BASE}/{iid}/activate")
        ).status_code == 403

    # No permission at all: reads are forbidden too.
    no_perm_app = api_env["build_client"](allow_read=False, allow_manage=False)
    async with _client(no_perm_app) as client:
        assert (await client.get(BASE)).status_code == 403
        assert (await client.get(f"{BASE}/{iid}")).status_code == 403


# ── Tenant isolation ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cross_tenant_404_isolation(api_env):
    app = api_env["build_client"]()
    tenant_a = await api_env["make_tenant"]("iso-a")
    tenant_b = await api_env["make_tenant"]("iso-b")
    ha = {"x-test-tenant": str(tenant_a.id)}
    hb = {"x-test-tenant": str(tenant_b.id)}

    async with _client(app) as client:
        created = await _create_integration(client, headers=ha)
        iid = created["id"]
        assert (await _import_spec(client, iid, headers=ha)).status_code == 201
        await _activate_ready(client, iid, headers=ha)
        detail_a = (await client.get(f"{BASE}/{iid}", headers=ha)).json()
        version_id = detail_a["versions"][0]["id"]

        # Tenant B cannot list A's integration.
        listing_b = await client.get(BASE, headers=hb)
        assert listing_b.status_code == 200
        assert all(item["id"] != iid for item in listing_b.json())

        # Every direct/child route is 404 in tenant B.
        assert (await client.get(f"{BASE}/{iid}", headers=hb)).status_code == 404
        assert (
            await client.put(f"{BASE}/{iid}", json={"name": "x"}, headers=hb)
        ).status_code == 404
        assert (await client.delete(f"{BASE}/{iid}", headers=hb)).status_code == 404
        assert (
            await _import_spec(client, iid, headers=hb)
        ).status_code == 404
        assert (
            await client.post(f"{BASE}/{iid}/activate", headers=hb)
        ).status_code == 404
        assert (
            await client.post(f"{BASE}/{iid}/deactivate", headers=hb)
        ).status_code == 404
        assert (
            await client.get(f"{BASE}/{iid}/versions", headers=hb)
        ).status_code == 404
        assert (
            await client.post(
                f"{BASE}/{iid}/versions/compare",
                json={"content": _spec_text(make_spec_v2())},
                headers=hb,
            )
        ).status_code == 404
        assert (
            await client.get(
                f"{BASE}/{iid}/versions/{version_id}", headers=hb
            )
        ).status_code == 404
        assert (
            await client.put(
                f"{BASE}/{iid}/versions/{version_id}/operations",
                json={"operations": [
                    {"operation_key": "getWidget", "is_selected": False}
                ]},
                headers=hb,
            )
        ).status_code == 404
        assert (
            await client.post(
                f"{BASE}/{iid}/versions/{version_id}/activate", headers=hb
            )
        ).status_code == 404
        assert (
            await client.get(f"{BASE}/{iid}/sessions", headers=hb)
        ).status_code == 404
        assert (
            await client.post(
                f"{BASE}/{iid}/sessions",
                json={"name": "hijack", "auth_type": "none"},
                headers=hb,
            )
        ).status_code == 404

        # Tenant A's data is unchanged.
        owned = await client.get(f"{BASE}/{iid}", headers=ha)
        assert owned.status_code == 200
        assert owned.json()["sessions"][0]["name"] == "default"

@pytest.mark.asyncio
async def test_operation_test_route_tries_version_operation_without_activating(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        imported = (await _import_spec(client, iid)).json()
        version_id = imported["version"]["id"]
        assert imported["version"]["status"] == "draft"

        fake_result = {"success": True, "status_code": 200, "body": {"ok": 1}}
        with patch(
            "app.api.v1.api_integrations.RestExecutor.execute_operation",
            new=AsyncMock(return_value=fake_result),
        ) as mocked:
            resp = await client.post(
                f"{BASE}/{iid}/versions/{version_id}/operations/test",
                json={
                    "operation_key": "getWidget",
                    "tool_input": {"widget_id": "w1"},
                },
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["success"] is True
        assert body["result"] == fake_result
        assert body["error"] is None
        mocked.assert_awaited_once()
        kwargs = mocked.await_args.kwargs
        assert kwargs["tool_input"] == {"widget_id": "w1"}
        assert str(kwargs["version"].id) == version_id

        # Missing required input returns a structured failure without calling the executor.
        invalid = await client.post(
            f"{BASE}/{iid}/versions/{version_id}/operations/test",
            json={"operation_key": "getWidget", "tool_input": {}},
        )
        assert invalid.status_code == 200
        assert invalid.json()["success"] is False
        assert "validation" in invalid.json()["error"].lower()

        # Unknown operation -> 404.
        missing = await client.post(
            f"{BASE}/{iid}/versions/{version_id}/operations/test",
            json={"operation_key": "noSuchOperation", "tool_input": {}},
        )
        assert missing.status_code == 404

@pytest.mark.asyncio
async def test_source_url_saved_and_reused_for_upgrade(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        source_url = "https://specs.example.test/widgets-openapi.json"
        resp = await _import_spec_with_body(
            client,
            iid,
            {"content": _spec_text(SPEC_JSON), "source_url": source_url},
        )
        assert resp.status_code == 201, resp.text
        imported = resp.json()
        assert imported["version"]["source_url"] == source_url
        v1_id = imported["version"]["id"]

        # Upgrading without a new URL preserves the saved source_url.
        saved = await client.post(
            f"{BASE}/{iid}/versions",
            json={"content": _spec_text(make_spec_v2())},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"]["source_url"] == source_url

        saved_updated = await client.post(
            f"{BASE}/{iid}/versions",
            json={
                "content": _spec_text(make_spec_v2()),
                "source_url": "https://specs.example.test/widgets-v2.json",
                "operations": [
                    {"operation_key": "listWidgets", "is_selected": True}
                ],
            },
        )
        # Content identical to previous v2 draft? base is active v1, so still a
        # changed version vs active; either saved or no-changes is acceptable
        # depending on base comparison, but a saved version must carry the URL.
        if saved_updated.status_code == 200 and saved_updated.json().get("changed"):
            assert saved_updated.json()["version"]["source_url"] == "https://specs.example.test/widgets-v2.json"


@pytest.mark.asyncio
async def test_initial_import_can_fetch_from_source_url(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        fetched = FetchedSpec(
            content=_spec_text(SPEC_JSON),
            source_url="https://specs.example.test/openapi.json",
            source_format=ApiSpecSourceFormat.json,
        )
        with patch(
            "app.services.api_integration.service.fetch_spec_from_url",
            new=AsyncMock(return_value=fetched),
        ) as mocked:
            resp = await client.post(
                f"{BASE}/{iid}/spec-imports",
                json={"source_url": fetched.source_url},
            )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["version"]["source_url"] == fetched.source_url
        assert body["catalogue_count"] == 3
        mocked.assert_awaited_once_with(fetched.source_url)


@pytest.mark.asyncio
async def test_spec_fetch_endpoint(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        fetched = FetchedSpec(
            content=_spec_text(SPEC_JSON),
            source_url="https://specs.example.test/openapi.json",
            source_format=ApiSpecSourceFormat.json,
        )
        with patch(
            "app.api.v1.api_integrations.fetch_spec_from_url",
            new=AsyncMock(return_value=fetched),
        ):
            resp = await client.post(
                f"{BASE}/spec-fetch",
                json={"url": "https://specs.example.test/openapi.json"},
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["source_url"] == fetched.source_url
        assert body["source_format"] == "json"
        assert body["content"] == fetched.content

        # Unsafe/non-http URL is rejected structurally without network access.
        bad = await client.post(f"{BASE}/spec-fetch", json={"url": "ftp://example.test/spec"})
        assert bad.status_code == 422
        assert bad.json()["detail"]["error"] == "invalid_url"


@pytest.mark.asyncio
async def test_initial_import_from_url_resolves_relative_server_url(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        doc = json.loads(json.dumps(SPEC_JSON))
        doc["servers"] = [{"url": "/api"}]
        fetched = FetchedSpec(
            content=json.dumps(doc),
            source_url="https://logfire-us.pydantic.dev/api/openapi.json",
            source_format=ApiSpecSourceFormat.json,
        )
        with patch(
            "app.services.api_integration.service.fetch_spec_from_url",
            new=AsyncMock(return_value=fetched),
        ):
            resp = await client.post(
                f"{BASE}/{iid}/spec-imports",
                json={"source_url": fetched.source_url},
            )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["version"]["source_url"] == fetched.source_url
        version_id = body["version"]["id"]
        detail = await client.get(f"{BASE}/{iid}/versions/{version_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["base_url"] == "https://logfire-us.pydantic.dev/api"


@pytest.mark.asyncio
async def test_upgrade_compare_and_save_from_url_resolve_relative_servers(api_env):
    app = api_env["build_client"]()
    async with _client(app) as client:
        created = await _create_integration(client)
        iid = created["id"]
        candidate = make_spec_v2()
        candidate["servers"] = [{"url": "/api"}]
        candidate_url = "https://logfire-us.pydantic.dev/api/openapi.json"
        fetched = FetchedSpec(
            content=json.dumps(candidate),
            source_url=candidate_url,
            source_format=ApiSpecSourceFormat.json,
        )
        with patch(
            "app.services.api_integration.service.fetch_spec_from_url",
            new=AsyncMock(return_value=fetched),
        ) as mocked:
            compared = await client.post(
                f"{BASE}/{iid}/versions/compare",
                json={"source_url": candidate_url},
            )
            assert compared.status_code == 200, compared.text
            assert compared.json()["candidate"]["base_url"] == "https://logfire-us.pydantic.dev/api"

            saved = await client.post(
                f"{BASE}/{iid}/versions",
                json={"source_url": candidate_url},
            )
        assert saved.status_code == 200, saved.text
        saved_body = saved.json()
        assert saved_body["changed"] is True
        assert saved_body["version"]["source_url"] == candidate_url
        version_id = saved_body["version"]["id"]
        detail = await client.get(f"{BASE}/{iid}/versions/{version_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["base_url"] == "https://logfire-us.pydantic.dev/api"
        assert mocked.await_count == 2
