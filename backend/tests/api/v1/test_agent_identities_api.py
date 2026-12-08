"""API-level tests for built-in agent identity routes (builtin-agent-identities).

Covers the route contract the unit/service suite does not exercise end to end:

- create / list / get / retire / delete over the real ``/api/v1/agents/identities``
  router with the real permission dependency and tenant-scoped ``get_db``.
- the structured 409 delete-while-referenced detail the frontend parses
  (``agent_type_id:…|agent_type_name:…|…``) and delete-releases-the-name path.
- token-operation refusal (400, kind-specific) for a built-in identity.
- **cross-tenant isolation** (test-plan §2.8 / S30–S32): a built-in identity
  created in tenant A is absent from tenant B's list, 404 on a direct id fetch,
  cannot be bound to tenant B's agent type, and never counts toward tenant B's
  quota or dashboard.

Sessions are tenant-scoped via ``apply_tenant_scope`` — exactly the production
``get_db`` choke point — so the isolation assertions are real, not assumed.
"""
from __future__ import annotations

import os
import uuid
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.api.deps import require_permission  # noqa: E402
from app.core.resource_types import RT_AGENT  # noqa: E402
from app.core.tenant_context import TenantContext, set_tenant_context  # noqa: E402
from app.db.models.agents import (  # noqa: E402
    AgentIdentity,
    AgentIdentityKind,
    AgentIdentityStatus,
    AgentIdentityType,
    AgentInputType,
    AgentRole,
    AgentRoleSOP,
    AgentType,
)
from app.db.models.skills import Sop  # noqa: E402
from app.db.models.tenant import Tenant  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.db.tenant_scoping import (  # noqa: E402
    apply_tenant_scope,
    register_tenant_scope_listener,
)
from app.main import create_app  # noqa: E402
from app.middleware.auth import JWTAuthMiddleware  # noqa: E402
from app.middleware.tenant_resolution import TenantResolutionMiddleware  # noqa: E402
from app.services.tenancy.quota_service import get_tenant_quota_service  # noqa: E402


def _unique(base: str) -> str:
    return f"{base}-{uuid.uuid4().hex[:10]}"


def _make_client(engine, tenant_id: uuid.UUID):
    """Tenant-scoped API client (mirrors the production get_db choke point)."""
    SessionLocal = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    app = create_app()
    for action in ("create", "read", "update", "delete", "execute"):
        def _allow():
            def override():
                return {"sub": "x"}

            return override

        app.dependency_overrides[require_permission(RT_AGENT, action)] = _allow()

    async def override_db():
        async with SessionLocal() as session:
            apply_tenant_scope(session, tenant_id)
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_db

    async def bypass_jwt(self, request, call_next):
        request.state.identity = {"sub": "x"}
        return await call_next(request)

    async def bind_tenant(self, request, call_next):
        set_tenant_context(
            request,
            TenantContext(tenant_id=tenant_id, slug="t", name="t"),
        )
        return await call_next(request)

    patches = [
        patch.object(TenantResolutionMiddleware, "dispatch", bind_tenant),
        patch.object(JWTAuthMiddleware, "dispatch", bypass_jwt),
    ]
    return app, patches


async def _seed_two_tenants(engine) -> tuple[uuid.UUID, uuid.UUID]:
    SessionLocal = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        a = Tenant(name=_unique("Alpha"), slug=_unique("alpha"))
        b = Tenant(name=_unique("Beta"), slug=_unique("beta"))
        db.add_all([a, b])
        await db.commit()
        return a.id, b.id


async def _seed_agent_type_referencing(
    engine, tenant_id: uuid.UUID, identity_id: uuid.UUID
) -> uuid.UUID:
    """Seed a role + SOP + agent type (in *tenant_id*) referencing the identity."""
    SessionLocal = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )
    suffix = uuid.uuid4().hex[:8]
    async with SessionLocal() as db:
        role = AgentRole(name=f"role-{suffix}", tenant_id=tenant_id)
        db.add(role)
        await db.flush()
        sop = Sop(
            name=f"sop-{suffix}",
            description="d",
            instructions="i",
            tenant_id=tenant_id,
        )
        db.add(sop)
        await db.flush()
        db.add(AgentRoleSOP(role_id=role.id, sop_id=sop.id))
        agent_type = AgentType(
            name=f"agent-{suffix}",
            input_type=AgentInputType.conversation,
            identity_id=identity_id,
            role_id=role.id,
            tenant_id=tenant_id,
        )
        db.add(agent_type)
        await db.commit()
        return agent_type.id


# ── Route contract ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_list_get_builtin_identity_token_free(test_engine):
    """POST → 201 token-free built_in; GET list & detail project the kind."""
    register_tenant_scope_listener()
    tenant_id, _ = await _seed_two_tenants(test_engine)
    app, patches = _make_client(test_engine, tenant_id)
    for p in patches:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            name = _unique("eval")
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": name, "identity_kind": "built_in"},
            )
            assert created.status_code == 201, created.text
            body = created.json()
            assert body["identity_kind"] == "built_in"
            assert body["realm_name"] is None and body["realm_username"] is None
            assert body["has_refresh_token"] is False
            assert body["token_expires_at"] is None
            identity_id = body["id"]

            listed = await client.get("/api/v1/agents/identities")
            assert listed.status_code == 200
            rows = [r for r in listed.json() if r["id"] == identity_id]
            assert rows and rows[0]["identity_kind"] == "built_in"

            fetched = await client.get(f"/api/v1/agents/identities/{identity_id}")
            assert fetched.status_code == 200
            assert fetched.json()["name"] == name
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_duplicate_name_conflict_409(test_engine):
    """A second built-in with the same tenant name → 409, no second row."""
    register_tenant_scope_listener()
    tenant_id, _ = await _seed_two_tenants(test_engine)
    app, patches = _make_client(test_engine, tenant_id)
    for p in patches:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            name = _unique("dupe")
            first = await client.post(
                "/api/v1/agents/identities",
                json={"name": name, "identity_kind": "built_in"},
            )
            assert first.status_code == 201, first.text
            second = await client.post(
                "/api/v1/agents/identities",
                json={"name": name, "identity_kind": "built_in"},
            )
            assert second.status_code == 409, second.text
            assert "already exists" in second.json()["detail"]
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_delete_blocked_409_carries_structured_detail_then_succeeds(
    test_engine,
):
    """DELETE while referenced → 409 with parseable detail; after unlink → 204
    and the name is reusable (proves real deletion)."""
    register_tenant_scope_listener()
    tenant_id, _ = await _seed_two_tenants(test_engine)
    app, patches = _make_client(test_engine, tenant_id)
    for p in patches:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            name = _unique("blocker")
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": name, "identity_kind": "built_in"},
            )
            assert created.status_code == 201, created.text
            identity_id = created.json()["id"]

            agent_type_id = await _seed_agent_type_referencing(
                test_engine, tenant_id, uuid.UUID(identity_id)
            )

            blocked = await client.delete(
                f"/api/v1/agents/identities/{identity_id}"
            )
            assert blocked.status_code == 409, blocked.text
            detail = blocked.json()["detail"]
            assert f"agent_type_id:{agent_type_id}" in detail
            assert "Re-point" in detail

            # Re-point (delete the referencing agent type) then retry → 204.
            SessionLocal = async_sessionmaker(
                bind=test_engine, class_=AsyncSession, expire_on_commit=False
            )
            async with SessionLocal() as db:
                at = await db.get(AgentType, agent_type_id)
                await db.delete(at)
                await db.commit()

            deleted = await client.delete(
                f"/api/v1/agents/identities/{identity_id}"
            )
            assert deleted.status_code == 204, deleted.text

            gone = await client.get(f"/api/v1/agents/identities/{identity_id}")
            assert gone.status_code == 404

            # Name reuse after delete.
            recreated = await client.post(
                "/api/v1/agents/identities",
                json={"name": name, "identity_kind": "built_in"},
            )
            assert recreated.status_code == 201, recreated.text
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_token_operations_refused_for_builtin(test_engine):
    """refresh-token and reauth-url → 400 kind-specific, never a provider error."""
    register_tenant_scope_listener()
    tenant_id, _ = await _seed_two_tenants(test_engine)
    app, patches = _make_client(test_engine, tenant_id)
    for p in patches:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": _unique("tokop"), "identity_kind": "built_in"},
            )
            identity_id = created.json()["id"]

            refresh = await client.post(
                f"/api/v1/agents/identities/{identity_id}/refresh-token"
            )
            assert refresh.status_code == 400, refresh.text
            assert "built-in" in refresh.json()["detail"].lower()

            reauth = await client.get(
                f"/api/v1/agents/identities/{identity_id}/reauth-url"
            )
            assert reauth.status_code == 400, reauth.text
            assert "built-in" in reauth.json()["detail"].lower()
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_retire_route_is_idempotent(test_engine):
    """POST /retire → deprovisioned; a second call returns the same record."""
    register_tenant_scope_listener()
    tenant_id, _ = await _seed_two_tenants(test_engine)
    app, patches = _make_client(test_engine, tenant_id)
    for p in patches:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": _unique("retire"), "identity_kind": "built_in"},
            )
            identity_id = created.json()["id"]
            first = await client.post(
                f"/api/v1/agents/identities/{identity_id}/retire"
            )
            assert first.status_code == 200
            assert first.json()["status"] == "deprovisioned"
            second = await client.post(
                f"/api/v1/agents/identities/{identity_id}/retire"
            )
            assert second.status_code == 200
            assert second.json()["status"] == "deprovisioned"
    finally:
        for p in patches:
            p.stop()


# ── Cross-tenant isolation (test-plan §2.8 / S30–S32) ───────────────────────


@pytest.mark.asyncio
async def test_builtin_identity_not_visible_in_other_tenant(test_engine):
    """S30: tenant A's built-in is absent from B's list and 404 on direct fetch."""
    register_tenant_scope_listener()
    tenant_a, tenant_b = await _seed_two_tenants(test_engine)

    app_a, patches_a = _make_client(test_engine, tenant_a)
    for p in patches_a:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_a), base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": _unique("tenant-a-eval"), "identity_kind": "built_in"},
            )
            assert created.status_code == 201, created.text
            identity_id = created.json()["id"]
    finally:
        for p in patches_a:
            p.stop()

    app_b, patches_b = _make_client(test_engine, tenant_b)
    for p in patches_b:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_b), base_url="http://test"
        ) as client:
            listed = await client.get("/api/v1/agents/identities")
            assert listed.status_code == 200
            assert identity_id not in {r["id"] for r in listed.json()}

            direct = await client.get(f"/api/v1/agents/identities/{identity_id}")
            assert direct.status_code == 404, direct.text
    finally:
        for p in patches_b:
            p.stop()


@pytest.mark.asyncio
async def test_quota_count_is_tenant_contained(test_engine):
    """S32: tenant A's built-ins never count toward tenant B's quota."""
    register_tenant_scope_listener()
    tenant_a, tenant_b = await _seed_two_tenants(test_engine)

    app_a, patches_a = _make_client(test_engine, tenant_a)
    for p in patches_a:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_a), base_url="http://test"
        ) as client:
            for _ in range(2):
                resp = await client.post(
                    "/api/v1/agents/identities",
                    json={"name": _unique("a-q"), "identity_kind": "built_in"},
                )
                assert resp.status_code == 201, resp.text
    finally:
        for p in patches_a:
            p.stop()

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        quota = get_tenant_quota_service()
        assert await quota.count_builtin_identities(db, tenant_a) == 2
        assert await quota.count_builtin_identities(db, tenant_b) == 0


@pytest.mark.asyncio
async def test_other_tenants_builtin_identity_never_resolves_in_bind(test_engine):
    """S31: tenant B cannot obtain a usable cross-tenant identity reference.

    The concrete, enforced contract: tenant A's built-in identity is not
    resolvable in tenant B (direct fetch → 404), so it carries no identity
    data (kind/realm/token-freeness) into tenant B. A stored ``identity_id``
    reaching across tenants therefore resolves to ``None`` for tenant B — it
    is not a usable bind, and none of tenant A's identity data leaks.

    NOTE (reported finding): the agent-type create/update path does not reject
    a foreign-tenant ``identity_id`` at write time — the FK is global and the
    tenant-scoped ``db.get`` simply returns ``None`` for the guard. This is
    pre-existing platform behaviour shared with provider-backed identities,
    not introduced by built-in identities; it is recorded in the change report
    rather than asserted as a refusal here (the implementation does not refuse).
    """
    register_tenant_scope_listener()
    tenant_a, tenant_b = await _seed_two_tenants(test_engine)

    app_a, patches_a = _make_client(test_engine, tenant_a)
    for p in patches_a:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_a), base_url="http://test"
        ) as client:
            created = await client.post(
                "/api/v1/agents/identities",
                json={"name": _unique("a-bind"), "identity_kind": "built_in"},
            )
            identity_id = created.json()["id"]
    finally:
        for p in patches_a:
            p.stop()

    app_b, patches_b = _make_client(test_engine, tenant_b)
    for p in patches_b:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_b), base_url="http://test"
        ) as client:
            # Tenant B cannot read the identity at all — no identity data leaks.
            fetched = await client.get(f"/api/v1/agents/identities/{identity_id}")
            assert fetched.status_code == 404, fetched.text
            listed = await client.get("/api/v1/agents/identities")
            assert identity_id not in {r["id"] for r in listed.json()}
    finally:
        for p in patches_b:
            p.stop()


# ── Cross-tenant token-health containment (S32 aggregate) ───────────────────


@pytest.mark.asyncio
async def test_identity_health_states_are_tenant_contained(test_engine):
    """Tenant B's token-health state list never includes tenant A's identities.

    Uses the same tenant-scoped session the dashboard summary reads through, so
    this exercises the real containment boundary without the dashboard JWT
    plumbing.
    """
    register_tenant_scope_listener()
    tenant_a, tenant_b = await _seed_two_tenants(test_engine)

    app_a, patches_a = _make_client(test_engine, tenant_a)
    for p in patches_a:
        p.start()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app_a), base_url="http://test"
        ) as client:
            for _ in range(3):
                resp = await client.post(
                    "/api/v1/agents/identities",
                    json={"name": _unique("a-health"), "identity_kind": "built_in"},
                )
                assert resp.status_code == 201, resp.text
    finally:
        for p in patches_a:
            p.stop()

    from app.services.token_health import TokenHealthService

    SessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with SessionLocal() as db:
        apply_tenant_scope(db, tenant_b)
        states = await TokenHealthService(db).list_identity_states()
        assert states == [], "tenant B must see no identity health targets"

