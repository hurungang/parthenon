"""Assistant seeder provisioning for API integration families (Task 5.8 / S63).

Running the seeder (including repeatedly) provisions the `cc____` management
tool rows for ``api_integration`` and ``api_session`` under the per-tenant
``cc`` server and binds them to the management skill exactly once per tenant.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.db.models.mcp_hub import McpServer, McpTool
from app.db.models.skills import Skill, SkillToolBinding
from app.db.models.tenant import Tenant
from app.services.agents.assistant_seeder import (
    AssistantSeeder,
)
from app.services.agents.system_tool_registry import SystemToolRegistry

#: The API-integration family lives in one module skill under the split.
API_MODULE_SKILL_NAME = "cc-api-integration"

API_FAMILY_TOOLS = {
    "create_api_integration",
    "update_api_integration",
    "list_api_integrations",
    "get_api_integration",
    "create_api_session",
    "update_api_session",
    "list_api_sessions",
    "get_api_session",
}


@pytest.mark.asyncio
async def test_seeder_provisions_api_family_cc_rows_and_bindings_idempotently(db_session):
    suffix = uuid.uuid4().hex[:8]
    extra = Tenant(
        id=uuid.uuid4(),
        name=f"Seeder API Tenant {suffix}",
        slug=f"seed-api-{suffix}",
        is_system_tenant=False,
    )
    db_session.add(extra)
    await db_session.flush()

    seeder = AssistantSeeder()
    await seeder.run(db_session)
    await db_session.commit()

    tenants = (await db_session.execute(select(Tenant))).scalars().all()
    tenant_ids = {t.id for t in tenants}
    assert extra.id in tenant_ids

    # cc server + cc____ rows exist for the new families per tenant.
    cc_servers = (
        await db_session.execute(
            select(McpServer).where(McpServer.slug == "cc")
        )
    ).scalars().all()
    cc_by_tenant = {srv.tenant_id: srv for srv in cc_servers}
    assert tenant_ids <= set(cc_by_tenant)

    tools_first_count: dict[uuid.UUID, int] = {}
    bindings_first_count: dict[uuid.UUID, int] = {}
    for tenant_id in tenant_ids:
        server = cc_by_tenant[tenant_id]
        tools = (
            await db_session.execute(
                select(McpTool).where(
                    McpTool.server_id == server.id,
                    McpTool.original_name.in_(API_FAMILY_TOOLS),
                )
            )
        ).scalars().all()
        assert {t.original_name for t in tools} == API_FAMILY_TOOLS
        for tool in tools:
            assert tool.name == f"cc____{tool.original_name}"
            assert tool.tenant_id == tenant_id
            assert tool.is_active is True

        skill = (
            await db_session.execute(
                select(Skill).where(
                    Skill.name == API_MODULE_SKILL_NAME,
                    Skill.tenant_id == tenant_id,
                )
            )
        ).scalar_one()
        bindings = (
            await db_session.execute(
                select(SkillToolBinding).where(SkillToolBinding.skill_id == skill.id)
            )
        ).scalars().all()
        bound_tool_ids = {b.tool_id for b in bindings}
        assert {t.id for t in tools} <= bound_tool_ids
        tools_first_count[tenant_id] = len(tools)
        bindings_first_count[tenant_id] = len(bindings)

    # Second run: idempotent — no duplicate rows or bindings.
    summary = await seeder.run(db_session)
    await db_session.commit()
    assert extra.id in {uuid.UUID(k) for k in summary["per_tenant"]}

    for tenant_id in tenant_ids:
        server = cc_by_tenant[tenant_id]
        tool_count = (
            await db_session.execute(
                select(func.count()).select_from(McpTool).where(
                    McpTool.server_id == server.id,
                    McpTool.original_name.in_(API_FAMILY_TOOLS),
                )
            )
        ).scalar_one()
        assert tool_count == tools_first_count[tenant_id] == len(API_FAMILY_TOOLS)
        skill = (
            await db_session.execute(
                select(Skill).where(
                    Skill.name == API_MODULE_SKILL_NAME,
                    Skill.tenant_id == tenant_id,
                )
            )
        ).scalar_one()
        binding_count = (
            await db_session.execute(
                select(func.count()).select_from(SkillToolBinding).where(
                    SkillToolBinding.skill_id == skill.id
                )
            )
        ).scalar_one()
        assert binding_count == bindings_first_count[tenant_id]

    # Registry lists the families' tool names (source of truth).
    assert API_FAMILY_TOOLS <= SystemToolRegistry.get_management_tool_names()
