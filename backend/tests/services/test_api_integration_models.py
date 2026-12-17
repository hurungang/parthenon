"""Real-PostgreSQL model constraint & cascade tests (Task 5.1 / S3–S5, S119).

Runs against the migrated ``parthenon_test`` database and proves data-model
constraints take effect (duplicate keys/numbers/names/links, FK validation,
cascade behaviour, optional unique projection link) plus the service-level
singleton invariants (one active version matching the pointer, one default
session per server).
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiOperationSyncStatus,
    ApiSpecParseStatus,
    ApiSpecSourceFormat,
    ApiVersionStatus,
    HttpMethod,
)
from app.db.models.mcp_hub import (
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.db.models.tenant import Tenant

TEST_DB_URL = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"


def _db_url() -> str:
    return os.environ.get("PARTHENON_API_INTEGRATION_MODEL_DB_URL", TEST_DB_URL)


@pytest_asyncio.fixture
async def db():
    try:
        engine = create_async_engine(_db_url())
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session
        await session.rollback()
    await engine.dispose()


async def _tenant(db: AsyncSession) -> Tenant:
    suffix = uuid.uuid4().hex[:10]
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Model Tenant {suffix}",
        slug=f"model-{suffix}",
        is_system_tenant=False,
    )
    db.add(tenant)
    await db.flush()
    return tenant


async def _server(db: AsyncSession, tenant: Tenant, *, kind=McpServerKind.api) -> McpServer:
    suffix = uuid.uuid4().hex[:10]
    server = McpServer(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name=f"Server {suffix}",
        slug=f"srv-{suffix}",
        kind=kind,
        base_url="https://api.model.test",
        status=McpServerStatus.draft if kind == McpServerKind.api else McpServerStatus.active,
    )
    db.add(server)
    await db.flush()
    return server


async def _profile(db: AsyncSession, server: McpServer) -> ApiIntegrationProfile:
    profile = ApiIntegrationProfile(id=uuid.uuid4(), tool_server_id=server.id)
    db.add(profile)
    await db.flush()
    return profile


async def _version(
    db: AsyncSession,
    profile: ApiIntegrationProfile,
    *,
    number: int = 1,
    status: ApiVersionStatus = ApiVersionStatus.draft,
) -> ApiIntegrationVersion:
    version = ApiIntegrationVersion(
        id=uuid.uuid4(),
        profile_id=profile.id,
        version_number=number,
        status=status,
        source_format=ApiSpecSourceFormat.json,
        spec_title="Spec",
        spec_version="3.0.3",
        base_url="https://api.model.test",
        source_document={},
        content_hash=uuid.uuid4().hex,
        parse_status=ApiSpecParseStatus.valid,
        parse_errors=[],
        warnings=[],
    )
    db.add(version)
    await db.flush()
    return version


async def _operation(
    db: AsyncSession,
    version: ApiIntegrationVersion,
    *,
    key: str = "getThing",
    tool_name: str | None = None,
) -> ApiOperation:
    op = ApiOperation(
        id=uuid.uuid4(),
        api_integration_version_id=version.id,
        operation_key=key,
        method=HttpMethod.get,
        path="/things",
        input_schema={},
        tool_name=tool_name or f"slug____{key}",
    )
    db.add(op)
    await db.flush()
    return op


# ── Declared metadata sanity ─────────────────────────────────────────────────


def test_model_defaults_and_enums():
    assert ApiIntegrationVersion.__table__.c.status.default.arg in (
        ApiVersionStatus.draft,
        ApiVersionStatus.draft.value,
    )
    assert ApiIntegrationVersion.__table__.c.parse_status.default.arg in (
        ApiSpecParseStatus.valid,
        ApiSpecParseStatus.valid.value,
    )
    assert ApiOperation.__table__.c.is_selected.default.arg is False
    assert ApiOperation.__table__.c.sync_status.default.arg in (
        ApiOperationSyncStatus.pending,
        ApiOperationSyncStatus.pending.value,
    )
    assert McpTool.__table__.c.api_operation_id.nullable is True
    assert McpTool.__table__.c.server_id.nullable is False
    assert McpServer.__table__.c.kind.default.arg in (
        McpServerKind.mcp,
        McpServerKind.mcp.value,
    )
    assert {s.value for s in ApiOperationSyncStatus} == {
        "pending",
        "active",
        "inactive",
    }
    assert {s.value for s in ApiVersionStatus} == {"draft", "active", "inactive"}


# ── Negative constraint tests ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_duplicate_operation_key_within_version_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    version = await _version(db, profile)
    await _operation(db, version, key="getThing")
    dup = ApiOperation(
        id=uuid.uuid4(),
        api_integration_version_id=version.id,
        operation_key="getThing",
        method=HttpMethod.get,
        path="/other",
        input_schema={},
        tool_name="slug____other",
    )
    db.add(dup)
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()
    assert (
        await db.execute(
            select(ApiOperation).where(ApiOperation.operation_key == "getThing")
        )
    ).scalars().all() == []


@pytest.mark.asyncio
async def test_duplicate_version_number_per_profile_rejected_but_other_profile_allowed(db):
    tenant = await _tenant(db)
    server_a = await _server(db, tenant)
    server_b = await _server(db, tenant)
    profile_a = await _profile(db, server_a)
    profile_b = await _profile(db, server_b)
    await _version(db, profile_a, number=1)
    await _version(db, profile_b, number=1)  # same number, different profile allowed

    db.add(
        ApiIntegrationVersion(
            id=uuid.uuid4(),
            profile_id=profile_a.id,
            version_number=1,
            source_format=ApiSpecSourceFormat.json,
            spec_title="Dup",
            spec_version="3.0.3",
            base_url="https://api.model.test",
            source_document={},
            content_hash="dup",
            parse_errors=[],
            warnings=[],
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_duplicate_profile_for_tool_server_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    await _profile(db, server)
    db.add(ApiIntegrationProfile(id=uuid.uuid4(), tool_server_id=server.id))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_duplicate_tool_name_on_same_server_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant, kind=McpServerKind.mcp)
    for _ in range(2):
        db.add(
            McpTool(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                server_id=server.id,
                name="dup____tool",
                original_name="tool",
                description="d",
                input_schema={},
                is_active=True,
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_duplicate_api_operation_id_on_tools_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    version = await _version(db, profile)
    op = await _operation(db, version)
    for i in range(2):
        db.add(
            McpTool(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                server_id=server.id,
                name=f"{server.slug}____tool{i}",
                original_name="tool",
                description="d",
                input_schema={},
                is_active=True,
                api_operation_id=op.id,
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_duplicate_session_name_on_server_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    for name in ("dup", "dup"):
        db.add(
            McpSession(
                id=uuid.uuid4(),
                server_id=server.id,
                name=name,
                auth_type=McpSessionAuthType.none,
                is_active=True,
                is_default=False,
                requires_reauth=False,
            )
        )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_cross_table_fk_violations_rejected(db):
    tenant = await _tenant(db)
    # Version referencing a missing profile.
    db.add(
        ApiIntegrationVersion(
            id=uuid.uuid4(),
            profile_id=uuid.uuid4(),
            version_number=1,
            source_format=ApiSpecSourceFormat.json,
            spec_title="Bad FK",
            spec_version="3.0",
            base_url="https://x.test",
            source_document={},
            content_hash="x",
            parse_errors=[],
            warnings=[],
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_operation_missing_version_fk_rejected(db):
    db.add(
        ApiOperation(
            id=uuid.uuid4(),
            api_integration_version_id=uuid.uuid4(),
            operation_key="x",
            method=HttpMethod.get,
            path="/x",
            input_schema={},
            tool_name="x",
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_profile_missing_server_fk_rejected(db):
    db.add(ApiIntegrationProfile(id=uuid.uuid4(), tool_server_id=uuid.uuid4()))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


@pytest.mark.asyncio
async def test_invalid_active_version_pointer_rejected(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    profile.active_version_id = uuid.uuid4()
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


# ── Defaults & nullable projection link ──────────────────────────────────────


@pytest.mark.asyncio
async def test_new_rows_receive_coherent_defaults_and_mcp_tools_link_null(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant, kind=McpServerKind.mcp)
    tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        server_id=server.id,
        name=f"{server.slug}____mcp",
        original_name="mcp",
        description="d",
        input_schema={},
        is_active=True,
    )
    db.add(tool)
    await db.flush()
    assert tool.api_operation_id is None
    assert server.kind == McpServerKind.mcp

    api_server = await _server(db, tenant)
    assert api_server.status == McpServerStatus.draft
    profile = await _profile(db, api_server)
    assert profile.active_version_id is None
    version = await _version(db, profile)
    assert version.status == ApiVersionStatus.draft
    assert version.parse_status == ApiSpecParseStatus.valid
    op = await _operation(db, version)
    assert op.is_selected is False
    assert op.sync_status == ApiOperationSyncStatus.pending


# ── Cascade behaviour ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_delete_version_cascades_operations_and_nulls_tool_link(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    version = await _version(db, profile)
    op = await _operation(db, version)
    tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        server_id=server.id,
        name=f"{server.slug}____getThing",
        original_name="getThing",
        description="d",
        input_schema={},
        is_active=True,
        api_operation_id=op.id,
    )
    db.add(tool)
    await db.flush()
    op_id = op.id
    version_id = version.id
    tool_id = tool.id

    await db.delete(version)
    await db.flush()
    db.expire_all()
    assert await db.get(ApiOperation, op_id) is None
    stored_tool = await db.get(McpTool, tool_id)
    assert stored_tool is not None
    assert stored_tool.api_operation_id is None


@pytest.mark.asyncio
async def test_delete_profile_cascades_versions_and_operations(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    version = await _version(db, profile)
    op = await _operation(db, version)
    version_id, op_id, profile_id = version.id, op.id, profile.id

    await db.delete(profile)
    await db.flush()
    db.expire_all()
    assert await db.get(ApiIntegrationProfile, profile_id) is None
    assert await db.get(ApiIntegrationVersion, version_id) is None
    assert await db.get(ApiOperation, op_id) is None


@pytest.mark.asyncio
async def test_delete_tool_server_cascades_profile_versions_operations_sessions_tools(db):
    tenant = await _tenant(db)
    server = await _server(db, tenant)
    profile = await _profile(db, server)
    version = await _version(db, profile)
    op = await _operation(db, version)
    session = McpSession(
        id=uuid.uuid4(),
        server_id=server.id,
        name="s",
        auth_type=McpSessionAuthType.none,
        is_active=True,
        is_default=True,
        requires_reauth=False,
    )
    tool = McpTool(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        server_id=server.id,
        name=f"{server.slug}____t",
        original_name="t",
        description="d",
        input_schema={},
        is_active=True,
        api_operation_id=op.id,
    )
    db.add_all([session, tool])
    await db.flush()
    ids = (profile.id, version.id, op.id, session.id, tool.id, server.id)

    await db.delete(server)
    await db.flush()
    db.expire_all()
    assert await db.get(ApiIntegrationProfile, ids[0]) is None
    assert await db.get(ApiIntegrationVersion, ids[1]) is None
    assert await db.get(ApiOperation, ids[2]) is None
    assert await db.get(McpSession, ids[3]) is None
    assert await db.get(McpTool, ids[4]) is None
    assert await db.get(McpServer, ids[5]) is None


# ── Service-level singleton invariants on real PostgreSQL ────────────────────


@pytest.mark.asyncio
async def test_one_active_version_agrees_with_pointer_via_service(db):
    from app.services.api_integration.service import ApiIntegrationService
    from app.services.api_integration.exposure import OperationExposureService
    from tests.services._api_integration_helpers import SPEC_JSON, make_spec_v2

    tenant = await _tenant(db)
    service = ApiIntegrationService()
    server = await service.create_integration(
        db, tenant.id, name="Singleton API", slug=f"single-{uuid.uuid4().hex[:8]}"
    )
    await service.import_initial_spec(db, tenant.id, server.id, content=SPEC_JSON)
    server = await service.require_integration(db, tenant.id, server.id)
    profile = (
        await db.execute(
            select(ApiIntegrationProfile).where(
                ApiIntegrationProfile.tool_server_id == server.id
            )
        )
    ).scalar_one()
    version = (
        await db.execute(
            select(ApiIntegrationVersion).where(
                ApiIntegrationVersion.profile_id == profile.id
            )
        )
    ).scalar_one()
    await OperationExposureService().set_exposure(
        db, server, version.id, "getWidget", is_selected=True
    )
    await service.sessions.create_session(db, server, name="s", auth_type="none")
    await service.activate_version(db, tenant.id, server.id, version.id)

    saved = await service.save_version(
        db, tenant.id, server.id, content=make_spec_v2()
    )
    v2_id = saved["version"]["id"]
    await service.activate_version(db, tenant.id, server.id, v2_id)

    versions = (
        await db.execute(
            select(ApiIntegrationVersion).where(
                ApiIntegrationVersion.profile_id == profile.id
            )
        )
    ).scalars().all()
    active = [v for v in versions if v.status == ApiVersionStatus.active]
    assert len(active) == 1
    await db.refresh(profile)
    assert profile.active_version_id == active[0].id
    assert active[0].id == v2_id


@pytest.mark.asyncio
async def test_one_default_session_per_server_via_service(db):
    from app.services.api_integration.sessions import ApiSessionService

    tenant = await _tenant(db)
    server = await _server(db, tenant)
    sessions = ApiSessionService()
    s1 = await sessions.create_session(db, server, name="one", auth_type="none")
    s2 = await sessions.create_session(db, server, name="two", auth_type="none")
    assert s1.is_default is True and s2.is_default is False
    await sessions.update_session(db, server, s2.id, is_default=True)
    rows = (
        await db.execute(
            select(McpSession).where(McpSession.server_id == server.id)
        )
    ).scalars().all()
    defaults = [s for s in rows if s.is_default]
    assert len(defaults) == 1
    assert defaults[0].id == s2.id
