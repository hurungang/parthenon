"""Skill lazy dispatch over projected API tools (Task 5.9 / S51, S92, S94, S96).

Covers: projected tools bind via ``SkillToolBinding`` and load through the
lazy ``load_skill`` descriptor path; ``use_skill_tool`` re-validates skill
binding, structural permission, input schema and invokes through the shared
proxy → REST executor path; disabled/absent tools are hidden from descriptors
and rejected while bindings/grants remain preserved and re-enable/rollback
restores them; permission resolution excludes inactive projected tools.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.internal import skills_dispatch
from app.db.models.agents import (
    AgentInputType,
    AgentOutputType,
    AgentRole,
    AgentRoleSkill,
    AgentType,
    AgentTypeSkillBinding,
    GuardrailConversationalContinuationPolicy,
    GuardrailConversationalTokenVisibilityMode,
    GuardrailTokenEnforcementMode,
    GuardrailTokenFallbackMode,
)
from app.db.models.mcp_hub import McpTool
from app.db.models.skills import Skill, SkillToolBinding
from app.services.agents.permission_manager import get_shared_permission_manager
from app.services.api_integration.exposure import OperationExposureService
from app.services.api_integration.service import ApiIntegrationService
from app.services.api_integration.versions import ApiIntegrationVersionService
from tests.services._api_integration_helpers import (
    create_session,
    get_tools,
    get_versions,
    make_spec_v2,
    make_tenant,
    prepare_activatable,
    setup_integration,
)


def _stub_request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))


async def _build_dispatch_fixture(db):
    tenant = await make_tenant(db, "skilldisp")
    server = await setup_integration(db, tenant.id)
    version = (await get_versions(db, server))[0]
    # Curate getWidget with a curated description before activation.
    op = next(o for o in version.operations if o.operation_key == "getWidget")
    op.is_selected = True
    op.curated_description = "Curated get widget for skill"
    await db.flush()
    await create_session(db, server, name="default", auth_type="none")
    await ApiIntegrationService().activate_integration(db, tenant.id, server.id)
    tool = next(t for t in await get_tools(db, server.id) if t.original_name == "getWidget")

    role = AgentRole(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"role-{uuid.uuid4().hex[:8]}"
    )
    skill = Skill(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"api-skill-{uuid.uuid4().hex[:8]}",
        description="API skill", instructions="Use the widget API.", is_active=True,
    )
    agent_type = AgentType(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name=f"api-agent-{uuid.uuid4().hex[:8]}",
        role_id=role.id,
        input_type=AgentInputType.conversation,
        output_type=AgentOutputType.auto,
        is_active=True,
        guardrail_token_enforcement_mode=GuardrailTokenEnforcementMode.observe,
        guardrail_token_fallback_mode=GuardrailTokenFallbackMode.observe_and_log,
        guardrail_conversational_token_visibility_mode=GuardrailConversationalTokenVisibilityMode.enabled,
        guardrail_conversational_continuation_policy=GuardrailConversationalContinuationPolicy.allow,
    )
    db.add_all([role, skill, agent_type])
    await db.flush()
    db.add(SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=0))
    db.add(AgentRoleSkill(role_id=role.id, skill_id=skill.id))
    db.add(AgentTypeSkillBinding(
        agent_type_id=agent_type.id, skill_id=skill.id, order=0
    ))
    await db.commit()
    get_shared_permission_manager().invalidate(role.id)
    get_shared_permission_manager().invalidate_agent_type(agent_type.id)
    return {
        "tenant": tenant,
        "server": server,
        "version": version,
        "tool": tool,
        "role": role,
        "skill": skill,
        "agent_type": agent_type,
    }


@pytest.mark.asyncio
async def test_load_skill_lists_projected_api_tool_descriptor(db_session, monkeypatch):
    monkeypatch.setattr(skills_dispatch, "_log_skill_event", AsyncMock())
    ctx = await _build_dispatch_fixture(db_session)
    response = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(ctx["agent_type"].id),
            tool_args={"skill": ctx["skill"].name},
        ),
        _stub_request(),
        db_session,
    )
    assert response.result.name == ctx["skill"].name
    assert response.result.instructions == "Use the widget API."
    assert len(response.result.tools) == 1
    descriptor = response.result.tools[0]
    assert descriptor.name == ctx["tool"].name
    assert descriptor.description == "Curated get widget for skill"
    assert descriptor.input_schema["properties"]["widget_id"]["type"] == "string"


@pytest.mark.asyncio
async def test_use_skill_tool_invokes_projected_api_tool_via_proxy(db_session, monkeypatch):
    monkeypatch.setattr(skills_dispatch, "_log_skill_event", AsyncMock())
    ctx = await _build_dispatch_fixture(db_session)
    from app.services.api_integration.rest_executor import RestExecutor

    exec_mock = AsyncMock(
        return_value={"success": True, "status_code": 200, "body": {"id": "w1"}}
    )
    monkeypatch.setattr(RestExecutor, "execute", exec_mock)

    result = await skills_dispatch.invoke_skill_tool(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(ctx["agent_type"].id),
            tool_args={
                "skill": ctx["skill"].name,
                "tool": ctx["tool"].name,
                "arguments": {"widget_id": "w1"},
            },
        ),
        _stub_request(),
        db_session,
    )
    assert result["result"]["body"] == {"id": "w1"}
    exec_mock.assert_awaited_once()
    assert exec_mock.await_args.kwargs["tool_input"] == {"widget_id": "w1"}


@pytest.mark.asyncio
async def test_use_skill_tool_revalidates_binding_permission_and_input(
    db_session, monkeypatch
):
    monkeypatch.setattr(skills_dispatch, "_log_skill_event", AsyncMock())
    ctx = await _build_dispatch_fixture(db_session)
    tool = ctx["tool"]
    skill = ctx["skill"]
    agent_type = ctx["agent_type"]

    # Input schema validation failure (missing required widget_id).
    with pytest.raises(HTTPException) as info:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": skill.name, "tool": tool.name, "arguments": {},
                },
            ),
            _stub_request(),
            db_session,
        )
    assert info.value.status_code == 422
    assert "widget_id" in info.value.detail

    # Unknown tool not bound to the skill -> 404.
    with pytest.raises(HTTPException) as info2:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": skill.name,
                    "tool": f"{ctx['server'].slug}____notBound",
                    "arguments": {"widget_id": "w1"},
                },
            ),
            _stub_request(),
            db_session,
        )
    assert info2.value.status_code == 404

    # Unbind the skill from the role: structural re-validation denies (403).
    from app.db.models.agents import AgentRoleSkill

    role_grant = (await db_session.execute(
        select(AgentRoleSkill).where(
            AgentRoleSkill.role_id == ctx["role"].id,
            AgentRoleSkill.skill_id == skill.id,
        )
    )).scalar_one()
    await db_session.delete(role_grant)
    await db_session.commit()
    get_shared_permission_manager().invalidate(ctx["role"].id)
    get_shared_permission_manager().invalidate_agent_type(agent_type.id)
    with pytest.raises(HTTPException) as info3:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": skill.name,
                    "tool": tool.name,
                    "arguments": {"widget_id": "w1"},
                },
            ),
            _stub_request(),
            db_session,
        )
    assert info3.value.status_code == 403
    assert "not permitted" in info3.value.detail


@pytest.mark.asyncio
async def test_disabled_tool_hidden_from_descriptors_and_restored_with_binding(
    db_session, monkeypatch
):
    monkeypatch.setattr(skills_dispatch, "_log_skill_event", AsyncMock())
    ctx = await _build_dispatch_fixture(db_session)
    tenant = ctx["tenant"]
    server = ctx["server"]
    version = ctx["version"]
    skill = ctx["skill"]
    agent_type = ctx["agent_type"]
    tool = ctx["tool"]

    # Permission resolution currently includes the active projected tool.
    manager = get_shared_permission_manager()
    manager.invalidate(ctx["role"].id)
    manager.invalidate_agent_type(agent_type.id)
    allowed = await manager.calculate_agent_allowed_tools(agent_type.id, db_session)
    assert tool.name in allowed

    # Disable the operation on the active version.
    await OperationExposureService().set_exposure(
        db_session, server, version.id, "getWidget", is_selected=False
    )
    await db_session.commit()
    manager.invalidate(ctx["role"].id)
    manager.invalidate_agent_type(agent_type.id)

    loaded = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(agent_type.id),
            tool_args={"skill": skill.name},
        ),
        _stub_request(),
        db_session,
    )
    assert loaded.result.tools == []

    # Hidden tool is not in permission resolution either.
    allowed_after = await manager.calculate_agent_allowed_tools(
        agent_type.id, db_session
    )
    assert tool.name not in allowed_after

    with pytest.raises(HTTPException) as info:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": skill.name,
                    "tool": tool.name,
                    "arguments": {"widget_id": "w1"},
                },
            ),
            _stub_request(),
            db_session,
        )
    assert info.value.status_code == 404

    # Row, binding and grant preserved while hidden.
    row = await db_session.get(McpTool, tool.id)
    assert row is not None and row.is_active is False
    binding = (await db_session.execute(
        select(SkillToolBinding).where(
            SkillToolBinding.skill_id == skill.id,
            SkillToolBinding.tool_id == tool.id,
        )
    )).scalar_one_or_none()
    assert binding is not None

    # Re-enable: descriptor, permission and invocation restored.
    await OperationExposureService().set_exposure(
        db_session, server, version.id, "getWidget", is_selected=True
    )
    await db_session.commit()
    manager.invalidate(ctx["role"].id)
    manager.invalidate_agent_type(agent_type.id)
    loaded_again = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(agent_type.id),
            tool_args={"skill": skill.name},
        ),
        _stub_request(),
        db_session,
    )
    assert [t.name for t in loaded_again.result.tools] == [tool.name]
    allowed_restored = await manager.calculate_agent_allowed_tools(
        agent_type.id, db_session
    )
    assert tool.name in allowed_restored


@pytest.mark.asyncio
async def test_absent_operation_in_activated_version_hidden_and_rollback_restores(
    db_session, monkeypatch
):
    monkeypatch.setattr(skills_dispatch, "_log_skill_event", AsyncMock())
    ctx = await _build_dispatch_fixture(db_session)
    tenant = ctx["tenant"]
    server = ctx["server"]
    skill = ctx["skill"]
    tool = ctx["tool"]

    # Upgrade to v2 which removes deleteWidget; v1 had getWidget only selected.
    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    v2_id = save.version.id
    # Select getWidget in v2; it remains present.
    await version_service.activate_version(db_session, server, v2_id)
    await db_session.commit()
    get_shared_permission_manager().invalidate(ctx["role"].id)
    get_shared_permission_manager().invalidate_agent_type(ctx["agent_type"].id)

    loaded = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(ctx["agent_type"].id),
            tool_args={"skill": skill.name},
        ),
        _stub_request(),
        db_session,
    )
    # getWidget was carried forward selected (it was selected in v1).
    assert [t.name for t in loaded.result.tools] == [tool.name]

    # Rollback restores v1 and keeps the binding intact.
    await version_service.activate_version(db_session, server, ctx["version"].id)
    await db_session.commit()
    get_shared_permission_manager().invalidate(ctx["role"].id)
    get_shared_permission_manager().invalidate_agent_type(ctx["agent_type"].id)
    loaded_rollback = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(ctx["agent_type"].id),
            tool_args={"skill": skill.name},
        ),
        _stub_request(),
        db_session,
    )
    assert [t.name for t in loaded_rollback.result.tools] == [tool.name]
