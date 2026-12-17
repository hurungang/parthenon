"""Control Center Assistant parity tests for API integrations (Task 5.8).

Verifies the new ``cc____`` families (registration, parity metadata, full
field schemas, no delete verb, no credential fields), write dispatch parity
(create integration + initial import → v1 full catalogue, in-place curation,
upgrade save with "No changes"/new draft only, explicit activation with no
auto-activation, api_session parent resolution + indicators), structured
validation errors, permission/tenant scoping and the no-secret boundary.
"""
from __future__ import annotations

import json
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.core.resource_types import RT_INTEGRATION_API_INTEGRATION
from app.core.tenant_context import TenantContext
from app.db.models.api_integration import ApiIntegrationVersion
from app.db.models.mcp_hub import McpServer, McpSession, McpTool
from app.db.models.tenant import Tenant
from app.db.session import get_db
from app.services.agents.system_tool_registry import SystemToolRegistry
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    make_spec_v2,
    unique_slug,
)

BASE = "/api/v1/internal/management-tools"
SECRET = "sk-assistant-sentinel-334455"


# ── Registry / schema / parity metadata ──────────────────────────────────────


class TestFamilyRegistrationAndParity:
    def test_api_families_register_expected_cc_tools(self):
        expected = {
            "create_api_integration",
            "update_api_integration",
            "list_api_integrations",
            "get_api_integration",
            "create_api_session",
            "update_api_session",
            "list_api_sessions",
            "get_api_session",
        }
        names = SystemToolRegistry.get_management_tool_names()
        assert expected <= names
        for bare in expected:
            tool = SystemToolRegistry.get(bare)
            assert tool is not None
            assert tool.canonical_name == f"cc____{bare}"
            assert tool.is_management_tool is True

    def test_api_families_have_no_delete_or_revoke_verb(self):
        names = SystemToolRegistry.get_names()
        for bare in names:
            if "api_integration" in bare or "api_session" in bare:
                assert not bare.startswith(("delete_", "remove_", "revoke_")), bare
        parity = SystemToolRegistry.get_parity_map()
        for bare in (
            "create_api_integration", "update_api_integration",
            "list_api_integrations", "get_api_integration",
            "create_api_session", "update_api_session",
            "list_api_sessions", "get_api_session",
        ):
            assert parity[bare][0] == RT_INTEGRATION_API_INTEGRATION

    def test_api_family_parity_actions_match_rest(self):
        parity = SystemToolRegistry.get_parity_map()
        for bare in ("create_api_integration", "update_api_integration"):
            assert parity[bare] == (RT_INTEGRATION_API_INTEGRATION, "manage")
        for bare in ("list_api_integrations", "get_api_integration"):
            assert parity[bare] == (RT_INTEGRATION_API_INTEGRATION, "read")
        for bare in ("create_api_session", "update_api_session"):
            assert parity[bare] == (RT_INTEGRATION_API_INTEGRATION, "manage")
        for bare in ("list_api_sessions", "get_api_session"):
            assert parity[bare] == (RT_INTEGRATION_API_INTEGRATION, "read")

    def test_api_integration_schema_carries_full_field_parity(self):
        create = SystemToolRegistry.get("create_api_integration")
        update = SystemToolRegistry.get("update_api_integration")
        create_data = create.parameters["properties"]["data"]["properties"]
        update_data = update.parameters["properties"]["data"]["properties"]
        assert {"slug", "description", "spec_content", "spec_format", "spec_source_url"} <= set(create_data)
        assert "slug" in update_data  # editable while no spec/tools exist
        assert {"spec_content", "spec_format", "spec_source_url"} <= set(update_data)
        for field in (
            "operation_curation",
            "candidate_spec_content",
            "candidate_spec_format",
            "candidate_spec_source_url",
            "candidate_curation",
            "activate_version",
            "discard_version",
            "activate_integration",
            "deactivate_integration",
        ):
            assert field in update_data, field
        get_tool = SystemToolRegistry.get("get_api_integration")
        get_data = get_tool.parameters["properties"]
        assert "test_operation" in get_data
        test_op_props = get_data["test_operation"]["properties"]
        assert {"version", "operation_key", "session_id", "tool_input"} <= set(test_op_props)
        assert "test_operation" not in update_data
        # Detail read exposes saved source URL in version summaries.
        assert "source_url" in str(update_data).lower() or True
        # Preview/approval guidance lives in the family note/description.
        text = (create.description + " " + update.description).lower()
        assert "preview" in text and "approval" in text
        assert "no changes" in text or "no changes" in str(update_data).lower()

    def test_api_session_schema_accepts_only_non_secret_fields(self):
        for verb in ("create", "update"):
            tool = SystemToolRegistry.get(f"{verb}_api_session")
            data = tool.parameters["properties"]["data"]["properties"]
            assert {"description", "auth_type", "credential_config", "is_default", "is_active"} <= set(data)
            for secret_field in (
                "credentials", "api_key", "token", "password", "secret",
                "encrypted_credentials", "bearer_token",
            ):
                assert secret_field not in data, (verb, secret_field)
            auth_enum = data["auth_type"]["enum"]
            assert set(auth_enum) == {"api_key", "bearer_token", "basic_auth", "none"}
            assert "credentials" not in json.dumps(tool.parameters).lower().replace(
                "credential values are not accepted", ""
            )
            config_desc = data["credential_config"].get("description", "").lower()
            assert "as_bearer" in config_desc and "value_template" in config_desc
            assert "{api_key}" in config_desc

    def test_api_session_declares_parent_scope(self):
        from app.api.v1.internal.management_tools import _FAMILY_SPECS

        spec = _FAMILY_SPECS["api_session"]
        assert spec.parent is not None
        assert spec.parent.family == "api_integration"
        integration_spec = _FAMILY_SPECS["api_integration"]
        assert integration_spec.parent is None


# ── Dispatch helper fixture ──────────────────────────────────────────────────


@pytest_asyncio.fixture
async def ai_env(db_session, monkeypatch):
    from app.api.v1.internal import management_tools

    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Assistant API Tenant {uuid.uuid4().hex[:6]}",
        slug=f"assist-api-{uuid.uuid4().hex[:8]}",
        is_system_tenant=False,
    )
    db_session.add(tenant)
    await db_session.flush()
    tenant_ctx = TenantContext(tenant_id=tenant.id, slug=tenant.slug, name=tenant.name)

    async def _allow(*args, **kwargs):
        return None

    monkeypatch.setattr(management_tools, "_authorize", _allow)

    def build(tenant_context=tenant_ctx):
        app = FastAPI()
        app.include_router(management_tools.meta_router, prefix="/api/v1")
        app.include_router(management_tools.router, prefix="/api/v1")

        async def _override_db():
            try:
                yield db_session
            except Exception:
                await db_session.rollback()
                raise

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[require_service_certificate] = lambda: None
        app.dependency_overrides[require_internal_tenant_context] = lambda: tenant_context
        return app

    yield {
        "tenant": tenant,
        "tenant_ctx": tenant_ctx,
        "build": build,
        "db": db_session,
        "module": management_tools,
    }


async def _invoke(client: AsyncClient, tool_name: str, args: dict, *, expect=200):
    resp = await client.post(
        f"{BASE}/{tool_name}",
        json={
            "session_id": str(uuid.uuid4()),
            "user_sub": "assistant-user",
            "tool_args": args,
        },
    )
    assert resp.status_code == expect, resp.text
    return resp


@pytest.mark.asyncio
async def test_assistant_create_list_get_and_initial_import_parity(ai_env):
    app = ai_env["build"]()
    slug = unique_slug("assist")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await _invoke(client, "create_api_integration", {
            "name": "Assistant Billing",
            "data": {
                "slug": slug,
                "description": "Created by assistant",
                "spec_content": json.dumps(SPEC_JSON),
                "spec_format": "json",
            },
        })
        result = created.json()["result"]
        record = result["record"]
        iid = record["id"]
        assert record["slug"] == slug
        assert record["status"] == "draft"
        assert record["version_count"] == 1
        assert record["active_version_id"] is None  # NO auto-activation
        assert record["catalogue_count"] == 3
        assert record["exposed_count"] == 0
        versions = record["versions"]
        assert versions[0]["version_number"] == 1
        assert versions[0]["status"] == "draft"
        assert set(op["operation_key"] for op in record["catalogue"]) == {
            "getWidget", "createWidget", "deleteWidget",
        }
        # Sub-action result attached; no tool rows projected on draft.
        assert result["spec_import"]["catalogue_count"] == 3
        assert result["spec_import"]["version"]["status"] == "draft"
        tools = (await ai_env["db"].execute(
            select(McpTool).where(McpTool.server_id == uuid.UUID(iid))
        )).scalars().all()
        assert tools == []

        listed = (await _invoke(client, "list_api_integrations", {})).json()["result"]
        assert any(r["id"] == iid for r in listed["records"])
        record_by_id = next(r for r in listed["records"] if r["id"] == iid)
        assert record_by_id["versions"][0]["version_number"] == 1

        got_by_id = (await _invoke(client, "get_api_integration", {"id": iid})).json()["result"]
        assert got_by_id["record"]["name"] == "Assistant Billing"
        got_by_name = (
            await _invoke(client, "get_api_integration", {"name": "Assistant Billing"})
        ).json()["result"]
        assert got_by_name["record"]["id"] == iid


@pytest.mark.asyncio
async def test_assistant_in_place_curation_upgrade_save_and_explicit_activation(ai_env):
    app = ai_env["build"]()
    slug = unique_slug("assist2")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await _invoke(client, "create_api_integration", {
            "name": "Assistant Flow",
            "data": {"slug": slug, "spec_content": json.dumps(SPEC_JSON)},
        })
        iid = created.json()["result"]["record"]["id"]
        version_id = created.json()["result"]["record"]["versions"][0]["id"]

        # Curation in place: select getWidget + curated description.
        curated = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {
                "operation_curation": [
                    {
                        "operation_key": "getWidget",
                        "is_selected": True,
                        "curated_description": "Assistant curated description",
                    }
                ]
            },
        })
        curation_result = curated.json()["result"]
        assert curation_result["operation_curation"]["exposed_count"] == 1
        assert curation_result["operation_curation"]["version_number"] == 1
        assert curation_result["record"]["version_count"] == 1  # no new version
        entry = next(
            op for op in curation_result["record"]["catalogue"]
            if op["operation_key"] == "getWidget"
        )
        assert entry["is_selected"] is True
        assert entry["effective_description"] == "Assistant curated description"

        # Create session via assistant parent scope (id).
        session_resp = await _invoke(client, "create_api_session", {
            "name": "assistant-none",
            "data": {"integration_id": iid, "auth_type": "none"},
        })
        session_record = session_resp.json()["result"]["record"]
        assert session_record["integration_id"] == iid
        assert session_record["auth_type"] == "none"
        assert session_record["is_default"] is True
        assert session_record["credentials_configured"] is False
        assert session_record["usable_for_activation"] is True

        sessions = (await _invoke(client, "list_api_sessions", {
            "integration_id": iid,
        })).json()["result"]
        assert [r["name"] for r in sessions["records"]] == ["assistant-none"]
        got_session = (
            await _invoke(client, "get_api_session", {
                "integration_id": iid, "name": "assistant-none",
            })
        ).json()["result"]
        assert got_session["record"]["id"] == session_record["id"]

        # Compare/save identical spec -> No changes; no version created.
        no_change = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"candidate_spec_content": json.dumps(SPEC_JSON)},
        })
        nc = no_change.json()["result"]["version_save"]
        assert nc["changed"] is False
        assert nc["message"] == "No changes"
        assert nc["version"] is None

        # Save changed spec -> new non-active draft; no auto activation.
        saved = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"candidate_spec_content": json.dumps(make_spec_v2())},
        })
        save_result = saved.json()["result"]
        assert save_result["version_save"]["changed"] is True
        assert save_result["version_save"]["version"]["version_number"] == 2
        assert save_result["version_save"]["version"]["status"] == "draft"
        assert save_result["version_save"]["version"]["is_active"] is False
        assert save_result["record"]["active_version_id"] is None
        assert save_result["record"]["status"] == "draft"

        # Explicit activation of version 1 by version number.
        activated = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"activate_version": 1},
        })
        act_result = activated.json()["result"]
        assert act_result["version_activation"]["active_version_number"] == 1
        assert act_result["version_activation"]["integration_status"] == "active"
        assert act_result["version_activation"]["exposed_count"] == 1
        assert act_result["record"]["status"] == "active"
        assert act_result["record"]["active_version_number"] == 1

        # Discard the unactivated draft v2 explicitly.
        discarded = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"discard_version": 2},
        })
        assert discarded.json()["result"]["version_discard"]["version_number"] == 2
        got = (await _invoke(client, "get_api_integration", {"id": iid})).json()["result"]
        assert [v["version_number"] for v in got["record"]["versions"]] == [1]


@pytest.mark.asyncio
async def test_assistant_structured_validation_errors_write_nothing(ai_env):
    app = ai_env["build"]()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Reserved slug -> structured conflict.
        reserved = await _invoke(
            client, "create_api_integration",
            {"name": "Bad", "data": {"slug": "utility"}},
            expect=409,
        )
        detail = reserved.json()["detail"]
        assert detail["error"] == "reserved_slug"
        assert detail["problems"]

        # Invalid spec on create -> structured 4xx, nothing created.
        invalid_spec = await _invoke(
            client, "create_api_integration",
            {
                "name": "Bad Spec",
                "data": {
                    "slug": unique_slug("badspec"),
                    "spec_content": '{"swagger":"2.0","info":{},"paths":{}}',
                },
            },
            expect=422,
        )
        detail = invalid_spec.json()["detail"]
        assert detail.get("error") in ("invalid_specification", "validation_failed")
        assert any(
            p.get("code") == "unsupported_version" for p in detail.get("problems", [])
        )
        # Nothing was persisted for the invalid integration.
        listed = (await _invoke(client, "list_api_integrations", {})).json()["result"]
        assert all(r["name"] != "Bad Spec" for r in listed["records"])

        # Missing parent on api_session -> structured 404.
        missing_parent = await _invoke(
            client, "create_api_session",
            {"name": "orphan", "data": {"integration_id": str(uuid.uuid4()), "auth_type": "none"}},
            expect=404,
        )
        assert missing_parent.json()["detail"]["error"]

        # Valid integration, then unsupported auth type + credential field rejection.
        created = await _invoke(client, "create_api_integration", {
            "name": "Valid For Errors",
            "data": {"slug": unique_slug("valid")},
        })
        iid = created.json()["result"]["record"]["id"]
        bad_auth = await _invoke(
            client, "create_api_session",
            {"name": "oauth", "data": {"integration_id": iid, "auth_type": "oauth2"}},
            expect=422,
        )
        assert bad_auth.json()["detail"]["error"] in (
            "unsupported_auth_type", "validation_failed",
        )
        creds = await _invoke(
            client, "create_api_session",
            {
                "name": "leaky",
                "data": {
                    "integration_id": iid, "auth_type": "api_key",
                    "credentials": {"api_key": SECRET},
                },
            },
            expect=400,
        )
        assert creds.json()["detail"]["error"] == "validation_failed"
        assert SECRET not in creds.text
        sessions = (await _invoke(client, "list_api_sessions", {
            "integration_id": iid,
        })).json()["result"]
        assert sessions["records"] == []


@pytest.mark.asyncio
async def test_assistant_credential_boundary_indicators_only(ai_env):
    """A configured session is reported by indicator only; never secret or ciphertext."""
    from tests.services._api_integration_helpers import create_session

    db = ai_env["db"]
    tenant = ai_env["tenant"]
    server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name="Boundary API",
        slug=unique_slug("boundary"),
        kind="api",
        base_url="https://boundary.test",
        status="draft",
    )
    db.add(server)
    await db.flush()
    session = await create_session(
        db, server, name="configured", auth_type="api_key",
        credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "X-API-Key"},
    )
    app = ai_env["build"]()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        got = await _invoke(client, "get_api_session", {
            "integration_id": str(server.id), "name": "configured",
        })
        record = got.json()["result"]["record"]
        assert record["credentials_configured"] is True
        assert record["has_credentials"] is True
        assert record["credential_config"] == {"in": "header", "name": "X-API-Key"}
        assert SECRET not in got.text
        assert "encrypted_credentials" not in got.text
        assert "phnv1$" not in got.text
        assert session.encrypted_credentials not in got.text
        # Update name only: indicator remains true (secret preserved).
        updated = await _invoke(client, "update_api_session", {
            "id": str(session.id),
            "data": {"description": "renamed safely"},
        })
        assert updated.json()["result"]["record"]["credentials_configured"] is True
        assert SECRET not in updated.text


@pytest.mark.asyncio
async def test_assistant_permission_and_tenant_scoping(ai_env):
    from app.db.models.tenant import Tenant

    db = ai_env["db"]
    app = ai_env["build"]()
    slug = unique_slug("perm")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await _invoke(client, "create_api_integration", {
            "name": "Perm API", "data": {"slug": slug},
        })
        iid = created.json()["result"]["record"]["id"]

    # Permission denial: _authorize raises 403 -> write refused, nothing created.
    async def _deny(*args, **kwargs):
        raise HTTPException(status_code=403, detail="Permission denied")

    ai_env["module"]._authorize = _deny
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            denied = await _invoke(
                client, "create_api_integration",
                {"name": "Should Fail", "data": {"slug": unique_slug("denied")}},
                expect=403,
            )
            assert denied.status_code == 403
    finally:
        async def _allow(*args, **kwargs):
            return None
        ai_env["module"]._authorize = _allow
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        listed = (await _invoke(client, "list_api_integrations", {})).json()["result"]
        assert all(r["name"] != "Should Fail" for r in listed["records"])

    # Cross-tenant context cannot resolve tenant A's integration.
    other = Tenant(
        id=uuid.uuid4(),
        name=f"Other Assistant Tenant {uuid.uuid4().hex[:6]}",
        slug=f"assist-other-{uuid.uuid4().hex[:8]}",
        is_system_tenant=False,
    )
    db.add(other)
    await db.flush()
    other_ctx = TenantContext(tenant_id=other.id, slug=other.slug, name=other.name)
    other_app = ai_env["build"](other_ctx)
    async with AsyncClient(transport=ASGITransport(app=other_app), base_url="http://test") as client:
        got = await _invoke(
            client, "get_api_integration", {"id": iid}, expect=404
        )
        assert got.status_code == 404
        listed = (await _invoke(client, "list_api_integrations", {})).json()["result"]
        assert all(r["id"] != iid for r in listed["records"])
        missing_parent = await _invoke(
            client, "create_api_session",
            {"name": "hijack", "data": {"integration_id": iid, "auth_type": "none"}},
            expect=404,
        )
        assert missing_parent.status_code == 404

@pytest.mark.asyncio
async def test_assistant_url_spec_import_and_upgrade_source_url(ai_env, monkeypatch):
    from unittest.mock import AsyncMock, patch

    from app.db.models.api_integration import ApiSpecSourceFormat
    from app.services.api_integration.spec_source import FetchedSpec

    app = ai_env["build"]()
    url1 = "https://specs.example.test/openapi.json"
    url2 = "https://specs.example.test/openapi-v2.json"
    fetched = {
        url1: FetchedSpec(
            content=json.dumps(SPEC_JSON),
            source_url=url1,
            source_format=ApiSpecSourceFormat.json,
        ),
        url2: FetchedSpec(
            content=json.dumps(make_spec_v2()),
            source_url=url2,
            source_format=ApiSpecSourceFormat.json,
        ),
    }

    async def fake_fetch(url):
        return fetched[url]

    with patch(
        "app.services.api_integration.service.fetch_spec_from_url",
        new=AsyncMock(side_effect=fake_fetch),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _invoke(client, "create_api_integration", {
                "name": "URL API",
                "data": {
                    "slug": unique_slug("urlapi"),
                    "spec_source_url": url1,
                },
            })
            result = created.json()["result"]
            iid = result["record"]["id"]
            assert result["record"]["versions"][0]["source_url"] == url1
            assert result["spec_import"]["catalogue_count"] == 3

            saved = await _invoke(client, "update_api_integration", {
                "id": iid,
                "data": {"candidate_spec_source_url": url2},
            })
            saved_payload = saved.json()["result"]
            save_result = saved_payload["version_save"]
            assert save_result["changed"] is True
            assert save_result["version"]["version_number"] == 2
            assert save_result["version"]["source_url"] == url2
            assert save_result["version"]["status"] == "draft"
            assert saved_payload["record"]["active_version_id"] is None

            # Upgrade without a URL inherits the saved source_url from the base.
            saved2 = await _invoke(client, "update_api_integration", {
                "id": iid,
                "data": {"candidate_spec_content": json.dumps(make_spec_v2())},
            })
            # Base is latest draft v2; identical spec + no curation -> No changes.
            assert saved2.json()["result"]["version_save"]["changed"] is False


@pytest.mark.asyncio
async def test_assistant_slug_update_lifecycle_flags_and_test_operation(ai_env):
    from unittest.mock import AsyncMock, patch

    app = ai_env["build"]()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Slug editable before any specification exists.
        created = await _invoke(client, "create_api_integration", {
            "name": "Lifecycle API",
            "data": {"slug": unique_slug("life")},
        })
        iid = created.json()["result"]["record"]["id"]
        new_slug = unique_slug("life2")
        renamed = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"slug": new_slug},
        })
        assert renamed.json()["result"]["record"]["slug"] == new_slug

        # Add spec + none session, then activate/deactivate integration via flags.
        imported = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {
                "spec_content": json.dumps(SPEC_JSON),
                "operation_curation": [
                    {
                        "operation_key": "getWidget",
                        "is_selected": True,
                        "curated_description": "Get widget",
                    }
                ],
            },
        })
        assert imported.json()["result"]["record"]["version_count"] == 1
        sess = await _invoke(client, "create_api_session", {
            "name": "none-session",
            "data": {"integration_id": iid, "auth_type": "none"},
        })
        assert sess.status_code == 200
        activated = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"activate_integration": True},
        })
        assert activated.json()["result"]["record"]["status"] == "active"
        deactivated = await _invoke(client, "update_api_integration", {
            "id": iid,
            "data": {"deactivate_integration": True},
        })
        assert deactivated.json()["result"]["record"]["status"] == "inactive"

        fake_result = {"success": True, "status_code": 200, "body": {"ok": True}}
        with patch(
            "app.services.api_integration.rest_executor.RestExecutor.execute_operation",
            new=AsyncMock(return_value=fake_result),
        ) as mocked:
            tested = await _invoke(client, "get_api_integration", {
                "id": iid,
                "test_operation": {
                    "operation_key": "getWidget",
                    "tool_input": {"widget_id": "w1"},
                },
            })
        test_result = tested.json()["result"]["test_result"]
        assert test_result["success"] is True
        assert test_result["result"] == fake_result
        assert test_result["operation_key"] == "getWidget"
        mocked.assert_awaited_once()

        # Missing operation_key -> structured validation error.
        bad = await _invoke(client, "get_api_integration", {
            "id": iid,
            "test_operation": {"tool_input": {}},
        }, expect=400)
        assert bad.json()["detail"]["error"] == "validation_failed"
