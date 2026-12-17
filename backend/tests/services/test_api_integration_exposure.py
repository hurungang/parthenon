"""Service/DB tests for in-place operation exposure/curation (Task 5.3 / S89–S98).

Covers enable/disable + curated descriptions in place (no new version),
immediate projection/unprojection on the active version, draft/inactive
catalogue-only toggling, preserved grants and skill bindings across
disable/re-enable, stable tool row identity, absence semantics (no ``removed``
status), view-only rejection and derived counts/availability.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.models.api_integration import (
    ApiOperationSyncStatus,
    ApiVersionStatus,
)
from app.db.models.identity import Role, RoleType
from app.db.models.mcp_hub import McpServerStatus, ToolPermission
from app.db.models.skills import Skill, SkillToolBinding
from app.services.api_integration.exposure import (
    OperationExposureError,
    OperationExposureService,
)
from app.services.api_integration.service import (
    ApiIntegrationService,
    serialize_integration_detail,
)
from app.services.api_integration.versions import (
    ApiIntegrationVersionService,
    VersionConflictError,
)
from tests.services._api_integration_helpers import (
    create_session,
    get_operation,
    get_operations,
    get_tools,
    get_versions,
    make_spec_v2,
    make_tenant,
    prepare_activatable,
    setup_integration,
)


async def _active_integration(db, *, select_operations=None):
    tenant = await make_tenant(db)
    server = await setup_integration(db, tenant.id)
    version, session = await prepare_activatable(
        db, tenant.id, server, select_operations=select_operations
    )
    await ApiIntegrationService().activate_integration(db, tenant.id, server.id)
    return tenant, server, version


@pytest.mark.asyncio
async def test_enable_on_active_version_projects_tool_immediately_without_new_version(
    db_session,
):
    tenant, server, version = await _active_integration(
        db_session, select_operations=("getWidget",)
    )
    active_names = {t.name for t in await get_tools(db_session, server.id) if t.is_active}
    assert active_names == {f"{server.slug}____getWidget"}

    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session, server, version.id, "createWidget", is_selected=True,
        curated_description="Create a widget (curated)",
    )
    assert result["exposed_count"] == 2
    assert result["is_active"] is True
    assert result["is_live"] is True
    assert result["server_status"] == "active"
    assert result["updated"][0]["available"] is True
    assert result["updated"][0]["sync_status"] == "active"

    tools = {t.name: t for t in await get_tools(db_session, server.id)}
    assert f"{server.slug}____createWidget" in tools
    tool = tools[f"{server.slug}____createWidget"]
    assert tool.is_active is True
    assert tool.description == "Create a widget (curated)"
    assert tool.tenant_id == server.tenant_id

    # Version count/number/status unchanged: curation is in place.
    versions = await get_versions(db_session, server)
    assert len(versions) == 1
    assert versions[0].version_number == 1
    assert versions[0].status == ApiVersionStatus.active


@pytest.mark.asyncio
async def test_disable_on_active_version_hides_tool_but_keeps_row_and_grants_bindings(
    db_session,
):
    tenant, server, version = await _active_integration(db_session)
    tools = {t.name: t for t in await get_tools(db_session, server.id)}
    tool = tools[f"{server.slug}____getWidget"]
    tool_id = tool.id

    role = Role(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"r-{uuid.uuid4().hex[:8]}",
        role_type=RoleType.agent, is_active=True,
    )
    skill = Skill(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"s-{uuid.uuid4().hex[:8]}",
        description="d", instructions="i", is_active=True,
    )
    db_session.add_all([role, skill])
    await db_session.flush()
    db_session.add(ToolPermission(tool_id=tool_id, role_id=role.id))
    db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=tool_id, order=0))
    await db_session.flush()

    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session, server, version.id, "getWidget", is_selected=False
    )
    assert result["exposed_count"] == 2
    updated = result["updated"][0]
    assert updated["available"] is False
    assert updated["sync_status"] == "inactive"
    assert updated["effective_description"] == "Fetch one widget by id."

    # Tool row retained, inactive; grants/bindings retained.
    row = await db_session.get(type(tool), tool_id)
    assert row is not None
    assert row.is_active is False
    assert row.name == f"{server.slug}____getWidget"
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == tool_id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == tool_id)
    )).scalar_one_or_none() is not None

    # Catalogue/detail reflects unavailable state immediately.
    server_fresh = await ApiIntegrationService().require_integration(
        db_session, tenant.id, server.id
    )
    detail = serialize_integration_detail(server_fresh)
    get_entry = next(
        op for op in detail["catalogue"] if op["operation_key"] == "getWidget"
    )
    assert get_entry["is_selected"] is False
    assert get_entry["availability"] == "inactive"
    assert get_entry["is_available"] is False

    # Re-enable restores the same stable tool row and prior configuration.
    result = await exposure.set_exposure(
        db_session, server, version.id, "getWidget", is_selected=True
    )
    assert result["updated"][0]["available"] is True
    row = await db_session.get(type(tool), tool_id)
    assert row.id == tool_id
    assert row.name == f"{server.slug}____getWidget"
    assert row.is_active is True
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == tool_id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == tool_id)
    )).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_toggling_draft_version_persists_without_agent_effect(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    await create_session(db_session, server, name="default", auth_type="none")

    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session, server, version.id, "getWidget", is_selected=True
    )
    assert result["is_active"] is False
    assert result["is_live"] is False
    assert result["updated"][0]["available"] is False
    assert result["updated"][0]["sync_status"] == "pending"
    # No projected tools exist for a draft integration/version.
    assert await get_tools(db_session, server.id) == []
    assert server.status == McpServerStatus.draft
    op = await get_operation(db_session, version.id, "getWidget")
    assert op.is_selected is True


@pytest.mark.asyncio
async def test_toggling_inactive_older_version_is_rejected_view_only(db_session):
    tenant, server, v1 = await _active_integration(db_session)
    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(db_session, server, make_spec_v2())
    v2 = save.version
    await version_service.activate_version(db_session, server, v2.id)
    # v1 is now inactive and not the latest draft -> view-only.
    versions = await get_versions(db_session, server)
    v1 = next(v for v in versions if v.version_number == 1)
    assert v1.status == ApiVersionStatus.inactive

    exposure = OperationExposureService()
    with pytest.raises(OperationExposureError) as info:
        await exposure.set_exposure(
            db_session, server, v1.id, "getWidget", is_selected=False
        )
    assert info.value.status_code == 409
    assert info.value.code == "version_not_editable"
    op = await get_operation(db_session, v1.id, "getWidget")
    assert op.is_selected is True  # unchanged


@pytest.mark.asyncio
async def test_toggling_inactive_version_when_integration_deactivated_is_catalogue_only(
    db_session,
):
    tenant, server, version = await _active_integration(db_session)
    service = ApiIntegrationService()
    await service.deactivate_integration(db_session, tenant.id, server.id)
    server = await service.require_integration(db_session, tenant.id, server.id)
    assert server.status == McpServerStatus.inactive

    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session, server, version.id, "deleteWidget", is_selected=False
    )
    assert result["is_active"] is True
    assert result["is_live"] is False
    assert result["updated"][0]["available"] is False
    assert result["updated"][0]["sync_status"] == "inactive"
    # Tool row remains inactive (integration deactivated).
    tools = {t.name: t for t in await get_tools(db_session, server.id)}
    assert tools[f"{server.slug}____deleteWidget"].is_active is False


@pytest.mark.asyncio
async def test_absence_semantics_no_removed_sync_status_and_rollback_restores(db_session):
    tenant, server, v1 = await _active_integration(db_session)
    # The enum has no 'removed' state.
    assert {s.value for s in ApiOperationSyncStatus} == {
        "pending",
        "active",
        "inactive",
    }

    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(db_session, server, make_spec_v2())
    v2 = save.version

    tools_before = {t.name: t for t in await get_tools(db_session, server.id)}
    delete_tool = tools_before[f"{server.slug}____deleteWidget"]
    role = Role(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"r-{uuid.uuid4().hex[:8]}",
        role_type=RoleType.agent, is_active=True,
    )
    skill = Skill(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"s-{uuid.uuid4().hex[:8]}",
        description="d", instructions="i", is_active=True,
    )
    db_session.add_all([role, skill])
    await db_session.flush()
    db_session.add(ToolPermission(tool_id=delete_tool.id, role_id=role.id))
    db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=delete_tool.id, order=0))
    await db_session.flush()

    # v2 does not contain deleteWidget (absence, no removed row).
    v2_ops = await get_operations(db_session, v2.id)
    assert "deleteWidget" not in {op.operation_key for op in v2_ops}

    await version_service.activate_version(db_session, server, v2.id)
    tools_v2 = {t.name: t for t in await get_tools(db_session, server.id)}
    assert tools_v2[f"{server.slug}____deleteWidget"].is_active is False
    assert tools_v2[f"{server.slug}____deleteWidget"].api_operation_id is None
    # Added listWidgets defaults unexposed and does not project active.
    v2_list = next(o for o in v2_ops if o.operation_key == "listWidgets")
    assert v2_list.is_selected is False
    assert tools_v2[f"{server.slug}____listWidgets"].is_active is False
    # Old-version operations are pending/inactive (not removed).
    for op in await get_operations(db_session, v1.id):
        assert op.sync_status in (
            ApiOperationSyncStatus.pending,
            ApiOperationSyncStatus.inactive,
        )

    # Rollback restores deleteWidget row/grants/bindings.
    await version_service.activate_version(db_session, server, v1.id)
    tools_rollback = {t.name: t for t in await get_tools(db_session, server.id)}
    restored = tools_rollback[f"{server.slug}____deleteWidget"]
    assert restored.id == delete_tool.id
    assert restored.is_active is True
    assert restored.api_operation_id is not None
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == delete_tool.id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == delete_tool.id)
    )).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_toggle_descriptions_do_not_create_versions_and_counts_update(db_session):
    tenant, server, version = await _active_integration(
        db_session, select_operations=("getWidget",)
    )
    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session, server, version.id, "deleteWidget",
        is_selected=True, curated_description="Delete widget (safe)",
    )
    assert result["exposed_count"] == 2
    assert result["catalogue_count"] == 3
    # toggle description only on active version updates tool description immediately
    result2 = await exposure.set_exposure(
        db_session, server, version.id, "getWidget",
        curated_description="Get widget (curated)",
    )
    assert result2["exposed_count"] == 2
    tools = {t.name: t for t in await get_tools(db_session, server.id)}
    assert tools[f"{server.slug}____getWidget"].description == "Get widget (curated)"
    assert tools[f"{server.slug}____deleteWidget"].description == "Delete widget (safe)"
    assert len(await get_versions(db_session, server)) == 1
