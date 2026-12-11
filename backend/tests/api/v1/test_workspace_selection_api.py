"""Multi-workspace password sign-in API tests.

Covers the ``workspace-signin-and-config-clarity`` Phase 3 contract against the
real app + sqlite test DB:

- one active workspace → direct tenant-bound session (unchanged contract);
- several → ``requires_workspace_selection`` + a short-lived selection
  credential + the ordered chooser list, and **no** session token;
- explicit ``workspace`` → that workspace's session when the account is a
  member, 403 ``workspace_not_accessible`` otherwise (no existence leak);
- no active workspace → the existing ``no_access_to_workspace`` refusal;
- ``POST /auth/select-workspace`` re-checks credential, admission, membership,
  workspace status and the credential's allowed set; expired/invalid → 401
  with ``next_step: sign_in``;
- the selection credential is refused by the normal API auth path;
- tenancy OFF keeps root/system-only behaviour (no chooser).
"""
from __future__ import annotations

import time
import uuid

import pytest
import pytest_asyncio
from jose import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant, TenantStatus
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.middleware.auth import PUBLIC_PATHS, validate_raw_token
from app.middleware.tenant_resolution import BYPASS_PATHS
from app.services.tenancy.platform_account_auth_service import (
    WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM,
    WORKSPACE_SELECTION_CLAIM,
    WORKSPACE_SELECTION_PURPOSE,
    hash_password,
    validate_platform_account_token,
)
from tests.api.v1.platform_email_api_helpers import (
    api_client,
    disable_tenancy,
    enable_tenancy,
    session_factory,
)

pytestmark = pytest.mark.asyncio

PASSWORD = "Sup3rSecret1"


@pytest.fixture(autouse=True)
def _reset_limiter():
    from app.api.v1 import auth_tenant

    auth_tenant._limiter.reset()
    yield
    auth_tenant._limiter.reset()


def _suffix() -> str:
    return uuid.uuid4().hex[:8]


async def _seed_account(
    test_engine,
    memberships: list[dict],
    *,
    email_status: EmailStatus = EmailStatus.verified,
) -> dict:
    """Create a password account plus the given workspace memberships.

    Each membership spec: ``tenant_slug``, ``tenant_name`` (optional),
    ``role`` (default member), ``is_default``, ``is_root``,
    ``tenant_status`` (default active) and ``membership_status`` (default
    active).  Returns the account + a ``slug -> tenant_id`` map.
    """
    SessionLocal = session_factory(test_engine)
    suffix = _suffix()
    async with SessionLocal() as db:
        user = PlatformUser(
            sub=f"platform_account:{uuid.uuid4()}",
            email=f"workspace-owner-{suffix}@example.test",
            display_name="Workspace Owner",
            password_credential=hash_password(PASSWORD),
            email_status=email_status,
        )
        db.add(user)
        await db.flush()

        tenants: dict[str, uuid.UUID] = {}
        for spec in memberships:
            tenant = Tenant(
                name=spec.get("tenant_name", f"Workspace {spec['tenant_slug']}"),
                slug=spec["tenant_slug"],
                status=spec.get("tenant_status", TenantStatus.active),
            )
            db.add(tenant)
            await db.flush()
            tenants[spec["tenant_slug"]] = tenant.id
            db.add(
                TenantUserMembership(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    tenant_role=spec.get("role", "member"),
                    status=spec.get(
                        "membership_status", TenantUserMembershipStatus.active
                    ),
                    is_default=spec.get("is_default", False),
                    is_root=spec.get("is_root", False),
                )
            )
        await db.commit()
        return {
            "user_id": user.id,
            "sub": user.sub,
            "email": user.email,
            "tenants": tenants,
        }


async def _login(client, *, email: str, workspace: str | None = None):
    payload = {"email": email, "password": PASSWORD}
    if workspace is not None:
        payload["workspace"] = workspace
    return await client.post("/api/v1/auth/login-password", json=payload)


async def _select(client, *, selection_token: str, workspace: str):
    return await client.post(
        "/api/v1/auth/select-workspace",
        json={"selection_token": selection_token, "workspace": workspace},
    )


def _live_selection_token(
    *, sub: str, allowed_tenants: list[uuid.UUID]
) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            WORKSPACE_SELECTION_CLAIM: WORKSPACE_SELECTION_PURPOSE,
            WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [
                str(tenant_id) for tenant_id in allowed_tenants
            ],
            "iat": now,
            "exp": now + 600,
            "jti": str(uuid.uuid4()),
        },
        get_settings().secret_key,
        algorithm="HS256",
    )


def _expired_selection_token(
    *, sub: str, allowed_tenants: list[uuid.UUID]
) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            WORKSPACE_SELECTION_CLAIM: WORKSPACE_SELECTION_PURPOSE,
            WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [
                str(tenant_id) for tenant_id in allowed_tenants
            ],
            "iat": now - 3600,
            "exp": now - 60,
            "jti": str(uuid.uuid4()),
        },
        get_settings().secret_key,
        algorithm="HS256",
    )


@pytest_asyncio.fixture(autouse=True)
async def _tenancy_on(test_engine):
    """Default the module to multi-tenancy ON (tests flip it deliberately)."""
    await enable_tenancy(test_engine)
    yield
    await enable_tenancy(test_engine)


class TestSingleWorkspace:
    async def test_single_membership_signs_in_directly(self, test_engine):
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": f"solo-{_suffix()}", "role": "tenant_admin"}],
        )
        slug = next(iter(account["tenants"]))

        async with api_client(test_engine) as client:
            response = await _login(client, email=account["email"])

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["access_token"]
        assert body["requires_workspace_selection"] is False
        assert body["selection_token"] is None
        assert body["workspaces"] == []
        assert body["tenant_slug"] == slug
        assert body["tenant_name"] == f"Workspace {slug}"
        assert body["your_role"] == "tenant_admin"

        claims = validate_platform_account_token(body["access_token"])
        assert claims is not None
        assert claims["tenant"] == slug

    async def test_wrong_password_stays_generic(self, test_engine):
        account = await _seed_account(
            test_engine, [{"tenant_slug": f"g-{_suffix()}"}]
        )
        async with api_client(test_engine) as client:
            response = await client.post(
                "/api/v1/auth/login-password",
                json={"email": account["email"], "password": "WrongPass1"},
            )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"

    async def test_unverified_email_is_refused_before_workspace_resolution(
        self, test_engine
    ):
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": f"u-{_suffix()}"}],
            email_status=EmailStatus.unverified,
        )
        async with api_client(test_engine) as client:
            response = await _login(client, email=account["email"])
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "email_not_verified"
        assert "access_token" not in response.json()


class TestMultipleWorkspaces:
    async def test_multiple_memberships_require_selection_and_issue_no_session(
        self, test_engine
    ):
        suffix = _suffix()
        alpha = f"alpha-{suffix}"
        beta = f"beta-{suffix}"
        account = await _seed_account(
            test_engine,
            [
                {"tenant_slug": alpha, "is_default": False},
                {"tenant_slug": beta, "is_default": True},
            ],
        )

        async with api_client(test_engine) as client:
            response = await _login(client, email=account["email"])

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["requires_workspace_selection"] is True
        assert body["selection_token"]
        # NO session is issued before a workspace is chosen.
        assert body["access_token"] is None
        assert body["tenant_id"] is None
        assert body["tenant_slug"] is None
        choices = body["workspaces"]
        # Ordered is_default DESC, then workspace name ASC.
        assert [c["tenant_slug"] for c in choices] == [beta, alpha]
        assert choices[0]["is_default"] is True
        assert set(choices[0]) == {
            "tenant_id",
            "tenant_slug",
            "tenant_name",
            "your_role",
            "is_default",
        }

    async def test_explicit_workspace_signs_in_directly(self, test_engine):
        suffix = _suffix()
        alpha = f"picka-{suffix}"
        beta = f"pickb-{suffix}"
        account = await _seed_account(
            test_engine,
            [
                {"tenant_slug": alpha, "role": "member"},
                {"tenant_slug": beta, "role": "tenant_admin", "is_default": True},
            ],
        )

        async with api_client(test_engine) as client:
            response = await _login(
                client, email=account["email"], workspace=beta.upper()
            )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["requires_workspace_selection"] is False
        assert body["tenant_slug"] == beta
        assert body["your_role"] == "tenant_admin"
        assert validate_platform_account_token(body["access_token"])["tenant"] == beta

    async def test_workspace_not_a_member_is_refused_without_existence_leak(
        self, test_engine
    ):
        suffix = _suffix()
        member_slug = f"member-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": member_slug}, {"tenant_slug": f"second-{suffix}"}],
        )
        # A real workspace the account is NOT a member of…
        async with session_factory(test_engine)() as db:
            db.add(
                Tenant(
                    name=f"Foreign {suffix}",
                    slug=f"foreign-{suffix}",
                    status=TenantStatus.active,
                )
            )
            await db.commit()

        async with api_client(test_engine) as client:
            foreign = await _login(
                client, email=account["email"], workspace=f"foreign-{suffix}"
            )
            unknown = await _login(
                client, email=account["email"], workspace=f"missing-{suffix}"
            )

        assert foreign.status_code == 403
        assert unknown.status_code == 403
        # Identical refusal shape: the password path never discloses whether
        # the addressed workspace exists.
        assert foreign.json() == unknown.json()
        assert foreign.json()["detail"]["code"] == "workspace_not_accessible"
        assert "access_token" not in foreign.json()

    async def test_no_active_membership_is_the_existing_no_access_refusal(
        self, test_engine
    ):
        account = await _seed_account(
            test_engine,
            [
                {
                    "tenant_slug": f"suspended-{_suffix()}",
                    "membership_status": TenantUserMembershipStatus.suspended,
                }
            ],
        )
        async with api_client(test_engine) as client:
            response = await _login(client, email=account["email"])
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == "no_access_to_workspace"
        assert "access_token" not in response.json()


class TestSelectWorkspace:
    async def test_selection_exchange_issues_the_chosen_workspace_session(
        self, test_engine
    ):
        suffix = _suffix()
        alpha = f"sela-{suffix}"
        beta = f"selb-{suffix}"
        account = await _seed_account(
            test_engine,
            [
                {"tenant_slug": alpha, "role": "tenant_admin"},
                {"tenant_slug": beta, "role": "member", "is_default": True},
            ],
        )

        async with api_client(test_engine) as client:
            login = await _login(client, email=account["email"])
            assert login.status_code == 200
            selection_token = login.json()["selection_token"]
            chosen = await _select(
                client, selection_token=selection_token, workspace=alpha
            )

        assert chosen.status_code == 200, chosen.text
        body = chosen.json()
        assert body["requires_workspace_selection"] is False
        assert body["tenant_slug"] == alpha
        assert body["your_role"] == "tenant_admin"
        claims = validate_platform_account_token(body["access_token"])
        assert claims is not None
        assert claims["tenant"] == alpha

    async def test_membership_removed_between_steps_is_refused(self, test_engine):
        suffix = _suffix()
        kept = f"keep-{suffix}"
        removed = f"gone-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": kept}, {"tenant_slug": removed}],
        )

        async with api_client(test_engine) as client:
            login = await _login(client, email=account["email"])
            selection_token = login.json()["selection_token"]

            # The membership disappears between the two steps.
            async with session_factory(test_engine)() as db:
                membership = (
                    await db.execute(
                        select(TenantUserMembership).where(
                            TenantUserMembership.user_id == account["user_id"],
                            TenantUserMembership.tenant_id
                            == account["tenants"][removed],
                        )
                    )
                ).scalar_one()
                await db.delete(membership)
                await db.commit()

            refused = await _select(
                client, selection_token=selection_token, workspace=removed
            )
            still_allowed = await _select(
                client, selection_token=selection_token, workspace=kept
            )

        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == "workspace_not_accessible"
        assert still_allowed.status_code == 200, still_allowed.text
        assert still_allowed.json()["tenant_slug"] == kept

    async def test_workspace_outside_the_allowed_set_is_refused(self, test_engine):
        """The credential's allowed set is enforced — a valid membership that
        the credential did not name cannot be selected with it."""
        suffix = _suffix()
        allowed = f"allowed-{suffix}"
        not_allowed = f"notallowed-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": allowed}, {"tenant_slug": not_allowed}],
        )

        token = _live_selection_token(
            sub=account["sub"], allowed_tenants=[account["tenants"][allowed]]
        )
        async with api_client(test_engine) as client:
            refused = await _select(
                client, selection_token=token, workspace=not_allowed
            )
            accepted = await _select(
                client, selection_token=token, workspace=allowed
            )

        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "workspace_not_accessible"
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["tenant_slug"] == allowed

    async def test_expired_credential_returns_401_with_sign_in_next_step(
        self, test_engine
    ):
        suffix = _suffix()
        slug = f"exp-{suffix}"
        account = await _seed_account(test_engine, [{"tenant_slug": slug}])
        expired = _expired_selection_token(
            sub=account["sub"], allowed_tenants=[account["tenants"][slug]]
        )

        async with api_client(test_engine) as client:
            response = await _select(
                client, selection_token=expired, workspace=slug
            )

        assert response.status_code == 401, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "workspace_selection_invalid"
        assert detail["next_step"] == "sign_in"
        assert "access_token" not in response.json()

    async def test_tampered_credential_is_refused(self, test_engine):
        suffix = _suffix()
        slug = f"tamper-{suffix}"
        account = await _seed_account(test_engine, [{"tenant_slug": slug}])
        token = _live_selection_token(
            sub=account["sub"], allowed_tenants=[account["tenants"][slug]]
        )
        async with api_client(test_engine) as client:
            response = await _select(
                client,
                selection_token=token[:-4] + "aaaa",
                workspace=slug,
            )
        assert response.status_code == 401
        assert response.json()["detail"]["next_step"] == "sign_in"

    async def test_selection_rechecks_email_verification_admission(
        self, test_engine
    ):
        suffix = _suffix()
        slug = f"gate-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": slug}, {"tenant_slug": f"gate2-{suffix}"}],
        )
        async with api_client(test_engine) as client:
            login = await _login(client, email=account["email"])
            selection_token = login.json()["selection_token"]

            # The address becomes unverified between the two steps.
            async with session_factory(test_engine)() as db:
                user = (
                    await db.execute(
                        select(PlatformUser).where(
                            PlatformUser.id == account["user_id"]
                        )
                    )
                ).scalar_one()
                user.email_status = EmailStatus.unverified
                await db.commit()

            response = await _select(
                client, selection_token=selection_token, workspace=slug
            )

        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "email_not_verified"
        assert "access_token" not in response.json()

    async def test_suspended_workspace_cannot_be_selected(self, test_engine):
        suffix = _suffix()
        kept = f"active-{suffix}"
        suspended = f"susp-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": kept}, {"tenant_slug": suspended}],
        )

        async with api_client(test_engine) as client:
            login = await _login(client, email=account["email"])
            selection_token = login.json()["selection_token"]

            async with session_factory(test_engine)() as db:
                tenant = (
                    await db.execute(
                        select(Tenant).where(Tenant.slug == suspended)
                    )
                ).scalar_one()
                tenant.status = TenantStatus.suspended
                await db.commit()

            response = await _select(
                client, selection_token=selection_token, workspace=suspended
            )

        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "workspace_not_accessible"


class TestSelectionCredentialIsNotAnApiToken:
    async def test_protected_endpoint_refuses_the_selection_credential(
        self, test_engine
    ):
        suffix = _suffix()
        slug = f"bearer-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": slug}, {"tenant_slug": f"bearer2-{suffix}"}],
        )
        async with api_client(test_engine) as client:
            login = await _login(client, email=account["email"])
            selection_token = login.json()["selection_token"]

            response = await client.get(
                "/api/v1/auth/verification/status",
                headers={"Authorization": f"Bearer {selection_token}"},
            )

        assert response.status_code == 401, response.text

        # The same verdict from the shared auth-tier pipeline every protected
        # route uses (super-admin → platform account → OIDC).
        claims, is_super_admin = await validate_raw_token(selection_token)
        assert claims is None
        assert is_super_admin is False

    async def test_select_workspace_is_public_and_tenant_resolution_bypassed(
        self,
    ):
        path = "/api/v1/auth/select-workspace"
        assert path in BYPASS_PATHS
        assert path in PUBLIC_PATHS


class TestTenancyOff:
    async def test_tenancy_off_keeps_root_only_behaviour_and_no_chooser(
        self, test_engine
    ):
        """With multi-tenancy disabled the root workspace is the only one: a
        non-root workspace is refused (no chooser, no session), while a
        root/system owner still signs in directly."""
        suffix = _suffix()
        non_root = f"off-{suffix}"
        account = await _seed_account(
            test_engine,
            [{"tenant_slug": non_root, "is_root": True}],
        )
        await disable_tenancy(test_engine)
        try:
            async with api_client(test_engine) as client:
                refused = await _login(client, email=account["email"])
                refused_workspace = await _login(
                    client, email=account["email"], workspace=non_root
                )
        finally:
            await enable_tenancy(test_engine)

        assert refused.status_code == 403, refused.text
        body = refused.json()
        assert body["detail"] == "no_access_to_workspace"
        assert body.get("tenant_slug") == non_root
        assert "access_token" not in body
        # An explicit workspace does not bypass the tenancy-off root rule.
        assert refused_workspace.status_code == 403
        assert refused_workspace.json()["detail"] == "no_access_to_workspace"
        assert "access_token" not in refused_workspace.json()

    async def test_tenancy_off_root_owner_signs_in_directly(self, test_engine):
        SessionLocal = session_factory(test_engine)
        suffix = _suffix()
        async with SessionLocal() as db:
            root = (
                await db.execute(
                    select(Tenant).where(Tenant.is_system_tenant.is_(True))
                )
            ).scalar_one()
            user = PlatformUser(
                sub=f"platform_account:{uuid.uuid4()}",
                email=f"root-owner-{suffix}@example.test",
                display_name="Root Owner",
                password_credential=hash_password(PASSWORD),
                email_status=EmailStatus.verified,
            )
            db.add(user)
            await db.flush()
            db.add(
                TenantUserMembership(
                    tenant_id=root.id,
                    user_id=user.id,
                    tenant_role="tenant_admin",
                    status=TenantUserMembershipStatus.active,
                    is_default=True,
                    is_root=True,
                )
            )
            await db.commit()
            email = user.email

        await disable_tenancy(test_engine)
        try:
            async with api_client(test_engine) as client:
                response = await _login(client, email=email)
        finally:
            await enable_tenancy(test_engine)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["requires_workspace_selection"] is False
        assert body["tenant_slug"] == "root"
        assert validate_platform_account_token(body["access_token"])["tenant"] == "root"
