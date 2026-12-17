"""Legacy cc-entity migration tests (FIX-20261101-000319 lineage).

Simulates the pre-``cc____`` state — management/meta rows named
``system____<bare>`` on the old per-tenant "system" server, bound to the
legacy monolithic skill — and asserts the current AssistantSeeder migrates
them onto the per-tenant Control Center entity, retires the legacy rows and
the legacy skill, and provisions the module-skill split.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.models.mcp_hub import McpServer, McpTool
from app.db.models.skills import Skill, SkillToolBinding
from app.db.models.tenant import Tenant
from app.services.agents.assistant_seeder import (
    LEGACY_MANAGEMENT_SKILL_NAME,
    AssistantSeeder,
    _tenant_cc_server_id,
)
from app.services.agents.cc_module_taxonomy import CC_MODULE_TOOLS
from app.services.agents.system_tool_registry import SystemToolRegistry

_MANAGEMENT = SystemToolRegistry.get_management_tool_names()
_META = {
    "invoke_management_tool",
    "get_management_tool_schema",
    "list_management_tools",
    "search_assistant_knowledge",
}
_SEEDED = _MANAGEMENT | _META


async def _create_tenant(session, slug: str) -> Tenant:
    tenant = Tenant(id=uuid.uuid4(), slug=slug, name=slug.title(), status="active")
    session.add(tenant)
    await session.flush()
    return tenant


async def _seed_old_style(session, tenant_id) -> None:
    """Recreate the pre-migration state: system____ management rows + bindings."""
    old_server_id = uuid.uuid5(uuid.NAMESPACE_OID, f"parthenon:system-server:{tenant_id}")
    session.add(
        McpServer(
            id=old_server_id,
            tenant_id=tenant_id,
            name="system",
            slug="system",
            description="Built-in system tools available to all agents",
            base_url="",
            status="active",
        )
    )
    await session.flush()
    skill = (
        await session.execute(
            select(Skill).where(
                Skill.name == LEGACY_MANAGEMENT_SKILL_NAME,
                Skill.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if skill is None:
        skill = Skill(
            tenant_id=tenant_id,
            name=LEGACY_MANAGEMENT_SKILL_NAME,
            description="legacy monolithic management skill",
            is_active=True,
            is_system=True,
        )
        session.add(skill)
        await session.flush()
    order = 0
    for bare in sorted(_SEEDED):
        row_id = uuid.uuid5(
            uuid.NAMESPACE_OID, f"parthenon:legacy:{tenant_id}:{bare}"
        )
        session.add(
            McpTool(
                id=row_id,
                tenant_id=tenant_id,
                server_id=old_server_id,
                name=f"system____{bare}",
                original_name=bare,
                description=f"legacy {bare}",
                input_schema={"type": "object", "properties": {}},
                is_active=True,
            )
        )
        session.add(
            SkillToolBinding(skill_id=skill.id, tool_id=row_id, order=order)
        )
        order += 1
    await session.flush()


async def _legacy_skill_rows(session, tenant_id):
    return (
        await session.execute(
            select(McpTool).where(
                McpTool.tenant_id == tenant_id,
                McpTool.name.like("system____%"),
                McpTool.original_name.in_(_SEEDED),
            )
        )
    ).scalars().all()


@pytest.mark.asyncio
async def test_seeder_provisions_cc_entity_and_migrates_bindings(db_session) -> None:
    tenant = await _create_tenant(db_session, "cc-mig-a")
    await AssistantSeeder().run(db_session)
    await db_session.commit()
    await _seed_old_style(db_session, tenant.id)
    await db_session.commit()

    # Now run the seeder again — must migrate the legacy state.
    await AssistantSeeder().run(db_session)
    await db_session.commit()

    # CC server exists for the tenant.
    cc_server = await db_session.get(McpServer, _tenant_cc_server_id(tenant.id))
    assert cc_server is not None
    assert cc_server.slug == "cc"

    # cc____ rows exist for every management + meta tool, under the CC server.
    cc_rows = (
        await db_session.execute(
            select(McpTool).where(
                McpTool.tenant_id == tenant.id,
                McpTool.server_id == cc_server.id,
            )
        )
    ).scalars().all()
    by_original = {t.original_name: t for t in cc_rows}
    # cc rows = management + the 4 meta tools, PLUS human_intervene (a
    # general meta tool that keeps its utility____ name but needs a
    # per-tenant row on the CC server so the dispatch can resolve it).
    assert set(by_original) == _SEEDED | {"human_intervene"}
    for bare, row in by_original.items():
        expected_prefix = "utility____" if bare == "human_intervene" else "cc____"
        assert row.name == f"{expected_prefix}{bare}"
        assert row.is_active is True

    # Old system____ management rows are retired.
    assert await _legacy_skill_rows(db_session, tenant.id) == []

    # The legacy monolithic skill is retired by the split.
    legacy_skill = (
        await db_session.execute(
            select(Skill).where(
                Skill.name == LEGACY_MANAGEMENT_SKILL_NAME,
                Skill.tenant_id == tenant.id,
            )
        )
    ).scalar_one_or_none()
    assert legacy_skill is None


@pytest.mark.asyncio
async def test_seeder_migration_is_idempotent_across_restarts(db_session) -> None:
    tenant = await _create_tenant(db_session, "cc-mig-b")
    await AssistantSeeder().run(db_session)
    await db_session.commit()
    await _seed_old_style(db_session, tenant.id)
    await db_session.commit()

    await AssistantSeeder().run(db_session)
    await db_session.commit()
    await AssistantSeeder().run(db_session)
    await db_session.commit()

    cc_server = await db_session.get(McpServer, _tenant_cc_server_id(tenant.id))
    cc_rows = (
        await db_session.execute(
            select(McpTool).where(McpTool.server_id == cc_server.id)
        )
    ).scalars().all()
    assert len(cc_rows) == len(_SEEDED) + 1  # no duplicates (+ human_intervene)

    module_bindings = (
        await db_session.execute(
            select(SkillToolBinding)
            .join(Skill, Skill.id == SkillToolBinding.skill_id)
            .where(
                Skill.tenant_id == tenant.id,
                Skill.name.in_(CC_MODULE_TOOLS.keys()),
            )
        )
    ).scalars().all()
    assert len(module_bindings) == 109  # execution tools, bound exactly once

    assert await _legacy_skill_rows(db_session, tenant.id) == []


@pytest.mark.asyncio
async def test_seeder_fresh_tenant_has_no_legacy_rows(db_session) -> None:
    tenant = await _create_tenant(db_session, "cc-mig-c")
    await AssistantSeeder().run(db_session)
    await db_session.commit()

    assert await _legacy_skill_rows(db_session, tenant.id) == []
