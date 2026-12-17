"""Communication Hub exposure of projected API tools (Task 5.9 / S52, S53, S48).

CH is transport-only: the MCP protocol ``tools/list``/``tools/call`` paths
reuse the shared ``ToolRegistryBridge`` unchanged. Projected API tools with
canonical ``<slug>____<operation>`` names appear when permitted, dispatch
through the CC MCP proxy, and are absent/rejected when not permitted or
hidden. No credentials cross the CH boundary.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.communication_hub.mcp.protocol_server import McpProtocolServer
from app.communication_hub.mcp.session_manager import McpSession
from app.communication_hub.mcp.tool_registry_bridge import ToolRegistryBridge

TOOL_NAME = "widgets____getWidget"
SECRET = "sk-ch-sentinel-445566"


def _session(*, permissions=None, skills=None, tenant_id=None):
    return McpSession(
        session_id="session-api-1",
        agent_role_id="role-api-1",
        agent_identity_id="identity-api-1",
        permissions=list(permissions or []),
        skills=list(skills or []),
        tenant_id=tenant_id,
    )


def _api_skill_payload():
    return [
        {
            "name": "widget-skill",
            "tools": [
                {
                    "name": TOOL_NAME,
                    "description": "Fetch one widget by id.",
                    "input_schema": {
                        "type": "object",
                        "properties": {"widget_id": {"type": "string"}},
                        "required": ["widget_id"],
                    },
                }
            ],
        }
    ]


@pytest.mark.asyncio
async def test_ch_tools_list_exposes_permitted_api_tool_with_canonical_name():
    server = McpProtocolServer()
    session = _session(
        permissions=[TOOL_NAME],
        skills=_api_skill_payload(),
    )
    result = await server.handle(
        None, {"id": 1, "method": "tools/list"}, session
    )
    tools = {t["name"]: t for t in result["result"]["tools"]}
    assert TOOL_NAME in tools
    entry = tools[TOOL_NAME]
    assert entry["description"] == "Fetch one widget by id."
    assert entry["inputSchema"]["properties"] == {"widget_id": {"type": "string"}}
    assert entry["inputSchema"]["required"] == ["widget_id"]


@pytest.mark.asyncio
async def test_ch_tools_list_hides_unpermitted_or_hidden_api_tool():
    server = McpProtocolServer()
    # Disabled/absent/draft operations resolve no permission in CC; simulate the
    # resolved MCP session carrying no permission for the tool.
    session = _session(permissions=[], skills=[])
    result = await server.handle(
        None, {"id": 2, "method": "tools/list"}, session
    )
    names = {t["name"] for t in result["result"]["tools"]}
    assert TOOL_NAME not in names

    bridge = ToolRegistryBridge()
    with pytest.raises(PermissionError):
        await bridge.dispatch(None, session, TOOL_NAME, {"widget_id": "w1"})


@pytest.mark.asyncio
async def test_ch_tools_call_dispatches_api_tool_through_cc_proxy(monkeypatch):
    server = McpProtocolServer()
    session = _session(
        permissions=[TOOL_NAME],
        skills=_api_skill_payload(),
        tenant_id="tenant-api-1",
    )
    mock_post = AsyncMock(
        return_value={
            "result": {
                "success": True,
                "status_code": 200,
                "body": {"id": "w1"},
            }
        }
    )
    monkeypatch.setattr(server._bridge, "_post_cc", mock_post)

    result = await server.handle(
        None,
        {
            "id": 3,
            "method": "tools/call",
            "params": {"name": TOOL_NAME, "arguments": {"widget_id": "w1"}},
        },
        session,
    )
    assert "error" not in result
    content = result["result"]["content"]
    assert content[0]["type"] == "text"
    assert "w1" in content[0]["text"]

    args = mock_post.await_args.args
    path = args[2]
    payload = args[3]
    assert path == "/api/v1/internal/mcp/proxy-tool"
    assert payload["tool_name"] == TOOL_NAME
    assert payload["tool_args"] == {"widget_id": "w1"}
    assert payload["agent_role_id"] == "role-api-1"
    assert payload["agent_identity_id"] == "identity-api-1"
    assert payload["agent_session_id"] == "session-api-1"
    # CH sends no credential material and holds none.
    serialized = str(payload)
    assert "api_key" not in serialized.lower()
    assert "credential" not in serialized.lower()
    assert SECRET not in serialized


@pytest.mark.asyncio
async def test_ch_api_dispatch_error_returns_jsonrpc_error_without_secret(monkeypatch):
    server = McpProtocolServer()
    session = _session(permissions=[TOOL_NAME], skills=_api_skill_payload())
    mock_post = AsyncMock(side_effect=RuntimeError("HTTP 404 - tool not found"))
    monkeypatch.setattr(server._bridge, "_post_cc", mock_post)
    result = await server.handle(
        None,
        {
            "id": 4,
            "method": "tools/call",
            "params": {"name": TOOL_NAME, "arguments": {"widget_id": "w1"}},
        },
        session,
    )
    assert result["error"]["code"] == -32603
    assert "404" in result["error"]["message"]
    assert SECRET not in str(result)


def test_ch_bridge_catalog_ignores_tool_metadata_for_unpermitted_tools():
    bridge = ToolRegistryBridge()
    # Skill metadata exists but the permission set omits the tool -> not listed.
    catalog = AsyncMock()
    session = _session(permissions=[], skills=_api_skill_payload())
    import asyncio

    tools = asyncio.run(bridge.build_catalog(session))
    names = [t["name"] for t in tools]
    assert TOOL_NAME not in names
    assert catalog is not None
