"""Skill dispatcher (Phase 9 — skill-scoped lazy tool loading).

Covers:
- ``load_skill``: inherent skills (instructions + tool schema appendix),
  DB skills bound / not bound to the agent, unknown skills (404 with an
  actionable message).
- ``use_skill_tool``: binding validation (tool not part of the skill),
  in-band input validation errors, and routing to the EXISTING execution
  paths (system-tool endpoint / MCP proxy) without bypassing them.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.session import Base
from app.db.models.agents import (
    AgentInputType,
    AgentOutputType,
    AgentType,
    AgentTypeSkillBinding,
    GuardrailConversationalContinuationPolicy,
    GuardrailConversationalTokenVisibilityMode,
    GuardrailTokenEnforcementMode,
    GuardrailTokenFallbackMode,
)
from app.db.models.mcp_hub import McpServer, McpTool
from app.db.models.skills import Skill, SkillToolBinding
from app.db.models.tenant import Tenant
from app.api.v1.internal import skills_dispatch


@pytest_asyncio.fixture
async def isolated_db() -> AsyncSession:
    from app.services.tenancy.root_tenant import invalidate_root_tenant_cache

    invalidate_root_tenant_cache()
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )()
    session.add(
        Tenant(id=uuid.uuid4(), slug="root", name="Root", is_system_tenant=True)
    )
    await session.commit()
    yield session
    await session.rollback()
    await session.close()
    await engine.dispose()
    invalidate_root_tenant_cache()


def _stub_request() -> SimpleNamespace:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))


async def _make_agent_type(
    db: AsyncSession, tenant_id: uuid.UUID, name: str = "dispatch-agent"
) -> AgentType:
    agent_type = AgentType(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=name,
        description="d",
        input_type=AgentInputType.conversation,
        output_type=AgentOutputType.auto,
        is_active=True,
        guardrail_token_enforcement_mode=GuardrailTokenEnforcementMode.observe,
        guardrail_token_fallback_mode=GuardrailTokenFallbackMode.observe_and_log,
        guardrail_conversational_token_visibility_mode=GuardrailConversationalTokenVisibilityMode.enabled,
        guardrail_conversational_continuation_policy=GuardrailConversationalContinuationPolicy.allow,
    )
    db.add(agent_type)
    await db.commit()
    return agent_type


async def _make_bound_skill(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    agent_type_id: uuid.UUID,
    *,
    skill_name: str = "booking-skill",
    tool_name: str = "demo____createBooking",
    bind: bool = True,
) -> McpTool:
    tenant_uuid = tenant_id
    server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant_uuid,
        name="demo",
        slug="demo",
        base_url="http://localhost:9000",
    )
    db.add(server)
    await db.flush()
    tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant_uuid,
        server_id=server.id,
        name=tool_name,
        original_name=tool_name.split("____")[-1],
        description="create a booking",
        input_schema={
            "type": "object",
            "properties": {"guest": {"type": "string"}},
            "required": ["guest"],
        },
        is_active=True,
    )
    skill = Skill(
        id=uuid.uuid4(), tenant_id=tenant_uuid, name=skill_name,
        description="book things", instructions="Do the booking.",
    )
    db.add_all([tool, skill])
    await db.flush()
    db.add(SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=0))
    if bind:
        db.add(AgentTypeSkillBinding(
            agent_type_id=agent_type_id, skill_id=skill.id, order=0
        ))
    await db.commit()
    return tool


# ── load_skill ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_load_inherent_skill_returns_instructions_and_tool_schemas(
    isolated_db,
) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-inh", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)

    response = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(agent_type.id),
            tool_args={"skill": "self-context"},
        ),
        _stub_request(),
        isolated_db,
    )

    assert response.result.name == "self-context"
    assert response.result.instructions
    tool_names = {t.name for t in response.result.tools}
    assert "get_execution_log" in tool_names
    for descriptor in response.result.tools:
        assert descriptor.input_schema  # full schema appendix present


@pytest.mark.asyncio
async def test_load_unknown_skill_404(isolated_db) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-unk", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    with pytest.raises(HTTPException) as exc:
        await skills_dispatch.load_skill(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={"skill": "no-such-skill"},
            ),
            _stub_request(),
            isolated_db,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_load_unbound_db_skill_404(isolated_db) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-unb", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(
        isolated_db, tenant.id, agent_type.id, bind=False
    )
    with pytest.raises(HTTPException) as exc:
        await skills_dispatch.load_skill(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={"skill": "booking-skill"},
            ),
            _stub_request(),
            isolated_db,
        )
    assert exc.value.status_code == 404
    assert "not bound" in exc.value.detail


@pytest.mark.asyncio
async def test_load_bound_db_skill_returns_full_tools(isolated_db) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-bnd", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(isolated_db, tenant.id, agent_type.id)

    response = await skills_dispatch.load_skill(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(agent_type.id),
            tool_args={"skill": "booking-skill"},
        ),
        _stub_request(),
        isolated_db,
    )
    assert response.result.instructions == "Do the booking."
    assert [t.name for t in response.result.tools] == ["demo____createBooking"]
    assert response.result.tools[0].input_schema["required"] == ["guest"]




@pytest.mark.asyncio
async def test_context_preloads_only_dispatcher_for_bound_skills(isolated_db) -> None:
    """Skill-bound tools are NOT preloaded; only the dispatcher tools are.

    Structural lazy loading: the tool schema and invocation travel through
    load_skill / use_skill_tool, never the initial context."""
    from app.api.v1.internal.agent_data import get_agent_context

    tenant = Tenant(id=uuid.uuid4(), slug="disp-ctx", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(isolated_db, tenant.id, agent_type.id)

    context = await get_agent_context(agent_type_id=agent_type.id, db=isolated_db)

    assert "demo____createBooking" not in context.allowed_tools
    assert "utility____load_skill" in context.allowed_tools
    assert "utility____use_skill_tool" in context.allowed_tools
    skill_defs = [
        td for td in context.tool_definitions
        if (td.get("function") or {}).get("name") == "demo__createBooking"
    ]
    assert not skill_defs, "skill-bound tool must NOT be preloaded"
    # The skill summary survives so the model can load it on demand.
    assert "booking-skill" in {s.name for s in context.skills}

@pytest.mark.asyncio
async def test_optimization_command_run_keeps_inherent_tools_preloaded(
    isolated_db,
) -> None:
    """Command runs AUTO-LOAD the inherent skills → schemas stay preloaded."""
    from app.api.v1.internal.agent_data import get_agent_context
    from app.db.models.agents import AgentJob
    from app.services.agents.builtin_skills import get_inherent_tool_names
    from app.services.agents.command_prompts import OPTIMIZE_AND_VERIFY_SLUG

    tenant = Tenant(id=uuid.uuid4(), slug="disp-cmd", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    job = AgentJob(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        agent_type_id=agent_type.id,
        input_data={"__command": OPTIMIZE_AND_VERIFY_SLUG},
    )
    isolated_db.add(job)
    await isolated_db.commit()

    # Command runs execute on the workspace AUTHORING model — configure it
    # (root tenant is the workspace in tests).
    from app.db.models.agents import ModelConfig, ModelProvider
    from app.services.agents.workflow_generation_settings import (
        WORKFLOW_GENERATION_MODEL_KEY,
    )
    from app.services.tenancy.tenant_settings_service import set_value

    root = (
        await isolated_db.execute(
            select(Tenant).where(Tenant.is_system_tenant.is_(True))
        )
    ).scalar_one()
    isolated_db.add(ModelConfig(
        tenant_id=root.id,
        display_name="authoring",
        provider_type=ModelProvider.openai,
        enabled_models=["gpt-authoring"],
        encrypted_api_key="x",
    ))
    await isolated_db.flush()
    await set_value(isolated_db, root.id, WORKFLOW_GENERATION_MODEL_KEY, "gpt-authoring")
    await isolated_db.commit()

    context = await get_agent_context(
        agent_type_id=agent_type.id, db=isolated_db, session_id=job.id
    )
    for bare in get_inherent_tool_names():
        assert f"utility____{bare}" in context.allowed_tools, bare
    assert "utility____load_skill" in context.allowed_tools
    # Both stable dispatchers are always bound, including command runs.
    assert "utility____use_skill_tool" in context.allowed_tools


# ── use_skill_tool ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invoke_tool_rejects_a_tool_not_bound_to_the_skill(
    isolated_db,
) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-inv-unbound", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(isolated_db, tenant.id, agent_type.id)

    with pytest.raises(HTTPException) as exc:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": "booking-skill",
                    "tool": "demo____otherTool",
                    "arguments": {},
                },
            ),
            _stub_request(),
            isolated_db,
        )

    assert exc.value.status_code == 404
    assert "not bound to skill" in exc.value.detail


@pytest.mark.asyncio
async def test_invoke_tool_rejects_arguments_that_break_the_schema(
    isolated_db,
) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-inv-schema", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(isolated_db, tenant.id, agent_type.id)

    with pytest.raises(HTTPException) as exc:
        await skills_dispatch.invoke_skill_tool(
            skills_dispatch.SkillDispatchRequest(
                session_id=str(uuid.uuid4()),
                agent_type_id=str(agent_type.id),
                tool_args={
                    "skill": "booking-skill",
                    "tool": "demo____createBooking",
                    "arguments": {},
                },
            ),
            _stub_request(),
            isolated_db,
        )

    assert exc.value.status_code == 422
    assert "guest" in exc.value.detail


@pytest.mark.asyncio
async def test_invoke_tool_dispatches_through_the_mcp_proxy(
    isolated_db, monkeypatch
) -> None:
    tenant = Tenant(id=uuid.uuid4(), slug="disp-inv-ok", name="Disp")
    isolated_db.add(tenant)
    agent_type = await _make_agent_type(isolated_db, tenant.id)
    await _make_bound_skill(isolated_db, tenant.id, agent_type.id)

    captured: dict[str, object] = {}

    async def _fake_proxy(body, db):
        captured["tool_name"] = body.tool_name
        captured["tool_args"] = body.tool_args
        captured["agent_type_id"] = body.agent_type_id
        return SimpleNamespace(result={"booking": "BR-1"})

    monkeypatch.setattr(
        "app.api.v1.internal.mcp_proxy.proxy_mcp_tool", _fake_proxy
    )

    response = await skills_dispatch.invoke_skill_tool(
        skills_dispatch.SkillDispatchRequest(
            session_id=str(uuid.uuid4()),
            agent_type_id=str(agent_type.id),
            tool_args={
                "skill": "booking-skill",
                "tool": "demo____createBooking",
                "arguments": {"guest": "Ada"},
            },
        ),
        _stub_request(),
        isolated_db,
    )

    assert response == {"result": {"booking": "BR-1"}}
    assert captured["tool_name"] == "demo____createBooking"
    assert captured["tool_args"] == {"guest": "Ada"}
    assert captured["agent_type_id"] == str(agent_type.id)
