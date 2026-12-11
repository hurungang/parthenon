"""Platform email permission boundary tests.

``platform::settings`` is the only guard for every integration route.  Tenant
administrators and tenant users can never satisfy it (their roles live in a
customer tenant's role space; ``platform::`` grants exist only in the root
tenant), and a denial must disclose nothing about the configuration.
"""
from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select

os.environ.setdefault("CREDENTIAL_VAULT_KEY", "test-32-byte-key-for-aes-256-enc!")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENVIRONMENT", "test")

from app.api.deps import authorize_identity  # noqa: E402
from app.core.resource_types import RT_PLATFORM_SETTINGS  # noqa: E402
from app.db.models.identity import Role, RoleType  # noqa: E402
from app.db.models.notifications import NotificationChannel  # noqa: E402
from app.db.models.platform_user import PlatformUser  # noqa: E402
from app.db.models.policy_action import PolicyAction  # noqa: E402
from app.db.models.policy_resource import PolicyResource  # noqa: E402
from app.db.models.policy_statement import (  # noqa: E402
    PolicyEffect,
    PolicyStatement,
)
from app.db.models.tenant import Tenant, TenantRole  # noqa: E402
from app.db.models.tenant_membership import TenantUserMembership  # noqa: E402
from app.db.models.user_role import UserRole  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.tenancy.root_tenant import (  # noqa: E402
    PLATFORM_ADMIN_ROLE_NAME,
    get_root_tenant_id,
)
from tests.api.v1.platform_email_api_helpers import (  # noqa: E402
    configure_smtp,
    session_factory,
)

pytestmark = pytest.mark.asyncio

_TS = uuid.uuid4().hex[:8]
CUSTOMER_TENANT_ID = uuid.uuid4()
TENANT_ADMIN_SUB = f"tenant-admin-{_TS}"
TENANT_USER_SUB = f"tenant-user-{_TS}"
PLATFORM_ADMIN_SUB = f"platform-admin-{_TS}"


@pytest.fixture(autouse=True)
def _fresh_settings():
    import app.services.tenancy.platform_settings_service as settings_module

    settings_module._service = None
    yield
    settings_module._service = None


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine):
    yield
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        await db.execute(PolicyAction.__table__.delete())
        await db.execute(PolicyResource.__table__.delete())
        await db.execute(PolicyStatement.__table__.delete())
        await db.execute(UserRole.__table__.delete())
        await db.execute(TenantUserMembership.__table__.delete())
        await db.execute(Role.__table__.delete())
        from app.db.models.platform_email_integration import (
            PlatformEmailIntegration,
            PlatformEmailIntegrationProperty,
        )

        await db.execute(PlatformEmailIntegrationProperty.__table__.delete())
        await db.execute(PlatformEmailIntegration.__table__.delete())
        await db.execute(
            Tenant.__table__.delete().where(Tenant.id == CUSTOMER_TENANT_ID)
        )
        await db.execute(
            PlatformUser.__table__.delete().where(
                PlatformUser.sub.in_(
                    [TENANT_ADMIN_SUB, TENANT_USER_SUB, PLATFORM_ADMIN_SUB]
                )
            )
        )
        await db.commit()


async def _role(db, tenant_id, name: str, *, module: str) -> Role:
    role = Role(name=name, role_type=RoleType.user, is_system=True, tenant_id=tenant_id)
    db.add(role)
    await db.flush()
    statement = PolicyStatement(
        role_id=role.id,
        tenant_id=tenant_id,
        effect=PolicyEffect.allow,
        module=module,
    )
    db.add(statement)
    await db.flush()
    db.add(PolicyAction(policy_statement_id=statement.id, action="*"))
    db.add(
        PolicyResource(
            policy_statement_id=statement.id,
            resource_type="*",
            resource_id="*",
        )
    )
    await db.flush()
    return role


@pytest_asyncio.fixture
async def world(test_engine):
    SessionLocal = session_factory(test_engine)
    async with SessionLocal() as db:
        root_id = await get_root_tenant_id(db)
        customer = Tenant(id=CUSTOMER_TENANT_ID, name="Customer", slug=f"customer-{_TS}")
        db.add(customer)
        await db.flush()

        tenant_admin = PlatformUser(
            sub=TENANT_ADMIN_SUB,
            email=f"tenant-admin-{_TS}@example.test",
            display_name="Tenant Admin",
        )
        tenant_user = PlatformUser(
            sub=TENANT_USER_SUB,
            email=f"tenant-user-{_TS}@example.test",
            display_name="Tenant User",
        )
        platform_admin = PlatformUser(
            sub=PLATFORM_ADMIN_SUB,
            email=f"platform-admin-{_TS}@example.test",
            display_name="Platform Admin",
        )
        db.add_all([tenant_admin, tenant_user, platform_admin])
        await db.flush()

        # A tenant admin role with ordinary tenant grants — never platform::*.
        admin_role = await _role(
            db, CUSTOMER_TENANT_ID, f"Tenant Admin {_TS}", module="agent::*"
        )
        db.add(UserRole(user_id=tenant_admin.id, role_id=admin_role.id))
        db.add_all(
            [
                TenantUserMembership(
                    tenant_id=CUSTOMER_TENANT_ID,
                    user_id=tenant_admin.id,
                    tenant_role=TenantRole.tenant_admin,
                    status="active",
                ),
                TenantUserMembership(
                    tenant_id=CUSTOMER_TENANT_ID,
                    user_id=tenant_user.id,
                    tenant_role=TenantRole.member,
                    status="active",
                ),
            ]
        )

        # A platform admin: root membership + the root Platform Admin role.
        platform_role = await _role(
            db, root_id, PLATFORM_ADMIN_ROLE_NAME, module="platform::*"
        )
        db.add(UserRole(user_id=platform_admin.id, role_id=platform_role.id))
        db.add(
            TenantUserMembership(
                tenant_id=root_id,
                user_id=platform_admin.id,
                tenant_role=TenantRole.platform_admin,
                status="active",
            )
        )
        await db.commit()

        yield db, root_id


async def _authorize(db, sub, action, *, tenant_id=None):
    return await authorize_identity(
        db, {"sub": sub}, RT_PLATFORM_SETTINGS, action, tenant_id=tenant_id
    )


class TestTenantCallersDenied:
    @pytest.mark.parametrize("action", ["read", "manage"])
    async def test_tenant_admin_is_denied_without_config_detail(self, world, action):
        db, _ = world
        with pytest.raises(HTTPException) as exc:
            await _authorize(
                db, TENANT_ADMIN_SUB, action, tenant_id=CUSTOMER_TENANT_ID
            )
        assert exc.value.status_code == 403
        detail = str(exc.value.detail).lower()
        assert "smtp" not in detail
        assert "configured" not in detail
        assert "sender" not in detail
        assert "credential" not in detail

    @pytest.mark.parametrize("action", ["read", "manage"])
    async def test_tenant_user_is_denied(self, world, action):
        db, _ = world
        with pytest.raises(HTTPException) as exc:
            await _authorize(
                db, TENANT_USER_SUB, action, tenant_id=CUSTOMER_TENANT_ID
            )
        assert exc.value.status_code == 403
        assert "permission" in str(exc.value.detail).lower() or "workspace" in str(
            exc.value.detail
        ).lower()

    async def test_customer_tenant_cannot_reach_the_platform_check_without_a_root_role(
        self, world
    ):
        db, root_id = world
        # Even evaluated with the root tenant id, the tenant admin holds no
        # root role and is refused.
        with pytest.raises(HTTPException):
            await _authorize(db, TENANT_ADMIN_SUB, "read", tenant_id=root_id)


class TestPlatformAdminAllowed:
    @pytest.mark.parametrize("action", ["read", "manage"])
    async def test_root_platform_admin_is_allowed(self, world, action):
        db, root_id = world
        claims = await _authorize(db, PLATFORM_ADMIN_SUB, action, tenant_id=root_id)
        assert claims["sub"] == PLATFORM_ADMIN_SUB


class TestSurfaceIsolation:
    async def test_platform_email_routes_live_only_under_platform_settings(self):
        app = create_app()
        matching = [
            route.path
            for route in app.routes
            if "/email-integration" in getattr(route, "path", "")
        ]
        assert matching, "platform email routes are not registered"
        for path in matching:
            assert path.startswith("/api/v1/platform/settings/email-integration")

    async def test_configuring_platform_email_creates_no_tenant_channel(
        self, test_engine
    ):
        await configure_smtp(test_engine)
        SessionLocal = session_factory(test_engine)
        async with SessionLocal() as db:
            channels = (
                await db.execute(select(func.count()).select_from(NotificationChannel))
            ).scalar_one()
            assert channels == 0
