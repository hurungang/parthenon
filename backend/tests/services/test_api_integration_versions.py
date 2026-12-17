"""Service/DB tests for the version lifecycle (Tasks 5.4 & 5.5).

Covers initial version 1, changed-only comparison against the active version
by stable identity, copy-forward defaults, save-only-when-changed, invalid/no-
change paths, monotonic numbering, activation/decline/rollback, traceability,
shared sessions, base-url authority/mirror, tenant-wide tool-name collision
blocking and draft discard rules.
"""
from __future__ import annotations

import copy
import uuid

import pytest
from sqlalchemy import select

from app.db.models.api_integration import (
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
    McpTool,
    ToolPermission,
)
from app.db.models.skills import Skill, SkillToolBinding
from app.services.api_integration.exposure import OperationExposureService
from app.services.api_integration.projector import (
    ActivationPrerequisiteError,
    effective_description,
)
from app.services.api_integration.service import ApiIntegrationService
from app.services.api_integration.versions import (
    ApiIntegrationVersionService,
    VersionConflictError,
    VersionValidationError,
)
from tests.services._api_integration_helpers import (
    SPEC_JSON,
    create_session,
    get_operation,
    get_operations,
    get_profile,
    get_tools,
    get_versions,
    make_spec_no_operation_id,
    make_spec_v2,
    make_tenant,
    prepare_activatable,
    setup_integration,
    spec_copy,
)


async def _active_v1_with_curation(
    db, *, created_by=None, selected=("getWidget", "createWidget")
):
    tenant = await make_tenant(db)
    server = await setup_integration(db, tenant.id, created_by_id=created_by)
    version = (await get_versions(db, server))[0]
    # Expose the chosen subset (default getWidget + createWidget); curate getWidget.
    for op in await get_operations(db, version.id):
        if op.operation_key in selected:
            op.is_selected = True
        if op.operation_key == "getWidget":
            op.curated_description = "Curated get widget"
    await db.flush()
    await create_session(db, server, name="default", auth_type="none")
    await ApiIntegrationService().activate_integration(db, tenant.id, server.id)
    return tenant, server, version


# ── Initial version ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_initial_import_creates_version_1_draft_full_catalogue(db_session):
    tenant = await make_tenant(db_session)
    creator = uuid.uuid4()
    server = await setup_integration(
        db_session, tenant.id, created_by_id=creator, source_format="json"
    )
    versions = await get_versions(db_session, server)
    assert len(versions) == 1
    v1 = versions[0]
    assert v1.version_number == 1
    assert v1.status == ApiVersionStatus.draft
    assert v1.base_version_id is None
    assert v1.change_summary is None
    assert v1.created_by_id == creator
    assert v1.created_at is not None
    assert v1.activated_by_id is None
    assert v1.activated_at is None
    assert v1.base_url == "https://api.widgets.test/v1"
    assert v1.spec_title == "Widget API"
    assert v1.parse_status == ApiSpecParseStatus.valid
    assert v1.parse_errors == []
    ops = await get_operations(db_session, v1.id)
    assert len(ops) == 3
    assert all(not op.is_selected for op in ops)
    profile = await get_profile(db_session, server)
    assert profile.active_version_id is None


@pytest.mark.asyncio
async def test_second_initial_import_rejected(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id)
    service = ApiIntegrationService()
    with pytest.raises(VersionConflictError) as info:
        await service.import_initial_spec(
            db_session, tenant.id, server.id, content=copy.deepcopy(SPEC_JSON)
        )
    assert info.value.code == "initial_import_not_allowed"
    assert len(await get_versions(db_session, server)) == 1


@pytest.mark.asyncio
async def test_invalid_initial_import_creates_no_version(db_session):
    tenant = await make_tenant(db_session)
    server = await setup_integration(db_session, tenant.id, import_spec=False)
    service = ApiIntegrationService()
    with pytest.raises(VersionValidationError) as info:
        await service.import_initial_spec(
            db_session, tenant.id, server.id,
            content='{"swagger": "2.0", "info": {}, "paths": {}}',
        )
    assert info.value.code == "invalid_specification"
    assert await get_versions(db_session, server) == []


# ── Compare: changed-only and stable identity ────────────────────────────────


@pytest.mark.asyncio
async def test_compare_returns_changed_only_against_active_version(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()

    result = await service.compare_version(
        db_session, tenant.id, server.id, content=make_spec_v2()
    )

    assert result["base_version_id"] == str(v1.id)
    assert result["base_version_number"] == 1
    assert result["counts"]["added"] == 1
    assert result["counts"]["removed"] == 1
    assert result["counts"]["modified"] == 1
    assert result["counts"]["unchanged"] == 1
    assert result["counts"]["changed"] == 3
    assert result["counts"]["total_candidate"] == 3
    assert result["counts"]["total_base"] == 3

    changed = {op["operation_key"]: op for op in result["changed_operations"]}
    assert set(changed) == {"getWidget", "deleteWidget", "listWidgets"}
    # Unchanged createWidget is excluded from the concise changed list.
    assert "createWidget" not in changed
    assert changed["getWidget"]["change_type"] == "modified"
    assert set(changed["getWidget"]["changes"]) == {
        "parameters",
        "API description",
    }
    assert changed["getWidget"]["tool_name"] == f"{server.slug}____getWidget"
    assert changed["listWidgets"]["change_type"] == "added"
    assert changed["listWidgets"]["changes"] == []
    assert changed["deleteWidget"]["change_type"] == "removed"

    # No version created by compare; active catalogue/tools untouched.
    assert len(await get_versions(db_session, server)) == 1
    assert (await get_profile(db_session, server)).active_version_id == v1.id
    assert v1.status == ApiVersionStatus.active

    # Candidate catalogue copy-forward defaults.
    catalogue = {entry["operation_key"]: entry for entry in result["candidate_catalogue"]}
    assert catalogue["getWidget"]["is_selected"] is True
    assert catalogue["getWidget"]["curated_description"] == "Curated get widget"
    assert catalogue["getWidget"]["effective_description"] == "Curated get widget"
    assert catalogue["getWidget"]["change_type"] == "modified"
    assert catalogue["createWidget"]["is_selected"] is True
    assert catalogue["createWidget"]["change_type"] == "unchanged"
    assert catalogue["listWidgets"]["is_selected"] is False
    assert catalogue["listWidgets"]["curated_description"] is None
    assert catalogue["listWidgets"]["change_type"] == "added"


@pytest.mark.asyncio
async def test_compare_stable_identity_operation_id_path_change_is_modified(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    candidate = spec_copy()
    # Same operationId, path moved -> modified (path fact), tool name unchanged.
    moved = candidate["paths"].pop("/widgets/{widget_id}")
    candidate["paths"]["/widgets/{widget_id}/detail"] = moved
    service = ApiIntegrationService()
    result = await service.compare_version(
        db_session, tenant.id, server.id, content=candidate
    )
    changed = {op["operation_key"]: op for op in result["changed_operations"]}
    assert changed["getWidget"]["change_type"] == "modified"
    assert "path" in changed["getWidget"]["changes"]
    assert changed["getWidget"]["tool_name"] == f"{server.slug}____getWidget"
    # Tool name derived from stable identity does not change.
    catalogue = {e["operation_key"]: e for e in result["candidate_catalogue"]}
    assert catalogue["getWidget"]["tool_name"] == f"{server.slug}____getWidget"


@pytest.mark.asyncio
async def test_compare_method_path_change_without_operation_id_is_new_identity(db_session):
    tenant = await make_tenant(db_session)
    base_spec = make_spec_no_operation_id()
    server = await setup_integration(db_session, tenant.id, spec=base_spec)
    await prepare_activatable(db_session, tenant.id, server)
    await ApiIntegrationService().activate_integration(db_session, tenant.id, server.id)

    candidate = copy.deepcopy(base_spec)
    # POST without operationId derives a different identity key.
    candidate["paths"]["/things/{thing_id}"] = {
        "post": candidate["paths"]["/things/{thing_id}"].pop("get")
    }
    service = ApiIntegrationService()
    result = await service.compare_version(
        db_session, tenant.id, server.id, content=candidate
    )
    changed = {op["operation_key"]: op for op in result["changed_operations"]}
    assert "get_things_thing_id" in changed
    assert changed["get_things_thing_id"]["change_type"] == "removed"
    assert "post_things_thing_id" in changed
    assert changed["post_things_thing_id"]["change_type"] == "added"
    assert result["counts"]["unchanged"] == 0
    assert changed["post_things_thing_id"]["tool_name"] == (
        f"{server.slug}____post_things_thing_id"
    )


@pytest.mark.asyncio
async def test_compare_renamed_operation_id_is_removed_and_added(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    candidate = spec_copy()
    candidate["paths"]["/widgets/{widget_id}"]["get"]["operationId"] = "fetchWidget"
    service = ApiIntegrationService()
    result = await service.compare_version(
        db_session, tenant.id, server.id, content=candidate
    )
    changed = {op["operation_key"]: op for op in result["changed_operations"]}
    assert changed["getWidget"]["change_type"] == "removed"
    assert changed["fetchWidget"]["change_type"] == "added"
    assert changed["fetchWidget"]["tool_name"] == f"{server.slug}____fetchWidget"


@pytest.mark.asyncio
async def test_compare_identifier_presence_change_is_new_identity(db_session):
    tenant = await make_tenant(db_session)
    base_spec = make_spec_no_operation_id()
    server = await setup_integration(db_session, tenant.id, spec=base_spec)
    await prepare_activatable(db_session, tenant.id, server)
    await ApiIntegrationService().activate_integration(db_session, tenant.id, server.id)
    candidate = copy.deepcopy(base_spec)
    candidate["paths"]["/things/{thing_id}"]["get"]["operationId"] = "getThing"
    result = await ApiIntegrationService().compare_version(
        db_session, tenant.id, server.id, content=candidate
    )
    changed = {op["operation_key"]: op for op in result["changed_operations"]}
    assert changed["get_things_thing_id"]["change_type"] == "removed"
    assert changed["getThing"]["change_type"] == "added"


@pytest.mark.asyncio
async def test_compare_invalid_candidate_creates_nothing_and_leaves_active(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    before_tools = [(t.id, t.is_active) for t in await get_tools(db_session, server.id)]
    service = ApiIntegrationService()
    with pytest.raises(VersionValidationError) as info:
        await service.compare_version(
            db_session, tenant.id, server.id,
            content='{"swagger":"2.0","info":{},"paths":{}}',
        )
    assert info.value.code == "invalid_specification"
    assert len(await get_versions(db_session, server)) == 1
    assert [(t.id, t.is_active) for t in await get_tools(db_session, server.id)] == before_tools
    assert (await get_profile(db_session, server)).active_version_id == v1.id


# ── Save upgrade: changed-only, copy-forward, monotonic numbering ────────────


@pytest.mark.asyncio
async def test_save_creates_non_active_draft_only_when_changed(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    creator = uuid.uuid4()
    service = ApiIntegrationService()
    tools_before = [(t.id, t.is_active, t.api_operation_id) for t in await get_tools(db_session, server.id)]

    result = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2(),
        created_by_id=creator,
    )
    assert result["changed"] is True
    assert result["message"] == "Version saved."
    assert result["base_version_id"] == str(v1.id)
    assert result["version"]["version_number"] == 2
    assert result["version"]["status"] == "draft"
    assert result["version"]["is_active"] is False
    assert result["version"]["created_by_id"] == creator
    assert result["change_summary"]["counts"]["added"] == 1
    assert result["change_summary"]["counts"]["removed"] == 1
    assert result["change_summary"]["counts"]["modified"] == 1
    assert result["change_summary"]["added"] == ["listWidgets"]
    assert result["change_summary"]["removed"] == ["deleteWidget"]
    assert result["change_summary"]["modified"] == ["getWidget"]

    versions = await get_versions(db_session, server)
    assert len(versions) == 2
    v2 = next(v for v in versions if v.version_number == 2)
    assert v2.base_version_id == v1.id
    assert v2.change_summary is not None
    assert v2.status == ApiVersionStatus.draft
    assert v2.created_by_id == creator
    assert v2.activated_at is None

    # Copy-forward: matching ops keep selection/curation; added unexposed.
    v2_ops = {o.operation_key: o for o in await get_operations(db_session, v2.id)}
    assert v2_ops["getWidget"].is_selected is True
    assert v2_ops["getWidget"].curated_description == "Curated get widget"
    assert v2_ops["getWidget"].api_description == "Fetch one widget by id (v2)."
    assert v2_ops["createWidget"].is_selected is True
    assert v2_ops["listWidgets"].is_selected is False
    assert v2_ops["listWidgets"].curated_description is None
    assert "deleteWidget" not in v2_ops

    # Active version, tools and pointer untouched.
    assert v1.status == ApiVersionStatus.active
    assert (await get_profile(db_session, server)).active_version_id == v1.id
    assert [(t.id, t.is_active, t.api_operation_id) for t in await get_tools(db_session, server.id)] == tools_before


@pytest.mark.asyncio
async def test_candidate_curation_can_edit_modified_description_and_added_exposure(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    result = await service.save_version(
        db_session, tenant.id, server.id,
        content=make_spec_v2(),
        curation_updates=[
            {
                "operation_key": "getWidget",
                "curated_description": "Edited in candidate",
            },
            {"operation_key": "listWidgets", "is_selected": True},
        ],
    )
    assert result["changed"] is True
    v2 = next(
        v for v in await get_versions(db_session, server) if v.version_number == 2
    )
    ops = {o.operation_key: o for o in await get_operations(db_session, v2.id)}
    assert ops["getWidget"].curated_description == "Edited in candidate"
    assert ops["listWidgets"].is_selected is True
    # Curation-only changes are tracked for matching operations in
    # change_summary; added operations are already reported as added.
    assert {c["operation_key"] for c in result["change_summary"]["curation_changes"]} == {
        "getWidget",
    }
    assert "listWidgets" in result["change_summary"]["added"]


@pytest.mark.asyncio
async def test_save_identical_spec_and_curation_returns_no_changes(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    result = await service.save_version(
        db_session, tenant.id, server.id, content=copy.deepcopy(SPEC_JSON)
    )
    assert result["changed"] is False
    assert result["message"] == "No changes"
    assert result["version"] is None
    assert result["change_summary"]["counts"]["added"] == 0
    assert result["change_summary"]["counts"]["removed"] == 0
    assert result["change_summary"]["counts"]["modified"] == 0
    assert len(await get_versions(db_session, server)) == 1


@pytest.mark.asyncio
async def test_save_creates_version_when_only_candidate_curation_changed(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    result = await service.save_version(
        db_session, tenant.id, server.id,
        content=copy.deepcopy(SPEC_JSON),
        curation_updates=[
            {"operation_key": "deleteWidget", "is_selected": True},
            {"operation_key": "getWidget", "curated_description": "New curated"},
        ],
    )
    assert result["changed"] is True
    assert result["counts"]["added"] == 0
    assert result["counts"]["removed"] == 0
    assert result["counts"]["modified"] == 0
    v2 = next(
        v for v in await get_versions(db_session, server) if v.version_number == 2
    )
    assert v2.base_version_id == v1.id
    ops = {o.operation_key: o for o in await get_operations(db_session, v2.id)}
    assert ops["deleteWidget"].is_selected is True
    assert ops["getWidget"].curated_description == "New curated"
    curation_changes = {
        c["operation_key"]: c["changes"]
        for c in result["change_summary"]["curation_changes"]
    }
    assert "exposure" in curation_changes["deleteWidget"]
    assert "curated description" in curation_changes["getWidget"]


@pytest.mark.asyncio
async def test_save_invalid_spec_creates_nothing_and_preserves_active(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    with pytest.raises(VersionValidationError) as info:
        await service.save_version(
            db_session, tenant.id, server.id,
            content='{"openapi":"4.0.0","info":{},"paths":{}}',
        )
    assert info.value.status_code == 422
    assert len(await get_versions(db_session, server)) == 1
    assert (await get_profile(db_session, server)).active_version_id == v1.id


@pytest.mark.asyncio
async def test_version_numbers_are_monotonic(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    spec2 = make_spec_v2()
    r2 = await service.save_version(db_session, tenant.id, server.id, content=spec2)
    assert r2["version"]["version_number"] == 2

    # Another change relative to the active version still gets number 3.
    spec3 = copy.deepcopy(spec2)
    spec3["info"]["version"] = "3.0.0"
    spec3["paths"]["/widgets"]["get"]["description"] = "List widgets (v3)."
    r3 = await service.save_version(db_session, tenant.id, server.id, content=spec3)
    assert r3["changed"] is True
    assert r3["version"]["version_number"] == 3
    versions = await get_versions(db_session, server)
    assert [v.version_number for v in versions] == [1, 2, 3]
    assert all(v.base_version_id == v1.id for v in versions if v.version_number > 1)


# ── Activation / decline / rollback / traceability ───────────────────────────


@pytest.mark.asyncio
async def test_decline_activation_keeps_current_active_version_serving(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    before_tools = {
        t.name: (t.id, t.is_active, t.api_operation_id)
        for t in await get_tools(db_session, server.id)
    }
    service = ApiIntegrationService()
    save = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2()
    )
    # Declining = simply not activating the saved draft.
    versions = await get_versions(db_session, server)
    v2 = next(v for v in versions if v.version_number == 2)
    assert v2.status == ApiVersionStatus.draft
    assert v1.status == ApiVersionStatus.active
    assert (await get_profile(db_session, server)).active_version_id == v1.id
    assert {
        t.name: (t.id, t.is_active, t.api_operation_id)
        for t in await get_tools(db_session, server.id)
    } == before_tools


@pytest.mark.asyncio
async def test_explicit_activation_demotes_prevents_two_active_and_records_traceability(
    db_session,
):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    creator = uuid.uuid4()
    activator = uuid.uuid4()
    service = ApiIntegrationService()
    save = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2(),
        created_by_id=creator,
    )
    versions = await get_versions(db_session, server)
    v2 = next(v for v in versions if v.version_number == 2)
    v1_activated_at = v1.activated_at
    assert v1_activated_at is not None

    result = await service.activate_version(
        db_session, tenant.id, server.id, v2.id, activated_by_id=activator
    )
    assert result["active_version_id"] == v2.id
    assert result["active_version_number"] == 2
    assert result["activated_version"]["status"] == "active"
    assert result["activated_version"]["activated_by_id"] == activator
    assert result["activated_version"]["activated_at"] is not None
    assert result["activated_version"]["created_by_id"] == creator
    assert result["demoted_version"]["id"] == v1.id
    assert result["demoted_version"]["status"] == "inactive"
    assert result["integration_status"] == "active"

    refreshed = {v.id: v for v in await get_versions(db_session, server)}
    assert refreshed[v2.id].status == ApiVersionStatus.active
    assert refreshed[v2.id].activated_by_id == activator
    assert refreshed[v2.id].activated_at is not None
    assert refreshed[v1.id].status == ApiVersionStatus.inactive
    # Prior activation traceability retained for audit.
    assert refreshed[v1.id].activated_at == v1_activated_at
    assert sum(
        1 for v in refreshed.values() if v.status == ApiVersionStatus.active
    ) == 1
    assert (await get_profile(db_session, server)).active_version_id == v2.id


@pytest.mark.asyncio
async def test_rollback_restores_visibility_bindings_grants_and_updates_mirror(db_session):
    tenant, server, v1 = await _active_v1_with_curation(
        db_session, selected=("getWidget", "createWidget", "deleteWidget")
    )
    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    v2 = save.version
    # Bind + grant deleteWidget from v1.
    tools_v1 = {t.name: t for t in await get_tools(db_session, server.id)}
    delete_tool = tools_v1[f"{server.slug}____deleteWidget"]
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

    sessions_before = [
        (s.id, s.name, s.auth_type, s.is_default, s.is_active, s.encrypted_credentials)
        for s in (await db_session.execute(
            select(McpSession).where(McpSession.server_id == server.id)
        )).scalars().all()
    ]

    await version_service.activate_version(db_session, server, v2.id)
    active_names_v2 = {
        t.name for t in await get_tools(db_session, server.id) if t.is_active
    }
    assert f"{server.slug}____deleteWidget" not in active_names_v2
    assert f"{server.slug}____listWidgets" not in active_names_v2
    assert server.base_url == "https://api.widgets.test/v1"

    # Simulate a newer base_url on the version and rollback.
    v2.base_url = "https://v2.widgets.test/api"
    await db_session.flush()
    server.base_url = "https://mirror.invalid"
    await db_session.flush()
    result = await version_service.activate_version(db_session, server, v1.id)
    assert result["version"].id == v1.id
    assert result["demoted_version"].id == v2.id
    assert server.base_url == "https://api.widgets.test/v1"  # mirror updated
    # Executor authority is the version snapshot, never the manual mirror.
    assert (await get_profile(db_session, server)).active_version_id == v1.id

    active_names_v1 = {
        t.name for t in await get_tools(db_session, server.id) if t.is_active
    }
    assert f"{server.slug}____deleteWidget" in active_names_v1
    assert f"{server.slug}____listWidgets" not in active_names_v1
    assert (await db_session.execute(
        select(ToolPermission).where(ToolPermission.tool_id == delete_tool.id)
    )).scalar_one_or_none() is not None
    assert (await db_session.execute(
        select(SkillToolBinding).where(SkillToolBinding.tool_id == delete_tool.id)
    )).scalar_one_or_none() is not None

    sessions_after = [
        (s.id, s.name, s.auth_type, s.is_default, s.is_active, s.encrypted_credentials)
        for s in (await db_session.execute(
            select(McpSession).where(McpSession.server_id == server.id)
        )).scalars().all()
    ]
    assert sessions_after == sessions_before


@pytest.mark.asyncio
async def test_shared_sessions_unchanged_by_save_activate_rollback(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    # Add a second default after clearing first default via session service.
    from app.services.api_integration.sessions import ApiSessionService

    sessions = ApiSessionService()
    second = await create_session(
        db_session, server, name="alt", auth_type="bearer_token",
        credentials={"token": "alt-token"}, is_default=True,
    )
    rows = (await db_session.execute(
        select(McpSession).where(McpSession.server_id == server.id).order_by(McpSession.name)
    )).scalars().all()
    assert len(rows) == 2
    assert [s.name for s in rows if s.is_default] == ["alt"]
    before = [
        (s.id, s.name, s.auth_type, s.is_default, s.is_active, s.encrypted_credentials)
        for s in rows
    ]

    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    await version_service.activate_version(db_session, server, save.version.id)
    await version_service.activate_version(db_session, server, v1.id)

    rows_after = (await db_session.execute(
        select(McpSession).where(McpSession.server_id == server.id).order_by(McpSession.name)
    )).scalars().all()
    after = [
        (s.id, s.name, s.auth_type, s.is_default, s.is_active, s.encrypted_credentials)
        for s in rows_after
    ]
    assert after == before
    assert second.id in {s.id for s in rows_after}


# ── Collision blocking ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_tenant_wide_tool_name_collision_blocks_save_without_overwrite(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    # Another MCP server in the same tenant owns a colliding tool name.
    colliding_name = f"{server.slug}____listWidgets"
    other_server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name="Other MCP",
        slug=f"other-{uuid.uuid4().hex[:6]}",
        kind=McpServerKind.mcp,
        base_url="https://other.test",
        status=McpServerStatus.active,
    )
    db_session.add(other_server)
    await db_session.flush()
    other_tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        server_id=other_server.id,
        name=colliding_name,
        original_name="listWidgets",
        description="existing tool",
        input_schema={"type": "object"},
        is_active=True,
    )
    db_session.add(other_tool)
    await db_session.flush()

    service = ApiIntegrationService()
    with pytest.raises(VersionConflictError) as info:
        await service.save_version(
            db_session, tenant.id, server.id, content=make_spec_v2()
        )
    assert info.value.code == "tool_name_collision"
    problems = info.value.errors
    assert any(p.get("tool_name") == colliding_name for p in problems)
    assert "already exists" in " ".join(p.get("problem", "") for p in problems)
    assert len(await get_versions(db_session, server)) == 1
    # Existing row is not overwritten/duplicated.
    stored = await db_session.get(McpTool, other_tool.id)
    assert stored.description == "existing tool"
    assert stored.server_id == other_server.id


@pytest.mark.asyncio
async def test_tool_name_collision_blocks_activation_and_keeps_previous_active(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    version_service = ApiIntegrationVersionService()
    save = await version_service.save_upgrade_version(
        db_session, server, make_spec_v2()
    )
    v2 = save.version

    colliding_name = f"{server.slug}____listWidgets"
    other_server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name="Other MCP 2",
        slug=f"other2-{uuid.uuid4().hex[:6]}",
        kind=McpServerKind.mcp,
        base_url="https://other.test",
        status=McpServerStatus.active,
    )
    db_session.add(other_server)
    await db_session.flush()
    db_session.add(McpTool(
        id=uuid.uuid4(), tenant_id=tenant.id, server_id=other_server.id,
        name=colliding_name, original_name="listWidgets",
        description="existing", input_schema={"type": "object"}, is_active=True,
    ))
    await db_session.flush()

    with pytest.raises(ActivationPrerequisiteError) as info:
        await version_service.activate_version(db_session, server, v2.id)
    assert "tool_name_collision" in {p["code"] for p in info.value.errors}
    assert v1.status == ApiVersionStatus.active
    assert v2.status == ApiVersionStatus.draft
    assert (await get_profile(db_session, server)).active_version_id == v1.id


@pytest.mark.asyncio
async def test_cross_identity_same_tool_name_within_integration_blocked(db_session):
    """A different operation identity deriving an existing stable tool name is
    rejected (no in-place rename/alias of a retained tool row)."""
    tenant = await make_tenant(db_session)
    # Base operationId "a b" -> tool slug____a_b (sanitised) and key "a b".
    base_spec = {
        "openapi": "3.0.3",
        "info": {"title": "Alias", "version": "1"},
        "servers": [{"url": "https://alias.test"}],
        "paths": {
            "/a": {
                "get": {
                    "operationId": "a b",
                    "description": "First op",
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    server = await setup_integration(db_session, tenant.id, spec=base_spec)
    v1 = (await get_versions(db_session, server))[0]
    await prepare_activatable(db_session, tenant.id, server)
    await ApiIntegrationService().activate_integration(db_session, tenant.id, server.id)

    # Candidate uses a different operationId whose sanitised tool segment is
    # also a_b -> same tool_name, different identity.
    candidate = copy.deepcopy(base_spec)
    candidate["paths"]["/a"]["get"]["operationId"] = "a?b"
    service = ApiIntegrationService()
    with pytest.raises(VersionConflictError) as info:
        await service.save_version(
            db_session, tenant.id, server.id, content=candidate
        )
    assert info.value.code == "tool_name_collision"
    assert len(await get_versions(db_session, server)) == 1


# ── Discard rules ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_discard_draft_and_reject_active_or_inactive(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    # Active version cannot be discarded.
    with pytest.raises(VersionConflictError) as info:
        await service.discard_version(db_session, tenant.id, server.id, v1.id)
    assert info.value.code == "active_version_cannot_be_discarded"

    save = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2()
    )
    v2_id = save["version"]["id"]
    discard = await service.discard_version(
        db_session, tenant.id, server.id, v2_id
    )
    assert discard["version_number"] == 2
    assert [v.version_number for v in await get_versions(db_session, server)] == [1]

    # Save a new draft, activate it, then try to discard the now-inactive v1
    # and the active version itself.
    save2 = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2()
    )
    v_new = next(
        v for v in await get_versions(db_session, server) if v.version_number == 2
    )
    await service.activate_version(db_session, tenant.id, server.id, v_new.id)
    with pytest.raises(VersionConflictError) as info2:
        await service.discard_version(db_session, tenant.id, server.id, v1.id)
    assert info2.value.code == "version_not_discardable"
    with pytest.raises(VersionConflictError) as info3:
        await service.discard_version(db_session, tenant.id, server.id, v_new.id)
    assert info3.value.code == "active_version_cannot_be_discarded"


@pytest.mark.asyncio
async def test_view_only_inactive_version_update_rejected_via_version_service(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    save = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2()
    )
    v2_id = save["version"]["id"]
    await service.activate_version(db_session, tenant.id, server.id, v2_id)
    with pytest.raises(VersionConflictError) as info:
        await service.update_version_operations(
            db_session, tenant.id, server.id, v1.id,
            [{"operation_key": "deleteWidget", "is_selected": False}],
        )
    assert info.value.code == "version_not_editable"


@pytest.mark.asyncio
async def test_traceability_listing_ordered_with_status_and_counts(db_session):
    tenant, server, v1 = await _active_v1_with_curation(db_session)
    service = ApiIntegrationService()
    creator = uuid.uuid4()
    activator = uuid.uuid4()
    save = await service.save_version(
        db_session, tenant.id, server.id, content=make_spec_v2(),
        created_by_id=creator,
    )
    v2_id = save["version"]["id"]
    await service.activate_version(
        db_session, tenant.id, server.id, v2_id, activated_by_id=activator
    )
    versions = await service.list_versions(db_session, tenant.id, server.id)
    assert [v["version_number"] for v in versions] == [2, 1]
    assert versions[0]["status"] == "active"
    assert versions[0]["is_active"] is True
    assert versions[0]["created_by_id"] == creator
    assert versions[0]["activated_by_id"] == activator
    assert versions[0]["activated_at"] is not None
    assert versions[0]["base_version_id"] == v1.id
    assert versions[0]["catalogue_count"] == 3
    assert versions[0]["exposed_count"] == 2  # getWidget + createWidget carried
    assert versions[1]["status"] == "inactive"
    assert versions[1]["is_active"] is False
    assert versions[1]["activated_at"] is not None
    assert versions[1]["catalogue_count"] == 3
    assert versions[1]["exposed_count"] == 2
    assert versions[1]["editable"] is False

def test_effective_description_falls_back_to_summary():
    from types import SimpleNamespace

    assert effective_description(
        SimpleNamespace(curated_description=None, api_description=None, summary="List widgets")
    ) == "List widgets"
    assert effective_description(
        SimpleNamespace(curated_description="Curated", api_description="API", summary="Sum")
    ) == "Curated"
