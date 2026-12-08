"""Tests for the save-time credential-requirement boundary (Phase 5).

Covers:
- ``resolve_credential_requirement_violations`` (role sessions + bound skills,
  built-in vs provider-backed, platform-held vs per-identity).
- ``enforce_agent_type_binding_guard`` refusal shapes (credential conflict and
  deprovisioned identity).
- ``populate_agent_type_credential_views`` surfacing per-identity servers.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.agents import (
    AgentIdentity,
    AgentIdentityKind,
    AgentIdentityStatus,
    AgentIdentityType,
    AgentRole,
    AgentRoleMcpSession,
    AgentType,
    AgentTypeSkillBinding,
)
from app.db.models.mcp_hub import (
    CredentialRequirement,
    McpServer,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.db.models.skills import Skill, SkillToolBinding
from app.schemas.agents import AgentTypeRead
from app.services.agents.binding_validation import (
    AgentTypeBindingSpec,
    build_credential_requirement_failure,
    enforce_agent_type_binding_guard,
    populate_agent_type_credential_views,
    resolve_agent_type_credential_views,
    resolve_credential_requirement_violations,
)

NOW = datetime.now(tz=timezone.utc)


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
async def db_session():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from app.db.session import Base

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    SessionLocal = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


async def _seed_server(
    db: AsyncSession, *, name: str | None = None
) -> McpServer:
    suffix = uuid.uuid4().hex[:8]
    server = McpServer(
        id=uuid.uuid4(),
        name=name or f"server-{suffix}",
        slug=f"server-{suffix}",
        base_url="https://mcp.example.com",
        status=McpServerStatus.active,
    )
    db.add(server)
    await db.flush()
    return server


async def _seed_session(
    db: AsyncSession,
    server: McpServer,
    *,
    requirement: CredentialRequirement,
    auth_type: McpSessionAuthType = McpSessionAuthType.passthrough,
) -> McpSession:
    session = McpSession(
        id=uuid.uuid4(),
        server_id=server.id,
        name=f"session-{uuid.uuid4().hex[:6]}",
        auth_type=auth_type,
        credential_requirement=requirement,
        is_active=True,
    )
    db.add(session)
    await db.flush()
    return session


async def _seed_role(db: AsyncSession) -> AgentRole:
    role = AgentRole(id=uuid.uuid4(), name=f"role-{uuid.uuid4().hex[:6]}")
    db.add(role)
    await db.flush()
    return role


async def _seed_identity(
    db: AsyncSession, *, kind: AgentIdentityKind, name: str | None = None
) -> AgentIdentity:
    identity = AgentIdentity(
        id=uuid.uuid4(),
        name=name or f"identity-{uuid.uuid4().hex[:6]}",
        identity_kind=kind,
        identity_type=AgentIdentityType.realm_user,
        status=AgentIdentityStatus.active,
    )
    db.add(identity)
    await db.flush()
    return identity


# ── Resolver ──────────────────────────────────────────────────────────────────


class TestResolveCredentialRequirementViolations:
    async def test_builtin_with_per_identity_role_session_is_violation(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session, name="oauth-server")
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        violations = await resolve_credential_requirement_violations(
            db_session, identity_id=identity.id, role_id=role.id, skill_ids=[]
        )

        assert len(violations) == 1
        assert violations[0].resource_id == server.id
        assert "oauth-server" in violations[0].message
        assert violations[0].rule.value == "credential_requirement"

    async def test_builtin_with_platform_held_sessions_yields_none(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session)
        session = await _seed_session(
            db_session,
            server,
            requirement=CredentialRequirement.platform_held,
            auth_type=McpSessionAuthType.api_key,
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        assert (
            await resolve_credential_requirement_violations(
                db_session, identity_id=identity.id, role_id=role.id, skill_ids=[]
            )
            == []
        )

    async def test_builtin_with_per_identity_skill_tool_is_violation(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session, name="skill-server")
        tool = McpTool(
            id=uuid.uuid4(),
            server_id=server.id,
            name="skill-server____search",
            original_name="search",
            requires_per_identity_credentials=True,
        )
        db_session.add(tool)
        skill = Skill(id=uuid.uuid4(), name=f"skill-{uuid.uuid4().hex[:6]}")
        db_session.add(skill)
        await db_session.flush()
        db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=0))
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        violations = await resolve_credential_requirement_violations(
            db_session, identity_id=identity.id, role_id=None, skill_ids=[skill.id]
        )

        assert len(violations) == 1
        assert violations[0].resource_id == server.id
        assert any("search" in tool_name for tool_name in violations[0].tools)

    async def test_tool_null_override_inherits_server_requirement(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session)
        await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        tool = McpTool(
            id=uuid.uuid4(),
            server_id=server.id,
            name=f"{server.slug}____run",
            original_name="run",
            requires_per_identity_credentials=None,
        )
        db_session.add(tool)
        skill = Skill(id=uuid.uuid4(), name=f"skill-{uuid.uuid4().hex[:6]}")
        db_session.add(skill)
        await db_session.flush()
        db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=0))
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        violations = await resolve_credential_requirement_violations(
            db_session, identity_id=identity.id, role_id=None, skill_ids=[skill.id]
        )
        assert [violation.resource_id for violation in violations] == [server.id]

    async def test_unrelated_session_on_same_server_does_not_block(
        self, db_session: AsyncSession
    ):
        """The role's own session decides — not another role's passthrough."""
        server = await _seed_server(db_session, name="multi-session-server")
        role_session = await _seed_session(
            db_session,
            server,
            requirement=CredentialRequirement.platform_held,
            auth_type=McpSessionAuthType.api_key,
        )
        await _seed_session(
            db_session,
            server,
            requirement=CredentialRequirement.per_identity,
            auth_type=McpSessionAuthType.passthrough,
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id,
                mcp_session_id=role_session.id,
                server_id=server.id,
            )
        )
        tool = McpTool(
            id=uuid.uuid4(),
            server_id=server.id,
            name=f"{server.slug}____run",
            original_name="run",
            requires_per_identity_credentials=None,
        )
        db_session.add(tool)
        skill = Skill(id=uuid.uuid4(), name=f"skill-{uuid.uuid4().hex[:6]}")
        db_session.add(skill)
        await db_session.flush()
        db_session.add(SkillToolBinding(skill_id=skill.id, tool_id=tool.id, order=0))
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        violations = await resolve_credential_requirement_violations(
            db_session,
            identity_id=identity.id,
            role_id=role.id,
            skill_ids=[skill.id],
        )
        assert violations == []

    async def test_provider_backed_identity_never_violates(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session)
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(
            db_session, kind=AgentIdentityKind.provider_backed
        )
        await db_session.flush()

        assert (
            await resolve_credential_requirement_violations(
                db_session, identity_id=identity.id, role_id=role.id, skill_ids=[]
            )
            == []
        )

    async def test_no_identity_yields_none(self, db_session: AsyncSession):
        assert (
            await resolve_credential_requirement_violations(
                db_session, identity_id=None, role_id=None, skill_ids=[]
            )
            == []
        )


# ── Guard + detail shape ──────────────────────────────────────────────────────


class TestEnforceAgentTypeBindingGuard:
    async def test_builtin_conflict_raises_422_with_dedicated_detail(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session, name="per-identity-server")
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()

        with pytest.raises(HTTPException) as exc_info:
            await enforce_agent_type_binding_guard(
                db_session,
                identity_id=identity.id,
                role_id=role.id,
                skill_ids=[],
            )

        assert exc_info.value.status_code == 422
        detail = exc_info.value.detail
        assert detail["error"] == "credential_requirement_failed"
        assert detail["identity_id"] == str(identity.id)
        assert detail["provider_route"] == "/system/identity-providers"
        assert detail["errors"][0]["server_name"] == "per-identity-server"
        assert detail["errors"][0]["requirement"] == "per_identity"

    async def test_provider_backed_is_allowed(self, db_session: AsyncSession):
        server = await _seed_server(db_session)
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(
            db_session, kind=AgentIdentityKind.provider_backed
        )
        await db_session.flush()

        # Must not raise.
        await enforce_agent_type_binding_guard(
            db_session, identity_id=identity.id, role_id=role.id, skill_ids=[]
        )

    async def test_deprovisioned_identity_refused(self, db_session: AsyncSession):
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        identity.status = AgentIdentityStatus.deprovisioned
        await db_session.flush()

        with pytest.raises(HTTPException) as exc_info:
            await enforce_agent_type_binding_guard(
                db_session,
                identity_id=identity.id,
                role_id=None,
                skill_ids=[],
            )

        assert exc_info.value.status_code == 422
        assert exc_info.value.detail["error"] == "identity_deprovisioned"
        assert "deprovisioned" in exc_info.value.detail["message"]

    async def test_deprovisioned_allowed_when_not_reselecting(
        self, db_session: AsyncSession
    ):
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        identity.status = AgentIdentityStatus.deprovisioned
        await db_session.flush()

        # An unrelated update (identity_id not resubmitted) must not be blocked.
        await enforce_agent_type_binding_guard(
            db_session,
            identity_id=identity.id,
            role_id=None,
            skill_ids=[],
            check_retired=False,
        )

    def test_failure_builder_names_servers_and_provider_route(self):
        from app.schemas.agent_type_bindings import CredentialRequirementBindingError

        errors = [
            CredentialRequirementBindingError(
                resource_id=uuid.uuid4(),
                server_id=uuid.uuid4(),
                server_name="alpha",
                tools=["alpha____search"],
                message="alpha requires per-identity credentials",
            )
        ]
        detail = build_credential_requirement_failure(
            errors, identity_id=uuid.uuid4()
        )
        assert detail.error == "credential_requirement_failed"
        assert "alpha" in detail.message
        assert detail.provider_route == "/system/identity-providers"
        assert detail.errors[0].tools == ["alpha____search"]


# ── Read-model view ───────────────────────────────────────────────────────────


class TestPopulateAgentTypeCredentialViews:
    async def test_read_model_surfaces_per_identity_servers(
        self, db_session: AsyncSession
    ):
        server = await _seed_server(db_session, name="bound-server")
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        agent_type = AgentType(
            id=uuid.uuid4(),
            name=f"agent-{uuid.uuid4().hex[:6]}",
            identity_id=identity.id,
            role_id=role.id,
        )
        db_session.add(agent_type)
        await db_session.flush()

        read = AgentTypeRead.model_validate(agent_type)
        await populate_agent_type_credential_views(db_session, [agent_type], [read])

        assert read.identity_kind == AgentIdentityKind.built_in
        assert [item.server_name for item in read.per_identity_credential_servers] == [
            "bound-server"
        ]

    async def test_bulk_resolution_handles_empty_specs(self, db_session: AsyncSession):
        assert await resolve_agent_type_credential_views(db_session, []) == {}
        spec_id = uuid.uuid4()
        views = await resolve_agent_type_credential_views(
            db_session, [AgentTypeBindingSpec(spec_id, None, None, ())]
        )
        assert views[spec_id].per_identity_servers == []
        assert views[spec_id].identity_kind is None


# ── Management/assistant parity ───────────────────────────────────────────────


class TestManagementPathParity:
    async def test_management_helper_uses_shared_guard(self, db_session: AsyncSession):
        """The assistant write path applies the SAME guard implementation."""
        from types import SimpleNamespace

        from app.api.v1.internal.management_tools import (
            _enforce_agent_type_identity_guard,
        )

        server = await _seed_server(db_session, name="assistant-server")
        session = await _seed_session(
            db_session, server, requirement=CredentialRequirement.per_identity
        )
        role = await _seed_role(db_session)
        db_session.add(
            AgentRoleMcpSession(
                role_id=role.id, mcp_session_id=session.id, server_id=server.id
            )
        )
        identity = await _seed_identity(db_session, kind=AgentIdentityKind.built_in)
        await db_session.flush()
        obj = SimpleNamespace(id=None, identity_id=identity.id, role_id=role.id)

        with pytest.raises(HTTPException) as exc_info:
            await _enforce_agent_type_identity_guard(
                db_session, obj, {}, None, identity_selected=True
            )

        assert exc_info.value.status_code == 422
        detail = exc_info.value.detail
        assert detail["error"] == "credential_requirement_failed"
        assert detail["errors"][0]["server_name"] == "assistant-server"


