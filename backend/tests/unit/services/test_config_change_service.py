"""Push-based config-change marking (plan staleness performance).

The whole point of ``AgentConfigChangeService`` is that reads never traverse
the configuration surface: every impacting write stamps
``AgentType.config_changed_at`` for the affected agents. These tests cover the
fan-out (direct bindings, role bindings, data-type parents/children).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.agent_data_type import AgentDataType
from app.db.models.agents import (
    AgentRole,
    AgentRoleSOP,
    AgentRoleSkill,
    AgentType,
    AgentTypeSopBinding,
    AgentTypeSkillBinding,
)
from app.db.models.decision_tools import DecisionTool
from app.db.models.skills import Skill, SkillToolBinding, Sop, SopStep, SopStepType
from app.services.agents.config_change_service import AgentConfigChangeService
from app.services.system_one.decision_tool_service import decision_tool_virtual_tool_id


def _session_factory(test_engine):
    return async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )


async def _agent(session: AsyncSession, *, role_id: uuid.UUID | None = None) -> AgentType:
    agent = AgentType(name=f"cfg-{uuid.uuid4().hex[:8]}", role_id=role_id)
    agent.config_changed_at = datetime(2026, 1, 1, tzinfo=UTC)
    session.add(agent)
    await session.flush()
    return agent


async def _sop(session: AsyncSession) -> Sop:
    sop = Sop(name=f"sop-{uuid.uuid4().hex[:8]}")
    session.add(sop)
    await session.flush()
    return sop


async def _skill(session: AsyncSession) -> Skill:
    skill = Skill(name=f"skill-{uuid.uuid4().hex[:8]}")
    session.add(skill)
    await session.flush()
    return skill


async def _role(session: AsyncSession) -> AgentRole:
    role = AgentRole(name=f"role-{uuid.uuid4().hex[:8]}")
    session.add(role)
    await session.flush()
    return role


async def _data_type(
    session: AsyncSession,
    *,
    name: str,
    fields: list[dict] | None = None,
) -> AgentDataType:
    dt = AgentDataType(
        name=name,
        slug=f"{name}-{uuid.uuid4().hex[:6]}",
        fields=fields or [],
    )
    session.add(dt)
    await session.flush()
    return dt


async def _config_changed_at(session: AsyncSession, agent_id: uuid.UUID) -> datetime:
    value = await session.scalar(
        select(AgentType.config_changed_at).where(AgentType.id == agent_id)
    )
    assert value is not None
    return value


async def _decision_tool(session: AsyncSession, *, name: str | None = None) -> DecisionTool:
    tool = DecisionTool(name=name or f"dec-{uuid.uuid4().hex[:8]}")
    session.add(tool)
    await session.flush()
    return tool


async def _bind_decision_tool(
    session: AsyncSession, skill: Skill, tool: DecisionTool
) -> None:
    session.add(
        SkillToolBinding(
            id=uuid.uuid4(),
            skill_id=skill.id,
            tool_id=decision_tool_virtual_tool_id(tool.id),
            order=0,
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_direct_sop_binding_marks_the_agent(test_engine):
    async with _session_factory(test_engine)() as session:
        agent = await _agent(session)
        sop = await _sop(session)
        session.add(
            AgentTypeSopBinding(
                id=uuid.uuid4(),
                agent_type_id=agent.id,
                sop_id=sop.id,
                order=0,
                created_at=datetime.now(UTC),
            )
        )
        await session.flush()

        before = await _config_changed_at(session, agent.id)
        marked = await AgentConfigChangeService.mark_sop_changed(session, sop.id)
        await session.flush()

        assert marked == 1
        assert await _config_changed_at(session, agent.id) > before


@pytest.mark.asyncio
async def test_role_bound_sop_and_skill_mark_role_agents(test_engine):
    async with _session_factory(test_engine)() as session:
        role = await _role(session)
        agent = await _agent(session, role_id=role.id)
        sop = await _sop(session)
        skill = await _skill(session)
        session.add(AgentRoleSOP(role_id=role.id, sop_id=sop.id))
        session.add(AgentRoleSkill(role_id=role.id, skill_id=skill.id))
        await session.flush()

        before = await _config_changed_at(session, agent.id)
        await AgentConfigChangeService.mark_sop_changed(session, sop.id)
        await session.flush()
        assert await _config_changed_at(session, agent.id) > before

        before = await _config_changed_at(session, agent.id)
        await AgentConfigChangeService.mark_skill_changed(session, skill.id)
        await session.flush()
        assert await _config_changed_at(session, agent.id) > before


@pytest.mark.asyncio
async def test_direct_skill_binding_and_role_content_mark_the_agent(test_engine):
    async with _session_factory(test_engine)() as session:
        role = await _role(session)
        agent = await _agent(session, role_id=role.id)
        skill = await _skill(session)
        session.add(
            AgentTypeSkillBinding(
                id=uuid.uuid4(),
                agent_type_id=agent.id,
                skill_id=skill.id,
                order=0,
                created_at=datetime.now(UTC),
            )
        )
        await session.flush()

        before = await _config_changed_at(session, agent.id)
        await AgentConfigChangeService.mark_skill_changed(session, skill.id)
        await session.flush()
        assert await _config_changed_at(session, agent.id) > before

        before = await _config_changed_at(session, agent.id)
        await AgentConfigChangeService.mark_role_changed(session, role.id)
        await session.flush()
        assert await _config_changed_at(session, agent.id) > before


@pytest.mark.asyncio
async def test_child_data_type_edit_marks_agents_using_the_parent(test_engine):
    async with _session_factory(test_engine)() as session:
        child = await _data_type(session, name="Flight")
        parent = await _data_type(
            session,
            name="SearchRequest",
            fields=[{"name": "flights", "child_data_type_id": str(child.id)}],
        )
        parent_agent = await _agent(session)
        parent_agent.input_data_type_id = parent.id
        other_agent = await _agent(session)
        await session.flush()

        before_parent = await _config_changed_at(session, parent_agent.id)
        before_other = await _config_changed_at(session, other_agent.id)

        marked = await AgentConfigChangeService.mark_data_type_changed(
            session, child.id
        )
        await session.flush()

        assert marked == 1
        assert await _config_changed_at(session, parent_agent.id) > before_parent
        # An unrelated agent is not touched.
        assert await _config_changed_at(session, other_agent.id) == before_other


@pytest.mark.asyncio
async def test_decision_tool_change_marks_agents_direct_role_and_sop(test_engine):
    """Any agent that can REACH a decision tool is stamped.

    Reachability mirrors execution: a direct skill binding, a role grant, or a
    SOP step (SOP bound directly or granted through the role).
    """
    async with _session_factory(test_engine)() as session:
        tool = await _decision_tool(session)
        skill = await _skill(session)
        await _bind_decision_tool(session, skill, tool)

        role = await _role(session)
        direct_agent = await _agent(session)
        session.add(
            AgentTypeSkillBinding(
                id=uuid.uuid4(),
                agent_type_id=direct_agent.id,
                skill_id=skill.id,
                order=0,
                created_at=datetime.now(UTC),
            )
        )
        role_agent = await _agent(session, role_id=role.id)
        session.add(AgentRoleSkill(role_id=role.id, skill_id=skill.id))

        # SOP-step path: one agent binds the SOP directly, one gets it by role.
        sop = await _sop(session)
        session.add(
            SopStep(
                id=uuid.uuid4(),
                sop_id=sop.id,
                order=0,
                step_type=SopStepType.skill_invocation,
                skill_id=skill.id,
            )
        )
        sop_agent = await _agent(session)
        session.add(
            AgentTypeSopBinding(
                id=uuid.uuid4(),
                agent_type_id=sop_agent.id,
                sop_id=sop.id,
                order=0,
                created_at=datetime.now(UTC),
            )
        )
        role_sop_role = await _role(session)
        role_sop_agent = await _agent(session, role_id=role_sop_role.id)
        session.add(AgentRoleSOP(role_id=role_sop_role.id, sop_id=sop.id))

        unrelated = await _agent(session)
        await session.flush()

        affected = (direct_agent, role_agent, sop_agent, role_sop_agent)
        before = {
            agent.id: await _config_changed_at(session, agent.id)
            for agent in (*affected, unrelated)
        }

        marked = await AgentConfigChangeService.mark_decision_tool_changed(
            session, tool.id
        )
        await session.flush()

        assert marked == 4
        for agent in affected:
            assert await _config_changed_at(session, agent.id) > before[agent.id]
        assert await _config_changed_at(session, unrelated.id) == before[unrelated.id]


@pytest.mark.asyncio
async def test_data_type_edit_marks_agents_through_a_decision_tool(test_engine):
    """A data-type edit reaches agents that only touch it via a decision tool."""
    async with _session_factory(test_engine)() as session:
        data_type = await _data_type(session, name="DecisionInput")
        tool = await _decision_tool(session)
        tool.input_data_type_id = data_type.id
        skill = await _skill(session)
        await _bind_decision_tool(session, skill, tool)
        agent = await _agent(session)
        session.add(
            AgentTypeSkillBinding(
                id=uuid.uuid4(),
                agent_type_id=agent.id,
                skill_id=skill.id,
                order=0,
                created_at=datetime.now(UTC),
            )
        )
        other = await _agent(session)
        await session.flush()

        before = await _config_changed_at(session, agent.id)
        before_other = await _config_changed_at(session, other.id)

        await AgentConfigChangeService.mark_data_type_changed(session, data_type.id)
        await session.flush()

        assert await _config_changed_at(session, agent.id) > before
        assert await _config_changed_at(session, other.id) == before_other


@pytest.mark.asyncio
async def test_marking_is_a_noop_without_affected_agents(test_engine):
    async with _session_factory(test_engine)() as session:
        assert await AgentConfigChangeService.mark_agents(session, []) == 0
        sop = await _sop(session)
        assert await AgentConfigChangeService.mark_sop_changed(session, sop.id) == 0
        tool = await _decision_tool(session)
        assert (
            await AgentConfigChangeService.mark_decision_tool_changed(session, tool.id)
            == 0
        )


@pytest.mark.asyncio
async def test_marking_updates_loaded_instances_in_the_same_session(test_engine):
    """An in-session agent read right after marking sees the new timestamp."""
    async with _session_factory(test_engine)() as session:
        agent = await _agent(session)
        before = agent.config_changed_at
        await AgentConfigChangeService.mark_agents(session, [agent.id])
        await session.flush()
        assert agent.config_changed_at is not None
        assert agent.config_changed_at > before


@pytest.mark.asyncio
async def test_mark_agents_works_on_a_tenant_scoped_session(test_engine):
    """Regression: the tenant-scoping listener appends a ``tenant_id``
    criterion to ORM UPDATEs, which Python-side ``synchronize_session
    ="evaluate"`` cannot evaluate (500: "Cannot evaluate column:
    agent_types.tenant_id"). ``fetch`` must sync without error."""
    from app.db.models.tenant import Tenant
    from app.db.tenant_scoping import apply_tenant_scope

    async with _session_factory(test_engine)() as session:
        tenant = Tenant(id=uuid.uuid4(), slug=f"cfg-{uuid.uuid4().hex[:8]}", name="Cfg")
        session.add(tenant)
        await session.flush()

        apply_tenant_scope(session, tenant.id)

        agent = AgentType(
            tenant_id=tenant.id,
            name=f"cfg-{uuid.uuid4().hex[:8]}",
            config_changed_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        session.add(agent)
        await session.flush()

        before = agent.config_changed_at
        marked = await AgentConfigChangeService.mark_agents(session, [agent.id])
        await session.flush()

        assert marked == 1
        # Loaded instance synchronized by ``fetch``.
        assert agent.config_changed_at > before
        value = await session.scalar(
            select(AgentType.config_changed_at).where(AgentType.id == agent.id)
        )
        assert AgentConfigChangeService.as_utc(value) > before

