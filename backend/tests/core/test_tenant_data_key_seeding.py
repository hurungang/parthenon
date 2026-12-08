"""Tests for idempotent tenant data-key seeding (Phase 2.6).

The helper must ensure the platform-scope key and one active key per tenant,
be safe to run repeatedly, and never persist readable key material.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.core.key_management import (
    ProtectionKeyManager,
    TenantKeyStore,
    seed_tenant_data_keys,
)
from app.db.models.tenant import Tenant
from app.db.models.tenant_data_key import TenantDataKey, TenantDataKeyStatus
from app.db.tenant_scoping import execute_unscoped


def _tenant() -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    return Tenant(
        id=uuid.uuid4(), name=f"Seed tenant {suffix}", slug=f"seed-{suffix}"
    )


def _store() -> TenantKeyStore:
    return TenantKeyStore(ProtectionKeyManager.from_settings(get_settings()))


async def _active_keys(db_session) -> list[TenantDataKey]:
    result = await execute_unscoped(
        db_session,
        select(TenantDataKey).where(
            TenantDataKey.status == TenantDataKeyStatus.active
        ),
    )
    return list(result.scalars().all())


class TestSeedTenantDataKeys:
    async def test_seeds_platform_and_each_tenant_once(self, db_session):
        tenants = [_tenant(), _tenant()]
        db_session.add_all(tenants)
        await db_session.flush()

        store = _store()
        first = await seed_tenant_data_keys(
            db_session, key_store=store, tenant_ids=[t.id for t in tenants]
        )

        # platform scope + one per tenant
        assert first.created == 3
        assert first.skipped == 0
        assert "p" in first.created_scopes
        keys = await _active_keys(db_session)
        assert len(keys) == 3
        assert {k.tenant_id for k in keys} == {None, tenants[0].id, tenants[1].id}
        # Only wrapped material is persisted — never a readable key.
        for row in keys:
            assert row.wrapped_key_material.startswith("phnwk1$")

    async def test_second_run_is_a_no_op(self, db_session):
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()

        store = _store()
        await seed_tenant_data_keys(db_session, key_store=store, tenant_ids=[tenant.id])
        second = await seed_tenant_data_keys(
            db_session, key_store=store, tenant_ids=[tenant.id]
        )

        assert second.created == 0
        assert second.skipped == 2  # platform + tenant
        assert len(await _active_keys(db_session)) == 2

    async def test_discovers_tenants_when_not_supplied(self, db_session):
        tenant = _tenant()
        db_session.add(tenant)
        await db_session.flush()

        result = await seed_tenant_data_keys(db_session, key_store=_store())

        # The shared suite DB may hold more tenants; the seeded tenant is
        # covered and the count matches the number of active platform/tenant
        # rows plus this tenant's new key.
        assert str(tenant.id) in {scope.removeprefix("t:") for scope in result.created_scopes + result.skipped_scopes}
        active_tenant_ids = {
            key.tenant_id for key in await _active_keys(db_session)
        }
        assert tenant.id in active_tenant_ids
        assert None in active_tenant_ids
