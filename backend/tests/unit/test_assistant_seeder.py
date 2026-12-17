"""Unit tests for AssistantSeeder — idempotent, per-tenant provisioning.

The Control Center Assistant is a seeded ``AgentType`` (``is_system=True``,
conversational) wired like any other agent: a system ``cc-assistant`` role
granting the ``control-center-management`` ROUTING SOP, whose
``skill_invocation`` steps reference the 21 ``cc-<module>`` skills (each
binding only its module's tools), plus a built-in ``cc-assistant`` identity.
The legacy monolithic management skill is retired.  Running the seeder more
than once must be a no-op for rows already present.  The seeder never binds a
model — per-tenant model selection happens through the assistant-model API
endpoints.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.models.agents import (
    AgentIdentity,
    AgentIdentityKind,
    AgentInputType,
    AgentRole,
    AgentRoleIdentity,
    AgentRoleSOP,
    AgentType,
)
from app.db.models.mcp_hub import BuiltinKind
from app.db.models.skills import Skill, SkillToolBinding, Sop, SopStep, SopStepType
from app.db.models.tenant import Tenant
from app.services.agents.assistant_seeder import (
    ASSISTANT_AGENT_TYPE_NAME,
    ASSISTANT_GUARDRAIL_MAX_ITERATIONS,
    ASSISTANT_SYSTEM_INSTRUCTION,
    CC_ASSISTANT_IDENTITY_NAME,
    CC_ASSISTANT_ROLE_NAME,
    LEGACY_MANAGEMENT_SKILL_NAME,
    AssistantSeeder,
    ROUTING_SOP_INSTRUCTIONS,
    ROUTING_SOP_NAME,
)
from app.services.agents.cc_module_taxonomy import CC_MODULE_TOOLS
from app.services.agents.system_tool_registry import SystemToolRegistry


async def _create_tenant(session, slug: str) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        slug=slug,
        name=slug.title(),
        status="active",
    )
    session.add(tenant)
    await session.flush()
    return tenant


@pytest.mark.asyncio
async def test_seeder_is_idempotent(db_session) -> None:
    seeder = AssistantSeeder()

    first = await seeder.run(db_session)
    await db_session.commit()

    second = await seeder.run(db_session)
    await db_session.commit()

    # Summary is per-tenant with the new component keys.
    assert set(first.keys()) == {"tenants", "per_tenant"}
    for summary in (first, second):
        for tenant_summary in summary["per_tenant"].values():
            assert set(tenant_summary.keys()) == {
                "module_skills",
                "routing_sop",
                "role",
                "identity",
                "agent_type",
            }

    tenant_ids = (await db_session.execute(select(Tenant))).scalars().all()

    # Exactly one assistant agent type, routing SOP, role and identity per
    # tenant — and exactly 21 module skills per tenant.
    agent_types = (
        await db_session.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalars().all()
    assert len(agent_types) == len({a.tenant_id for a in agent_types}) == len(tenant_ids)

    sops = (
        await db_session.execute(select(Sop).where(Sop.name == ROUTING_SOP_NAME))
    ).scalars().all()
    assert len(sops) == len({s.tenant_id for s in sops}) == len(tenant_ids)

    roles = (
        await db_session.execute(select(AgentRole).where(AgentRole.name == CC_ASSISTANT_ROLE_NAME))
    ).scalars().all()
    assert len(roles) == len({r.tenant_id for r in roles}) == len(tenant_ids)

    identities = (
        await db_session.execute(
            select(AgentIdentity).where(AgentIdentity.name == CC_ASSISTANT_IDENTITY_NAME)
        )
    ).scalars().all()
    assert len(identities) == len({i.tenant_id for i in identities}) == len(tenant_ids)

    module_skills = (
        await db_session.execute(
            select(Skill).where(Skill.name.in_(CC_MODULE_TOOLS.keys()))
        )
    ).scalars().all()
    assert len(module_skills) == len(tenant_ids) * len(CC_MODULE_TOOLS)


@pytest.mark.asyncio
async def test_seeder_marks_assistant_as_system_conversational(db_session) -> None:
    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    agent_types = (
        await db_session.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalars().all()
    assert agent_types
    for agent_type in agent_types:
        assert agent_type.is_system is True
        assert agent_type.is_active is True
        assert agent_type.input_type == AgentInputType.conversation
        assert agent_type.system_instruction == ASSISTANT_SYSTEM_INSTRUCTION


@pytest.mark.asyncio
async def test_seeder_does_not_bind_a_model(db_session) -> None:
    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    agent_types = (
        await db_session.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalars().all()
    assert agent_types
    for agent_type in agent_types:
        assert agent_type.model_id is None


@pytest.mark.asyncio
async def test_seeder_upgrades_existing_non_system_agent_type(db_session) -> None:
    tenant = await _create_tenant(db_session, f"upgrade-{uuid.uuid4().hex[:6]}")
    await db_session.flush()
    legacy = AgentType(
        tenant_id=tenant.id,
        name=ASSISTANT_AGENT_TYPE_NAME,
        is_system=False,
        is_active=False,
        input_type=AgentInputType.conversation,
        guardrail_max_iterations=5,
    )
    db_session.add(legacy)
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    await db_session.refresh(legacy)
    assert legacy.is_system is True
    assert legacy.is_active is True
    assert legacy.guardrail_max_iterations == ASSISTANT_GUARDRAIL_MAX_ITERATIONS
    # Wired like any other agent: role + identity, no direct skill bindings.
    assert legacy.role_id is not None
    assert legacy.identity_id is not None


@pytest.mark.asyncio
async def test_seeder_sets_workflow_iteration_budget(db_session) -> None:
    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    agent_types = (
        await db_session.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalars().all()
    assert agent_types
    for agent_type in agent_types:
        assert agent_type.guardrail_max_iterations == ASSISTANT_GUARDRAIL_MAX_ITERATIONS


@pytest.mark.asyncio
async def test_module_skills_split_the_execution_tools(db_session) -> None:
    """Each cc-<module> skill binds ONLY its module's tools; the union covers
    every registry execution tool exactly once and no meta tool is bound."""
    tenant = await _create_tenant(db_session, f"split-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    rows = (
        await db_session.execute(
            select(Skill.name, SkillToolBinding.tool_id)
            .join(SkillToolBinding, SkillToolBinding.skill_id == Skill.id)
            .where(Skill.tenant_id == tenant.id, Skill.name.in_(CC_MODULE_TOOLS.keys()))
        )
    ).all()
    by_skill: dict[str, set] = {}
    for name, tool_id in rows:
        by_skill.setdefault(name, set()).add(tool_id)

    assert set(by_skill.keys()) == set(CC_MODULE_TOOLS.keys())

    # Resolve the canonical tool ids per bare name for this tenant.
    from app.db.models.mcp_hub import McpTool

    tool_rows = (
        await db_session.execute(
            select(McpTool.original_name, McpTool.id).where(McpTool.tenant_id == tenant.id)
        )
    ).all()
    id_by_name = {original: tid for original, tid in tool_rows}

    for module, expected_tools in CC_MODULE_TOOLS.items():
        bound_names = {
            original for original, tid in id_by_name.items() if tid in by_skill[module]
        }
        assert bound_names == set(expected_tools), module

    # Union coverage: every execution tool exactly once.
    bound_everything = [tid for ids in by_skill.values() for tid in ids]
    assert len(bound_everything) == len(set(bound_everything)) == 109
    meta_bare = SystemToolRegistry.get_meta_tool_names()
    meta_bound = {
        original
        for original, tid in id_by_name.items()
        if tid in set(bound_everything) and original in meta_bare
    }
    assert not meta_bound, "meta tools are always-injected, never skill-bound"


@pytest.mark.asyncio
async def test_module_skills_are_system_control_center(db_session) -> None:
    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    skills = (
        await db_session.execute(
            select(Skill).where(Skill.name.in_(CC_MODULE_TOOLS.keys()))
        )
    ).scalars().all()
    assert skills
    for skill in skills:
        assert skill.is_system is True
        assert skill.builtin_kind == BuiltinKind.control_center


@pytest.mark.asyncio
async def test_routing_sop_references_every_module_skill(db_session) -> None:
    tenant = await _create_tenant(db_session, f"sop-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    sop = (
        await db_session.execute(
            select(Sop).where(Sop.tenant_id == tenant.id, Sop.name == ROUTING_SOP_NAME)
        )
    ).scalar_one()
    assert sop.is_system is True
    assert sop.builtin_kind == BuiltinKind.control_center
    assert sop.instructions == ROUTING_SOP_INSTRUCTIONS

    steps = (
        await db_session.execute(
            select(SopStep).where(SopStep.sop_id == sop.id).order_by(SopStep.order)
        )
    ).scalars().all()
    assert len(steps) == len(CC_MODULE_TOOLS)
    assert all(s.step_type == SopStepType.skill_invocation for s in steps)
    step_skill_ids = {s.skill_id for s in steps}
    module_skill_ids = set(
        (
            await db_session.execute(
                select(Skill.id).where(
                    Skill.tenant_id == tenant.id, Skill.name.in_(CC_MODULE_TOOLS.keys())
                )
            )
        ).scalars().all()
    )
    assert step_skill_ids == module_skill_ids
    assert [s.order for s in steps] == list(range(len(steps)))


@pytest.mark.asyncio
async def test_assistant_is_directly_assigned_the_routing_sop(db_session) -> None:
    """Visibility model (association vs permission): the agent TYPE is
    directly ASSIGNED the routing SOP (AgentTypeSopBinding — what it sees,
    rendered in the topology); the cc-assistant role only GRANTS permission
    over it."""
    from app.db.models.agents import AgentTypeSopBinding

    tenant = await _create_tenant(db_session, f"assoc-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    assistant = (
        await db_session.execute(
            select(AgentType).where(
                AgentType.tenant_id == tenant.id,
                AgentType.name == ASSISTANT_AGENT_TYPE_NAME,
            )
        )
    ).scalar_one()
    sop = (
        await db_session.execute(
            select(Sop).where(
                Sop.tenant_id == tenant.id, Sop.name == ROUTING_SOP_NAME
            )
        )
    ).scalar_one()

    binding = (
        await db_session.execute(
            select(AgentTypeSopBinding).where(
                AgentTypeSopBinding.agent_type_id == assistant.id,
                AgentTypeSopBinding.sop_id == sop.id,
            )
        )
    ).scalar_one_or_none()
    assert binding is not None, (
        "the assistant must be DIRECTLY assigned the routing SOP — the role "
        "grant alone is permission, not the association"
    )
    assert binding.order == 0


@pytest.mark.asyncio
async def test_role_grants_sop_and_identity_is_linked(db_session) -> None:
    tenant = await _create_tenant(db_session, f"role-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    role = (
        await db_session.execute(
            select(AgentRole).where(
                AgentRole.tenant_id == tenant.id, AgentRole.name == CC_ASSISTANT_ROLE_NAME
            )
        )
    ).scalar_one()
    assert role.is_system is True
    assert role.builtin_kind == BuiltinKind.control_center

    sop = (
        await db_session.execute(
            select(Sop).where(
                Sop.tenant_id == tenant.id, Sop.name == ROUTING_SOP_NAME
            )
        )
    ).scalar_one()
    grant = (
        await db_session.execute(
            select(AgentRoleSOP).where(
                AgentRoleSOP.role_id == role.id, AgentRoleSOP.sop_id == sop.id
            )
        )
    ).scalar_one_or_none()
    assert grant is not None

    identity = (
        await db_session.execute(
            select(AgentIdentity).where(
                AgentIdentity.tenant_id == tenant.id,
                AgentIdentity.name == CC_ASSISTANT_IDENTITY_NAME,
            )
        )
    ).scalar_one()
    assert identity.identity_kind == AgentIdentityKind.built_in

    link = (
        await db_session.execute(
            select(AgentRoleIdentity).where(
                AgentRoleIdentity.role_id == role.id,
                AgentRoleIdentity.identity_id == identity.id,
            )
        )
    ).scalar_one_or_none()
    assert link is not None


@pytest.mark.asyncio
async def test_seeder_retires_the_legacy_monolithic_skill(db_session) -> None:
    tenant = await _create_tenant(db_session, f"legacy-{uuid.uuid4().hex[:6]}")
    await db_session.flush()
    legacy = Skill(
        tenant_id=tenant.id,
        name=LEGACY_MANAGEMENT_SKILL_NAME,
        description="old monolithic management skill",
        is_active=True,
        is_system=True,
    )
    db_session.add(legacy)
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    remaining = (
        await db_session.execute(
            select(Skill).where(
                Skill.tenant_id == tenant.id,
                Skill.name == LEGACY_MANAGEMENT_SKILL_NAME,
            )
        )
    ).scalars().all()
    assert remaining == []


@pytest.mark.asyncio
async def test_seeder_provisions_every_tenant(db_session) -> None:
    tenant_a = await _create_tenant(db_session, f"multi-a-{uuid.uuid4().hex[:6]}")
    tenant_b = await _create_tenant(db_session, f"multi-b-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    for tenant in (tenant_a, tenant_b):
        skills = (
            await db_session.execute(
                select(Skill).where(
                    Skill.tenant_id == tenant.id,
                    Skill.name.in_(CC_MODULE_TOOLS.keys()),
                )
            )
        ).scalars().all()
        assert len(skills) == len(CC_MODULE_TOOLS)
        sop = (
            await db_session.execute(
                select(Sop).where(
                    Sop.tenant_id == tenant.id, Sop.name == ROUTING_SOP_NAME
                )
            )
        ).scalar_one()
        assert sop is not None


@pytest.mark.asyncio
async def test_seeder_refreshes_stale_content(db_session) -> None:
    """A pre-existing routing SOP with drifted instructions converges."""
    tenant = await _create_tenant(db_session, f"stale-{uuid.uuid4().hex[:6]}")
    await db_session.flush()
    stale = Sop(
        tenant_id=tenant.id,
        name=ROUTING_SOP_NAME,
        description="stale",
        instructions="stale instructions",
        is_active=True,
        is_system=False,
    )
    db_session.add(stale)
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    await db_session.refresh(stale)
    assert stale.is_system is True
    assert stale.instructions == ROUTING_SOP_INSTRUCTIONS
    assert stale.builtin_kind == BuiltinKind.control_center


@pytest.mark.asyncio
async def test_seeder_one_tenant_failure_does_not_abort_the_rest(
    db_session, monkeypatch
) -> None:
    tenant_a = await _create_tenant(db_session, f"fail-a-{uuid.uuid4().hex[:6]}")
    tenant_b = await _create_tenant(db_session, f"fail-b-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    original = seeder._seed_tenant

    async def flaky(session, tenant_id):
        if tenant_id == tenant_a.id:
            raise RuntimeError("boom")
        return await original(session, tenant_id)

    monkeypatch.setattr(seeder, "_seed_tenant", flaky)
    summary = await seeder.run(db_session)
    await db_session.commit()

    assert summary["per_tenant"][str(tenant_a.id)] == "failed"
    assert isinstance(summary["per_tenant"][str(tenant_b.id)], dict)

    b_skills = (
        await db_session.execute(
            select(Skill).where(
                Skill.tenant_id == tenant_b.id,
                Skill.name.in_(CC_MODULE_TOOLS.keys()),
            )
        )
    ).scalars().all()
    assert len(b_skills) == len(CC_MODULE_TOOLS)


@pytest.mark.asyncio
async def test_instructions_name_the_remit_and_credential_rule(db_session) -> None:
    tenant = await _create_tenant(db_session, f"remit-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    agent_type = (
        await db_session.execute(
            select(AgentType).where(
                AgentType.tenant_id == tenant.id,
                AgentType.name == ASSISTANT_AGENT_TYPE_NAME,
            )
        )
    ).scalar_one()
    sop = (
        await db_session.execute(
            select(Sop).where(
                Sop.tenant_id == tenant.id, Sop.name == ROUTING_SOP_NAME
            )
        )
    ).scalar_one()

    combined = f"{agent_type.system_instruction}\n{sop.instructions}".lower()
    # Wider remit across the four module groups.
    for term in ("integrations", "tenant admin"):
        assert term in combined, term
    # Read-only observation families are named as informational.
    for term in ("dashboard metrics", "execution history", "delivery log"):
        assert term in combined, term
    # The credential boundary.
    assert "never" in combined and "secret" in combined
    # The progressive-disclosure flow.
    assert "load_skill" in combined and "use_skill_tool" in combined


@pytest.mark.asyncio
async def test_seeder_mirrors_every_registry_tool_row_once(db_session) -> None:
    """One cc tool row per registry management/meta entry; module bindings
    cover the execution set exactly once; re-run adds nothing."""
    from sqlalchemy import func

    from app.db.models.mcp_hub import McpTool

    tenant = await _create_tenant(db_session, f"mirror-{uuid.uuid4().hex[:6]}")
    await db_session.flush()

    seeded_names = (
        SystemToolRegistry.get_management_tool_names()
        | SystemToolRegistry.get_meta_tool_names()
    )
    expected = len(seeded_names)  # 109 execution + 5 meta tools

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    async def _counts() -> tuple[int, int]:
        tool_count = (
            await db_session.execute(
                select(func.count())
                .select_from(McpTool)
                .where(
                    McpTool.tenant_id == tenant.id,
                    McpTool.original_name.in_(seeded_names),
                )
            )
        ).scalar_one()
        binding_count = (
            await db_session.execute(
                select(func.count())
                .select_from(SkillToolBinding)
                .join(Skill, Skill.id == SkillToolBinding.skill_id)
                .where(
                    Skill.tenant_id == tenant.id,
                    Skill.name.in_(CC_MODULE_TOOLS.keys()),
                )
            )
        ).scalar_one()
        return tool_count, binding_count

    tool_count, binding_count = await _counts()
    assert tool_count == expected, tool_count
    assert binding_count == 109, binding_count

    # Re-running adds nothing (idempotent mirror/binding growth).
    await seeder.run(db_session)
    await db_session.commit()
    assert await _counts() == (tool_count, binding_count)
