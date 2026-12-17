"""Service/DB tests for curator/projector lifecycle (Task 5.3).

Covers full version catalogue persistence (unexposed by default), draft
exposes nothing, effective description precedence, activation gate failures,
stable tool projection/repoint, activation/deactivation/rollback with
preserved permission grants and skill bindings, ``base_url`` display mirror,
delete cleanup/slug reuse and derived wizard stages.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiOperationSyncStatus,
    ApiSpecParseStatus,
    ApiVersionStatus,
)
from app.db.models.identity import Role, RoleType
from app.db.models.mcp_hub import (
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    ToolPermission,
)
from app.db.models.skills import Skill, SkillToolBinding
from app.services.api_integration.exposure import (
    OperationExposureError,
    OperationExposureService,
)
from app.services.api_integration.projector import (
    ActivationPrerequisiteError,
    CuratorProjector,
    effective_description,
    is_version_editable,
)
from app.services.api_integration.service import (
    ApiIntegrationNotFoundError,
    ApiIntegrationService,
    serialize_integration_detail,
)
from app.services.api_integration.versions import (
    ApiIntegrationVersionService,
    VersionConflictError,
)
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    create_session,
    get_operation,
    get_operations,
    get_profile,
    get_tools,
    get_versions,
    make_spec_with_undescribed,
    make_tenant,
    prepare_activatable,
    setup_integration,
    unique_slug,
)


async def _activate_all(db, tenant_id, server, **kwargs):
    version, session = await prepare_activatable(db, tenant_id, server, **kwargs)
    service = ApiIntegrationService()
    await service.activate_integration(db, tenant_id, server.id)
    return version, session


# ── Catalogue persistence & draft exposure ───────────────────────────────────


@pytest.mark.asyncio
async def test_import_persists_full_catalogue_unexposed_and_projects_nothing(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)

    versions = await get_versions(db_session, server)
    assert len(versions) == 1
    version = versions[0]
    assert version.version_number == 1
    assert version.status == ApiVersionStatus.draft
    assert version.parse_status == ApiSpecParseStatus.valid
    assert version.base_url == "https://api.widgets.test/v1"
    assert version.content_hash

    ops = await get_operations(db_session, version.id)
    assert {op.operation_key for op in ops} == {
        "getWidget",
        "createWidget",
        "deleteWidget",
    }
    assert all(op.is_selected is False for op in ops)
    assert all(op.sync_status == ApiOperationSyncStatus.inactive for op in ops)
    assert all(op.tool_name.startswith(server.slug + "____") for op in ops)
    assert all(op.input_schema for op in ops)

    # Draft exposes nothing: no projected tool rows, server remains draft.
    assert await get_tools(db_session, server.id) == []
    assert server.kind == McpServerKind.api
    assert server.status == McpServerStatus.draft
    profile = await get_profile(db_session, server)
    assert profile.active_version_id is None
    assert profile.activated_at is None


@pytest.mark.asyncio
async def test_effective_description_precedence(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    op = await get_operation(db_session, version.id, "getWidget")

    assert effective_description(op) == "Fetch one widget by id."
    op.curated_description = "  Curated description  "
    assert effective_description(op) == "Curated description"
    op.curated_description = "   "
    assert effective_description(op) == "Fetch one widget by id."


@pytest.mark.asyncio
async def test_in_place_curation_updates_version_without_creating_a_new_one(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]

    exposure = OperationExposureService()
    result = await exposure.set_exposure(
        db_session,
        server,
        version.id,
        "getWidget",
        is_selected=True,
        curated_description="Get one widget",
    )

    assert result["exposed_count"] == 1
    assert result["catalogue_count"] == 3
    assert result["is_active"] is False
    assert result["is_live"] is False
    assert result["version_number"] == 1
    assert result["version_status"] == "draft"
    assert result["updated"][0]["effective_description"] == "Get one widget"
    assert result["updated"][0]["sync_status"] == "pending"

    ops = await get_operations(db_session, version.id)
    assert len(ops) == 3
    stored = next(o for o in ops if o.operation_key == "getWidget")
    assert stored.is_selected is True
    assert stored.curated_description == "Get one widget"

    versions = await get_versions(db_session, server)
    assert len(versions) == 1
    assert versions[0].version_number == 1
    assert versions[0].status == ApiVersionStatus.draft
    # Draft curation persists catalogue-only: still no tool row.
    assert await get_tools(db_session, server.id) == []


@pytest.mark.asyncio
async def test_curation_clears_description_override_and_returns_effective_api_text(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    exposure = OperationExposureService()
    await exposure.set_exposure(
        db_session, server, version.id, "getWidget", curated_description="Override"
    )
    result = await exposure.set_exposure(
        db_session, server, version.id, "getWidget", curated_description=""
    )
    updated = result["updated"][0]
    assert updated["curated_description"] is None
    assert updated["effective_description"] == "Fetch one widget by id."


@pytest.mark.asyncio
async def test_curation_rejects_unknown_operation_and_empty_batch(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    exposure = OperationExposureService()

    with pytest.raises(OperationExposureError) as info:
        await exposure.set_exposure(
            db_session, server, version.id, "doesNotExist", is_selected=True
        )
    assert info.value.status_code == 404
    assert info.value.code == "operation_not_found"

    with pytest.raises(OperationExposureError) as info2:
        await exposure.apply_updates(db_session, server, version.id, [])
    assert info2.value.code == "validation_failed"


# ── Activation prerequisites ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_activation_gate_no_version(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id, import_spec=False)
    service = ApiIntegrationService()
    with pytest.raises(Exception) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert getattr(info.value, "code", None) == "no_version"
    assert getattr(info.value, "status_code", None) == 409
    assert server.status == McpServerStatus.draft


@pytest.mark.asyncio
async def test_activation_gate_no_exposed_operations(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    await create_session(db_session, server)
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert "no_exposed_operations" in {p["code"] for p in info.value.errors}
    assert server.status == McpServerStatus.draft
    assert await get_tools(db_session, server.id) == []


@pytest.mark.asyncio
async def test_activation_gate_missing_effective_description(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(
        db_session, tenant.id, spec=make_spec_with_undescribed()
    )
    version = (await get_versions(db_session, server))[0]
    op = (await get_operations(db_session, version.id))[0]
    op.is_selected = True
    await db_session.flush()
    await create_session(db_session, server)
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    codes = {p["code"] for p in info.value.errors}
    assert "missing_tool_description" in codes
    msg = " ".join(p["problem"] for p in info.value.errors)
    assert "ping" in msg


@pytest.mark.asyncio
async def test_activation_gate_no_session(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    for op in await get_operations(db_session, version.id):
        op.is_selected = True
    await db_session.flush()
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert "no_active_session" in {p["code"] for p in info.value.errors}
    assert await get_tools(db_session, server.id) == []


@pytest.mark.asyncio
async def test_activation_gate_unusable_session_missing_credentials(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = (await get_versions(db_session, server))[0]
    for op in await get_operations(db_session, version.id):
        op.is_selected = True
    await db_session.flush()
    # API key session created WITHOUT credentials -> unconfigured/unusable.
    await create_session(
        db_session, server, name="unconfigured", auth_type="api_key", credentials=None
    )
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert "session_not_usable" in {p["code"] for p in info.value.errors}
    assert server.status == McpServerStatus.draft


@pytest.mark.asyncio
async def test_activation_gate_reserved_or_invalid_slug(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    await prepare_activatable(db_session, tenant.id, server)
    # Mutate the persisted slug directly to simulate a reserved namespace.
    server.slug = "utility"
    await db_session.flush()
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert "invalid_slug" in {p["code"] for p in info.value.errors}


@pytest.mark.asyncio
async def test_activation_gate_missing_base_url(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version = await prepare_activatable(db_session, tenant.id, server)
    version[0].base_url = ""
    await db_session.flush()
    service = ApiIntegrationService()
    with pytest.raises(ActivationPrerequisiteError) as info:
        await service.activate_integration(db_session, tenant.id, server.id)
    assert "invalid_base_url" in {p["code"] for p in info.value.errors}


# ── Activation projection / deactivation ─────────────────────────────────────


@pytest.mark.asyncio
async def test_activation_projects_selected_operations_and_sets_timestamps(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version, session = await prepare_activatable(
        db_session, tenant.id, server, select_operations=("getWidget", "createWidget")
    )
    service = ApiIntegrationService()
    result = await service.activate_integration(db_session, tenant.id, server.id)

    assert result["status"] == McpServerStatus.active
    assert server.status == McpServerStatus.active
    assert server.base_url == version.base_url
    profile = await get_profile(db_session, server)
    assert profile.active_version_id == version.id
    assert profile.activated_at is not None
    assert version.activated_at is not None
    assert version.status == ApiVersionStatus.active

    tools = await get_tools(db_session, server.id)
    assert {t.name for t in tools} == {
        f"{server.slug}____getWidget",
        f"{server.slug}____createWidget",
        f"{server.slug}____deleteWidget",
    }
    by_name = {t.name: t for t in tools}
    get_tool = by_name[f"{server.slug}____getWidget"]
    get_op = await get_operation(db_session, version.id, "getWidget")
    assert get_tool.is_active is True
    assert get_tool.original_name == "getWidget"
    assert get_tool.description == "Fetch one widget by id."
    assert get_tool.input_schema == get_op.input_schema
    assert get_tool.api_operation_id == get_op.id
    assert get_tool.tenant_id == server.tenant_id

    ops = {o.operation_key: o for o in await get_operations(db_session, version.id)}
    assert ops["getWidget"].sync_status == ApiOperationSyncStatus.active
    assert ops["createWidget"].sync_status == ApiOperationSyncStatus.active
    assert ops["deleteWidget"].sync_status == ApiOperationSyncStatus.inactive
    # deleteWidget was not selected -> stable tool row deactivated (not active).
    assert by_name[f"{server.slug}____deleteWidget"].is_active is False
    assert {
        t.name for t in tools if t.is_active
    } == {
        f"{server.slug}____getWidget",
        f"{server.slug}____createWidget",
    }


@pytest.mark.asyncio
async def test_deactivation_hides_tools_but_preserves_rows_grants_bindings_and_sessions(
    db_session,
):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    version, session = await _activate_all(db_session, tenant.id, server)

    tools = {t.name: t for t in await get_tools(db_session, server.id)}
    get_tool = tools[f"{server.slug}____getWidget"]

    role = Role(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name=f"role-{uuid.uuid4().hex[:8]}",
        role_type=RoleType.agent,
        is_active=True,
    )
    skill = Skill(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name=f"skill-{uuid.uuid4().hex[:8]}",
        description="d",
        instructions="i",
        is_active=True,
    )
    db_session.add_all([role, skill])
    await db_session.flush()
    db_session.add(ToolPermission(tool_id=get_tool.id, role_id=role.id))
    db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=get_tool.id, order=0))
    await db_session.flush()

    service = ApiIntegrationService()
    result = await service.deactivate_integration(db_session, tenant.id, server.id)
    assert result["status"] == McpServerStatus.inactive
    assert result["hidden_tool_count"] == 3
    assert server.status == McpServerStatus.inactive
    assert all(t.is_active is False for t in await get_tools(db_session, server.id))
    ops = await get_operations(db_session, version.id)
    assert all(o.sync_status == ApiOperationSyncStatus.inactive for o in ops)

    # Rows, grants and bindings preserved.
    assert len(await get_tools(db_session, server.id)) == 3
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == get_tool.id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == get_tool.id)
    )).scalar_one_or_none() is not None
    assert await db_session.get(McpSession, session.id) is not None

    # Reactivation restores only currently selected operations.
    server_id = server.id
    tenant_id = tenant.id
    db_session.expire_all()
    server = await ApiIntegrationService().require_integration(
        db_session, tenant_id, server_id
    )
    await service.activate_integration(db_session, tenant_id, server.id)
    active_names = {
        t.name for t in await get_tools(db_session, server.id) if t.is_active
    }
    assert active_names == {
        f"{server.slug}____getWidget",
        f"{server.slug}____createWidget",
        f"{server.slug}____deleteWidget",
    }


@pytest.mark.asyncio
async def test_stable_tool_rows_are_reused_and_repointed_across_versions_and_rollback(
    db_session,
):
    from app.services.api_integration.versions import VersionSaveResult

    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    v1, session = await _activate_all(db_session, tenant.id, server)
    tools_v1 = {t.name: t for t in await get_tools(db_session, server.id)}
    get_tool_id = tools_v1[f"{server.slug}____getWidget"].id
    delete_tool_id = tools_v1[f"{server.slug}____deleteWidget"].id
    get_v1_op_id = tools_v1[f"{server.slug}____getWidget"].api_operation_id

    # Grant + binding on deleteWidget survive version switch/rollback.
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
    db_session.add(ToolPermission(tool_id=delete_tool_id, role_id=role.id))
    db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=delete_tool_id, order=0))
    await db_session.flush()

    version_service = ApiIntegrationVersionService()
    from tests.services._api_integration_helpers import make_spec_v2

    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    assert save.changed is True
    v2 = save.version
    # New version is non-active and does not touch live tools.
    assert v2.status == ApiVersionStatus.draft
    assert server.status == McpServerStatus.active
    assert (await get_profile(db_session, server)).active_version_id == v1.id
    assert all(
        t.is_active
        for t in await get_tools(db_session, server.id)
        if t.name in tools_v1
    )

    # Activate v2: same tool ids/names; getWidget repointed to v2 op; absent
    # deleteWidget hidden with link cleared; added listWidgets not selected.
    await version_service.activate_version(db_session, server, v2.id)
    tools_v2 = {t.name: t for t in await get_tools(db_session, server.id)}
    assert tools_v2[f"{server.slug}____getWidget"].id == get_tool_id
    assert tools_v2[f"{server.slug}____deleteWidget"].id == delete_tool_id
    assert tools_v2[f"{server.slug}____deleteWidget"].is_active is False
    assert tools_v2[f"{server.slug}____deleteWidget"].api_operation_id is None
    get_v2_op = await get_operation(db_session, v2.id, "getWidget")
    assert tools_v2[f"{server.slug}____getWidget"].api_operation_id == get_v2_op.id
    assert tools_v2[f"{server.slug}____getWidget"].api_operation_id != get_v1_op_id
    assert tools_v2[f"{server.slug}____getWidget"].description == "Fetch one widget by id (v2)."
    assert f"{server.slug}____listWidgets" in tools_v2
    assert tools_v2[f"{server.slug}____listWidgets"].is_active is False
    # Stable row count: one row per operation identity across all versions.
    assert len(tools_v2) == 4

    # Rollback to v1: deleteWidget restored (same row, same grant/binding).
    await version_service.activate_version(db_session, server, v1.id)
    tools_rollback = {t.name: t for t in await get_tools(db_session, server.id)}
    assert tools_rollback[f"{server.slug}____deleteWidget"].is_active is True
    assert tools_rollback[f"{server.slug}____deleteWidget"].id == delete_tool_id
    assert tools_rollback[f"{server.slug}____deleteWidget"].api_operation_id is not None
    assert tools_rollback[f"{server.slug}____listWidgets"].is_active is False
    assert tools_rollback[f"{server.slug}____getWidget"].api_operation_id == get_v1_op_id
    assert len(tools_rollback) == 4
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == delete_tool_id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == delete_tool_id)
    )).scalar_one_or_none() is not None


@pytest.mark.asyncio
async def test_base_url_display_mirror_updates_on_activation_and_rollback(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    v1, _ = await _activate_all(db_session, tenant.id, server)
    assert server.base_url == "https://api.widgets.test/v1"

    from tests.services._api_integration_helpers import make_spec_v2

    v2_spec = make_spec_v2()
    v2_spec["servers"] = [{"url": "https://v2.widgets.test/api"}]
    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(db_session, server, v2_spec)
    await version_service.activate_version(db_session, server, save.version.id)
    assert server.base_url == "https://v2.widgets.test/api"

    await version_service.activate_version(db_session, server, v1.id)
    assert server.base_url == "https://api.widgets.test/v1"


# ── Delete cleanup & slug reuse ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_delete_removes_profile_versions_operations_tools_sessions_and_frees_slug(
    db_session,
):
    tenant = await make_tenant(db_session)
    slug = unique_slug("reuse")
    server = await setup_integration(db_session, tenant.id, slug=slug)
    version, session = await _activate_all(db_session, tenant.id, server)
    tools = await get_tools(db_session, server.id)
    assert tools

    skill = Skill(
        id=uuid.uuid4(), tenant_id=tenant.id, name=f"del-skill-{uuid.uuid4().hex[:8]}",
        description="d", instructions="i", is_active=True,
    )
    db_session.add(skill)
    await db_session.flush()
    db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=tools[0].id, order=0))
    await db_session.flush()
    server_id = server.id
    profile_id = (await get_profile(db_session, server)).id

    service = ApiIntegrationService()
    await service.delete_integration(db_session, tenant.id, server_id)

    assert await db_session.get(McpServer, server_id) is None
    assert await db_session.get(ApiIntegrationProfile, profile_id) is None
    assert (await db_session.execute(
        select(ApiIntegrationVersion).where(
            ApiIntegrationVersion.profile_id == profile_id
        )
    )).scalars().all() == []
    assert await db_session.get(McpSession, session.id) is None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.skill_id == skill.id)
    )).scalars().all() == []

    # Slug is immediately reusable by a new integration.
    recreated = await setup_integration(db_session, tenant.id, slug=slug)
    assert recreated.slug == slug
    assert recreated.id != server_id


# ── Wizard stage derivation & editability ────────────────────────────────────


@pytest.mark.asyncio
async def test_derived_wizard_stage_reflects_persisted_progress(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id, import_spec=False)
    detail = serialize_integration_detail(server)
    assert detail["wizard_stage"] == "import"

    server = await setup_integration(db_session, tenant.id)
    detail = serialize_integration_detail(server)
    assert detail["wizard_stage"] == "curation"

    version = (await get_versions(db_session, server))[0]
    await OperationExposureService().set_exposure(
        db_session, server, version.id, "getWidget", is_selected=True
    )
    server = await ApiIntegrationService().require_integration(
        db_session, tenant.id, server.id
    )
    assert serialize_integration_detail(server)["wizard_stage"] == "session"

    await create_session(db_session, server, name="default", auth_type="none")
    server = await ApiIntegrationService().require_integration(
        db_session, tenant.id, server.id
    )
    assert serialize_integration_detail(server)["wizard_stage"] == "review"


@pytest.mark.asyncio
async def test_version_editability_rules(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    v1, _ = await _activate_all(db_session, tenant.id, server)
    profile = await get_profile(db_session, server)

    from tests.services._api_integration_helpers import make_spec_v2

    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(db_session, server, make_spec_v2())
    v2 = save.version
    versions = await get_versions(db_session, server)
    assert is_version_editable(profile, v1, versions) is True  # active
    assert is_version_editable(profile, v2, versions) is True  # latest draft

    # Activating v2 makes v1 inactive (view-only) and v2 active.
    await version_service.activate_version(db_session, server, v2.id)
    versions = await get_versions(db_session, server)
    profile = await get_profile(db_session, server)
    assert is_version_editable(profile, v1, versions) is False
    assert is_version_editable(profile, v2, versions) is True
