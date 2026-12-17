"""Service/DB tests for the Control Center REST executor (Task 5.6).

Covers request construction from the active version's operation mapping,
active-version ``base_url`` authority (the tool-server mirror is ignored),
the four API auth modes, integration-level session resolution order (role-
bound / identity-bound / default / sole active), call-time decryption, response
and error mapping, bounded timeout and the no-secret-leak boundary.
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.db.models.agents import AgentRole, AgentRoleMcpSession
from app.db.models.api_integration import HttpMethod
from app.db.models.mcp_hub import (
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.services.api_integration import rest_executor as rest_executor_module
from app.services.api_integration.openapi_importer import OpenApiImporter
from app.services.api_integration.rest_executor import (
    RestExecutor,
    RestExecutorError,
    resolve_integration_session,
)
from app.services.api_integration.service import ApiIntegrationService
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    create_session,
    get_operation,
    get_tools,
    get_versions,
    make_spec_v2,
    make_tenant,
    prepare_activatable,
    setup_integration,
)

SECRET = "sk-executor-sentinel-556677"


class _FakeAsyncClient:
    def __init__(self, captured, *, response=None, exc=None):
        self.captured = captured
        self.response = response
        self.exc = exc
        self.init_kwargs = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def request(self, method, url, *, headers=None, params=None, cookies=None, **kwargs):
        self.captured.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "params": list(params or []),
                "cookies": dict(cookies or {}),
                "kwargs": kwargs,
            }
        )
        if self.exc is not None:
            raise self.exc
        return self.response


def _patch_http(monkeypatch, *, response=None, exc=None):
    captured: list[dict] = []
    init_kwargs: list[dict] = []

    def factory(*args, **kwargs):
        init_kwargs.append(kwargs)
        return _FakeAsyncClient(captured, response=response, exc=exc)

    monkeypatch.setattr(rest_executor_module.httpx, "AsyncClient", factory)
    return captured, init_kwargs


def _json_response(payload, status_code=200):
    return httpx.Response(
        status_code,
        json=payload,
        headers={"content-type": "application/json"},
    )


async def _active_integration(
    db,
    *,
    auth_type="api_key",
    credentials=None,
    credential_config=None,
    selected=("getWidget", "createWidget"),
):
    tenant = await make_tenant(db)
    server = await setup_integration(db, tenant.id)
    version, session = await prepare_activatable(
        db, tenant.id, server, auth_type="none",
        select_operations=selected,
    )
    if auth_type == "none":
        target_session = session
    else:
        await db.delete(session)
        await db.flush()
        creds = credentials
        if creds is None:
            creds = (
                {"api_key": SECRET}
                if auth_type == "api_key"
                else {"token": SECRET}
                if auth_type == "bearer_token"
                else {"username": "user", "password": SECRET}
            )
        target_session = await create_session(
            db, server, name="auth", auth_type=auth_type,
            credentials=creds, credential_config=credential_config,
        )
    await ApiIntegrationService().activate_integration(db, tenant.id, server.id)
    tools = await get_tools(db, server.id)
    tool = next(t for t in tools if t.original_name == "getWidget")
    return tenant, server, version, target_session, tool


# ── Request building (pure) ──────────────────────────────────────────────────


class TestRequestBuilding:
    @pytest.fixture(scope="class")
    def parsed(self):
        return OpenApiImporter().parse(SPEC_JSON, slug="widgets")

    def _operation(self, parsed, key):
        op = next(o for o in parsed.operations if o.operation_key == key)
        return SimpleNamespace(
            method=op.method, path=op.path, input_schema=op.input_schema
        )

    def test_builds_method_path_query_header_cookie(self, parsed):
        executor = RestExecutor()
        op = self._operation(parsed, "getWidget")
        method, url, headers, query, cookies, kwargs = executor._build_request(
            operation=op,
            base_url="https://api.widgets.test/v1",
            tool_input={
                "widget_id": "wid/1",
                "verbose": True,
                "X-Trace-Id": "trace-1",
                "session_cookie": "cookie-1",
            },
            auth_headers={},
            auth_query=[],
            auth_cookies={},
        )
        assert method == "GET"
        assert url == "https://api.widgets.test/v1/widgets/wid%2F1"
        assert ("verbose", "true") in query
        assert headers["X-Trace-Id"] == "trace-1"
        assert headers["Accept"] == "application/json"
        assert cookies == {"session_cookie": "cookie-1"}
        assert kwargs == {}

    def test_builds_flattened_json_body(self, parsed):
        executor = RestExecutor()
        op = self._operation(parsed, "createWidget")
        method, url, headers, query, cookies, kwargs = executor._build_request(
            operation=op,
            base_url="https://api.widgets.test/v1",
            tool_input={"name": "Widget", "size": 2, "tags": ["a", "b"]},
            auth_headers={},
            auth_query=[],
            auth_cookies={},
        )
        assert method == "POST"
        assert url == "https://api.widgets.test/v1/widgets"
        assert headers["Content-Type"] == "application/json"
        assert kwargs["json"] == {"name": "Widget", "size": 2, "tags": ["a", "b"]}
        assert query == []

    def test_missing_required_path_and_body_parameters_raise_structured_error(self, parsed):
        executor = RestExecutor()
        get_op = self._operation(parsed, "getWidget")
        with pytest.raises(RestExecutorError) as info:
            executor._build_request(
                operation=get_op, base_url="https://api.test", tool_input={},
                auth_headers={}, auth_query=[], auth_cookies={},
            )
        assert info.value.code == "missing_parameter"
        assert info.value.http_status == 422

        create_op = self._operation(parsed, "createWidget")
        with pytest.raises(RestExecutorError) as info2:
            executor._build_request(
                operation=create_op, base_url="https://api.test",
                tool_input={"size": 2},
                auth_headers={}, auth_query=[], auth_cookies={},
            )
        assert info2.value.code == "missing_parameter"
        assert "name" in info2.value.message

    def test_auth_headers_win_over_parameter_headers_and_append_query_cookies(self, parsed):
        executor = RestExecutor()
        op = self._operation(parsed, "getWidget")
        _, _, headers, query, cookies, _ = executor._build_request(
            operation=op,
            base_url="https://api.test",
            tool_input={"widget_id": "1", "X-Trace-Id": "user-supplied"},
            auth_headers={"X-Trace-Id": "auth-value"},
            auth_query=[("api_key", SECRET)],
            auth_cookies={"auth": "cookie"},
        )
        assert headers["X-Trace-Id"] == "auth-value"
        assert ("api_key", SECRET) in query
        assert cookies["auth"] == "cookie"


# ── Active-version base_url authority & auth modes ───────────────────────────


@pytest.mark.asyncio
async def test_executor_uses_active_version_base_url_not_tool_server_mirror(
    db_session, monkeypatch
):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    # Deliberately mismatch the display mirror.
    server.base_url = "https://mirror.invalid/do-not-use"
    await db_session.flush()
    captured, _ = _patch_http(
        monkeypatch, response=_json_response({"id": "w1", "name": "Widget"})
    )

    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)

    assert captured[0]["url"] == "https://api.widgets.test/v1/widgets/w1"
    assert "mirror.invalid" not in captured[0]["url"]
    assert result["success"] is True
    assert result["status_code"] == 200
    assert result["body"] == {"id": "w1", "name": "Widget"}
    assert result["data"] == {"id": "w1", "name": "Widget"}
    assert json.loads(result["content"][0]["text"]) == {"id": "w1", "name": "Widget"}


@pytest.mark.asyncio
async def test_active_version_switch_switches_call_target(db_session, monkeypatch):
    tenant, server, v1, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    # Save + activate v2 with a different server URL.
    v2_spec = make_spec_v2()
    v2_spec["servers"] = [{"url": "https://v2.widgets.test/api"}]
    service = ApiIntegrationService()
    saved = await service.save_version(
        db_session, tenant.id, server.id, content=v2_spec
    )
    v2_id = saved["version"]["id"]
    await service.update_version_operations(
        db_session, tenant.id, server.id, v2_id,
        [{"operation_key": "getWidget", "is_selected": True}],
    )
    await service.activate_version(db_session, tenant.id, server.id, v2_id)
    tool = next(
        t for t in await get_tools(db_session, server.id)
        if t.original_name == "getWidget"
    )
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    await RestExecutor().execute(tool, {"widget_id": "w2"}, db_session)
    assert captured[0]["url"].startswith("https://v2.widgets.test/api/widgets/w2")


@pytest.mark.asyncio
async def test_api_key_header_auth_applied(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="api_key", credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "X-API-Key"},
    )
    from unittest.mock import AsyncMock

    mock_decrypt = AsyncMock(return_value=json.dumps({"api_key": SECRET}))
    monkeypatch.setattr(rest_executor_module, "decrypt_session_credentials", mock_decrypt)
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))

    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    headers = captured[0]["headers"]
    assert headers["X-API-Key"] == SECRET
    mock_decrypt.assert_awaited_once()
    assert mock_decrypt.await_args.args[0] == session.id
    assert mock_decrypt.await_args.args[1] == session.encrypted_credentials
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_api_key_as_bearer_sets_authorization_header(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="api_key", credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "Authorization", "as_bearer": True},
    )
    from unittest.mock import AsyncMock

    mock_decrypt = AsyncMock(return_value=json.dumps({"api_key": SECRET}))
    monkeypatch.setattr(rest_executor_module, "decrypt_session_credentials", mock_decrypt)
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))

    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    headers = captured[0]["headers"]
    assert headers["Authorization"] == f"Bearer {SECRET}"
    assert "bearer" not in {k.lower() for k in headers if k != "Authorization"}
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_api_key_value_template_renders_custom_header_key_and_value(
    db_session, monkeypatch
):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="api_key", credentials={"api_key": SECRET},
        credential_config={
            "in": "header",
            "name": "X-Custom-Auth",
            "value_template": "Token {api_key}",
        },
    )
    from unittest.mock import AsyncMock

    mock_decrypt = AsyncMock(return_value=json.dumps({"api_key": SECRET}))
    monkeypatch.setattr(rest_executor_module, "decrypt_session_credentials", mock_decrypt)
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))

    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    headers = captured[0]["headers"]
    assert headers["X-Custom-Auth"] == f"Token {SECRET}"
    assert "Authorization" not in headers
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_api_key_query_auth_applied(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="api_key", credentials={"api_key": SECRET},
        credential_config={"in": "query", "name": "api_key"},
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(return_value=json.dumps({"api_key": SECRET})),
    )
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert ("api_key", SECRET) in captured[0]["params"]
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_bearer_auth_applied(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="bearer_token", credentials={"token": SECRET}
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(return_value=json.dumps({"token": SECRET})),
    )
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert captured[0]["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_basic_auth_applied(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="basic_auth",
        credentials={"username": "alice", "password": SECRET},
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(return_value=json.dumps({"username": "alice", "password": SECRET})),
    )
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    expected = "Basic " + base64.b64encode(f"alice:{SECRET}".encode()).decode()
    assert captured[0]["headers"]["Authorization"] == expected
    assert SECRET not in json.dumps(result, default=str)


@pytest.mark.asyncio
async def test_none_auth_sends_no_auth_material(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    from unittest.mock import AsyncMock

    mock_decrypt = AsyncMock()
    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials", mock_decrypt
    )
    captured, _ = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert "Authorization" not in captured[0]["headers"]
    assert captured[0]["params"] == []
    assert captured[0]["cookies"] == {}
    mock_decrypt.assert_not_awaited()


# ── Response / error mapping & secret boundary ───────────────────────────────


@pytest.mark.asyncio
async def test_http_error_maps_to_structured_non_secret_error(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="bearer_token", credentials={"token": SECRET}
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(return_value=json.dumps({"token": SECRET})),
    )
    _patch_http(monkeypatch, response=httpx.Response(401, text="denied"))
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    exc = info.value
    assert exc.code == "http_error"
    assert exc.remote_status == 401
    assert "401" in exc.message
    assert SECRET not in json.dumps(exc.to_detail())


@pytest.mark.asyncio
async def test_timeout_and_network_errors_are_distinguishable(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    _patch_http(monkeypatch, exc=httpx.ReadTimeout("timed out"))
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info.value.code == "timeout"
    assert "timed out" in info.value.message.lower()

    _patch_http(monkeypatch, exc=httpx.ConnectError("refused"))
    with pytest.raises(RestExecutorError) as info2:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info2.value.code == "network_error"
    assert "ConnectError" in info2.value.message


@pytest.mark.asyncio
async def test_bounded_timeout_is_passed_to_http_client(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    monkeypatch.setenv("API_INTEGRATION_TIMEOUT_SECONDS", "9999")
    _, init_kwargs = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert init_kwargs[0]["timeout"] <= 120.0

    monkeypatch.setenv("API_INTEGRATION_TIMEOUT_SECONDS", "0.1")
    _, init_kwargs2 = _patch_http(monkeypatch, response=_json_response({"ok": True}))
    await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert init_kwargs2[0]["timeout"] >= 1.0


@pytest.mark.asyncio
async def test_no_secret_in_result_error_or_captured_logs(db_session, monkeypatch, caplog):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="api_key", credentials={"api_key": SECRET},
        credential_config={"in": "header", "name": "X-API-Key"},
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(return_value=json.dumps({"api_key": SECRET})),
    )
    caplog.set_level(logging.DEBUG, logger="app.services.api_integration.rest_executor")
    _patch_http(monkeypatch, response=_json_response({"echo": "ok"}))
    result = await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert SECRET not in json.dumps(result, default=str)

    _patch_http(monkeypatch, response=httpx.Response(500, text="boom"))
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert SECRET not in json.dumps(info.value.to_detail())
    assert SECRET not in caplog.text
    assert "encrypted_credentials" not in caplog.text


@pytest.mark.asyncio
async def test_decryption_failure_is_structured_and_secret_free(db_session, monkeypatch):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="bearer_token", credentials={"token": SECRET}
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        rest_executor_module, "decrypt_session_credentials",
        AsyncMock(side_effect=RuntimeError(f"bad envelope {SECRET}")),
    )
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info.value.code == "credential_decryption_failed"
    assert SECRET not in json.dumps(info.value.to_detail())


# ── Fail-closed visibility gating ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_executor_rejects_draft_disabled_and_unexposed_tools(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    tools_before = await get_tools(db_session, server.id)
    assert tools_before == []

    # Activate, then disable the operation and re-fetch the tool row.
    version, session = await prepare_activatable(db_session, tenant.id, server)
    await ApiIntegrationService().activate_integration(db_session, tenant.id, server.id)
    tool = next(t for t in await get_tools(db_session, server.id) if t.original_name == "getWidget")
    tool_id = tool.id
    # Integration deactivated -> fail closed.
    service = ApiIntegrationService()
    await service.deactivate_integration(db_session, tenant.id, server.id)
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info.value.code == "integration_inactive"

    # Re-activate then disable the operation.
    await service.activate_integration(db_session, tenant.id, server.id)
    await service.update_version_operations(
        db_session, tenant.id, server.id, version.id,
        [{"operation_key": "getWidget", "is_selected": False}],
    )
    db_session.expire_all()
    tool_disabled = await db_session.get(McpTool, tool_id)
    assert tool_disabled.is_active is False
    with pytest.raises(RestExecutorError) as info2:
        await RestExecutor().execute(tool_disabled, {"widget_id": "w1"}, db_session)
    assert info2.value.code == "operation_unavailable"


@pytest.mark.asyncio
async def test_executor_missing_session_or_unusable_session_errors(db_session):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    # Inactive session -> no active session found.
    session.is_active = False
    await db_session.flush()
    with pytest.raises(RestExecutorError) as info:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info.value.code == "session_not_found"

    # Active but unconfigured API-key session -> session_not_usable.
    session.is_active = True
    session.auth_type = McpSessionAuthType.api_key
    session.encrypted_credentials = None
    await db_session.flush()
    with pytest.raises(RestExecutorError) as info2:
        await RestExecutor().execute(tool, {"widget_id": "w1"}, db_session)
    assert info2.value.code == "session_not_usable"


# ── Session resolution order ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_session_resolution_role_bound_preferred_over_default(db_session):
    tenant, server, version, default_session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    default_session.is_default = True
    await db_session.flush()
    role_session = await create_session(
        db_session, server, name="role-bound", auth_type="none", is_default=False
    )
    role = AgentRole(id=uuid.uuid4(), tenant_id=tenant.id, name=f"role-{uuid.uuid4().hex[:8]}")
    db_session.add(role)
    await db_session.flush()
    db_session.add(
        AgentRoleMcpSession(
            role_id=role.id, mcp_session_id=role_session.id, server_id=server.id
        )
    )
    await db_session.flush()

    resolved = await resolve_integration_session(
        db_session, server.id, role_id=role.id
    )
    assert resolved.id == role_session.id

    resolved_default = await resolve_integration_session(db_session, server.id)
    assert resolved_default.id == default_session.id


@pytest.mark.asyncio
async def test_session_resolution_sole_active_fallback_and_ambiguity(db_session):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    # Sole active session is returned even without a default flag.
    session.is_default = False
    await db_session.flush()
    resolved = await resolve_integration_session(db_session, server.id)
    assert resolved.id == session.id

    # Two active sessions with no default -> structured ambiguity error.
    other = await create_session(
        db_session, server, name="other", auth_type="none", is_default=False
    )
    with pytest.raises(RestExecutorError) as info:
        await resolve_integration_session(db_session, server.id)
    assert info.value.code == "session_not_found"
    # Designating one default resolves the ambiguity.
    other.is_default = True
    await db_session.flush()
    resolved = await resolve_integration_session(db_session, server.id)
    assert resolved.id == other.id


@pytest.mark.asyncio
async def test_session_resolution_skips_inactive_and_supports_identity_binding(
    db_session,
):
    tenant, server, version, session, tool = await _active_integration(
        db_session, auth_type="none"
    )
    session.is_default = False
    session.is_active = False
    await db_session.flush()
    active = await create_session(
        db_session, server, name="identity-bound", auth_type="none", is_default=False
    )
    identity_id = uuid.uuid4()
    active.identity_binding = {"agent_identity_id": str(identity_id)}
    await db_session.flush()

    resolved = await resolve_integration_session(
        db_session, server.id, identity_id=identity_id
    )
    assert resolved.id == active.id
    # Inactive default is skipped; the sole active session is selected.
    resolved_plain = await resolve_integration_session(db_session, server.id)
    assert resolved_plain.id == active.id

    # Explicit inactive session id is rejected.
    with pytest.raises(RestExecutorError) as info:
        await resolve_integration_session(
            db_session, server.id, session_id=session.id
        )
    assert info.value.code == "session_not_found"

@pytest.mark.asyncio
async def test_execute_operation_tests_draft_unexposed_operation_against_version_base_url(
    db_session, monkeypatch
):
    """The "Test tool" path can try a draft version's unexposed operation."""
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)  # draft, all unexposed
    versions = await get_versions(db_session, server)
    assert versions and versions[0].status.value == "draft"
    version = versions[0]
    operation = await get_operation(db_session, version.id, "getWidget")
    assert operation.is_selected is False
    # Deliberately mismatch the display mirror; the version snapshot is authoritative.
    server.base_url = "https://mirror.invalid/do-not-use"
    await create_session(
        db_session, server, name="auth", auth_type="bearer_token",
        credentials={"token": SECRET},
    )
    await db_session.flush()
    captured, _ = _patch_http(
        monkeypatch, response=_json_response({"id": "w1", "name": "Widget"})
    )

    result = await RestExecutor().execute_operation(
        operation=operation,
        version=version,
        server=server,
        tool_input={"widget_id": "w1"},
        db=db_session,
    )

    assert captured[0]["url"] == "https://api.widgets.test/v1/widgets/w1"
    assert "mirror.invalid" not in captured[0]["url"]
    assert captured[0]["headers"].get("Authorization") == f"Bearer {SECRET}"
    assert result["success"] is True
    assert result["body"] == {"id": "w1", "name": "Widget"}
    assert SECRET not in json.dumps(result)


@pytest.mark.asyncio
async def test_execute_operation_rejects_operation_from_other_version(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    versions = await get_versions(db_session, server)
    version = versions[0]
    operation = await get_operation(db_session, version.id, "getWidget")
    wrong_version = SimpleNamespace(
        id=uuid.uuid4(), base_url="https://other.invalid", options=[]
    )
    with pytest.raises(RestExecutorError) as exc:
        await RestExecutor().execute_operation(
            operation=operation,
            version=wrong_version,
            server=server,
            tool_input={},
            db=db_session,
        )
    assert exc.value.code == "operation_version_mismatch"
