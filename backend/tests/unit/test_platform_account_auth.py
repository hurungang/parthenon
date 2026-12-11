"""Platform account auth — workspace membership resolution + selection credential.

Multi-workspace password sign-in rests on two service-level pieces:

* ``list_active_memberships`` resolves **all** enterable workspaces of an
  account (active membership + active workspace), ordered ``is_default`` first
  then workspace name — the product's chooser contract.
* the workspace-selection credential is a signed, short-lived,
  **single-purpose** token: it names the authenticated subject and the allowed
  workspace ids only, never authorizes a workspace on its own, and is rejected
  by the normal API token validators.
"""
from __future__ import annotations

import time
import uuid

import pytest
from jose import jwt

from app.core.config import get_settings
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant, TenantStatus
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.services.tenancy.platform_account_auth_service import (
    WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM,
    WORKSPACE_SELECTION_CLAIM,
    WORKSPACE_SELECTION_PURPOSE,
    WORKSPACE_SELECTION_TTL_SECONDS,
    authenticate_platform_account,
    create_platform_account_token,
    create_workspace_selection_token,
    hash_password,
    list_active_memberships,
    normalize_workspace,
    select_workspace_membership,
    validate_platform_account_token,
    validate_workspace_selection_token,
)

PASSWORD = "Sup3rSecret1"


@pytest.fixture
def db(db_session):
    """Alias the shared transactional session fixture."""
    return db_session


def _suffix() -> str:
    return uuid.uuid4().hex[:8]


async def _account(db, *, status: EmailStatus = EmailStatus.verified) -> PlatformUser:
    account = PlatformUser(
        sub=f"platform_account:{uuid.uuid4()}",
        email=f"owner-{_suffix()}@example.test",
        display_name="Workspace Owner",
        password_credential=hash_password(PASSWORD),
        email_status=status,
    )
    db.add(account)
    await db.flush()
    return account


async def _tenant(
    db,
    *,
    name: str,
    slug: str,
    status: TenantStatus = TenantStatus.active,
) -> Tenant:
    tenant = Tenant(name=name, slug=slug, status=status)
    db.add(tenant)
    await db.flush()
    return tenant


async def _membership(
    db,
    *,
    user: PlatformUser,
    tenant: Tenant,
    role: str = "member",
    status: TenantUserMembershipStatus = TenantUserMembershipStatus.active,
    is_default: bool = False,
    is_root: bool = False,
) -> TenantUserMembership:
    membership = TenantUserMembership(
        tenant_id=tenant.id,
        user_id=user.id,
        tenant_role=role,
        status=status,
        is_default=is_default,
        is_root=is_root,
    )
    db.add(membership)
    await db.flush()
    return membership


def _expired_selection_token(
    *, sub: str, allowed: list[uuid.UUID], purpose: str = WORKSPACE_SELECTION_PURPOSE
) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": sub,
            WORKSPACE_SELECTION_CLAIM: purpose,
            WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [str(t) for t in allowed],
            "iat": now - 3600,
            "exp": now - 60,
            "jti": str(uuid.uuid4()),
        },
        get_settings().secret_key,
        algorithm="HS256",
    )


class TestListActiveMemberships:
    async def test_orders_default_first_then_name(self, db):
        account = await _account(db)
        suffix = _suffix()
        # Names deliberately chosen so alphabetical order differs from the
        # default flag's precedence.
        alpha = await _tenant(db, name=f"Alpha {suffix}", slug=f"alpha-{suffix}")
        zulu = await _tenant(db, name=f"Zulu {suffix}", slug=f"zulu-{suffix}")
        mike = await _tenant(db, name=f"Mike {suffix}", slug=f"mike-{suffix}")
        await _membership(db, user=account, tenant=zulu, is_default=True)
        await _membership(db, user=account, tenant=mike)
        await _membership(db, user=account, tenant=alpha)

        memberships = await list_active_memberships(db, user=account)

        assert [m.tenant_slug for m in memberships] == [
            f"zulu-{suffix}",
            f"alpha-{suffix}",
            f"mike-{suffix}",
        ]
        assert memberships[0].is_default is True
        assert memberships[1].is_default is False
        assert {m.tenant_role for m in memberships} == {"member"}

    async def test_excludes_suspended_memberships_and_inactive_workspaces(self, db):
        account = await _account(db)
        suffix = _suffix()
        active = await _tenant(db, name=f"Active {suffix}", slug=f"active-{suffix}")
        suspended_membership = await _tenant(
            db, name=f"Suspended M {suffix}", slug=f"suspenm-{suffix}"
        )
        suspended_tenant = await _tenant(
            db,
            name=f"Suspended T {suffix}",
            slug=f"suspent-{suffix}",
            status=TenantStatus.suspended,
        )
        await _membership(db, user=account, tenant=active)
        await _membership(
            db,
            user=account,
            tenant=suspended_membership,
            status=TenantUserMembershipStatus.suspended,
        )
        await _membership(db, user=account, tenant=suspended_tenant)

        memberships = await list_active_memberships(db, user=account)

        assert [m.tenant_slug for m in memberships] == [f"active-{suffix}"]

    async def test_account_without_memberships_resolves_empty(self, db):
        account = await _account(db)
        assert await list_active_memberships(db, user=account) == []


class TestAuthenticateCredentialOnly:
    async def test_valid_credentials_return_account_and_all_memberships(self, db):
        account = await _account(db)
        suffix = _suffix()
        first = await _tenant(db, name=f"One {suffix}", slug=f"one-{suffix}")
        second = await _tenant(db, name=f"Two {suffix}", slug=f"two-{suffix}")
        await _membership(db, user=account, tenant=first)
        await _membership(db, user=account, tenant=second)

        authenticated = await authenticate_platform_account(
            db, email=account.email, password=PASSWORD
        )

        assert authenticated is not None
        assert authenticated.user.id == account.id
        assert len(authenticated.memberships) == 2

    async def test_valid_credentials_without_membership_still_authenticate(self, db):
        """Workspace admission is the caller's decision — no membership is not
        a credential failure (it becomes the no_access refusal, never a 401)."""
        account = await _account(db)
        authenticated = await authenticate_platform_account(
            db, email=account.email, password=PASSWORD
        )
        assert authenticated is not None
        assert authenticated.memberships == ()

    async def test_wrong_password_and_unknown_account_are_generic(self, db):
        account = await _account(db)
        assert (
            await authenticate_platform_account(
                db, email=account.email, password="WrongPass1"
            )
            is None
        )
        assert (
            await authenticate_platform_account(
                db, email=f"nobody-{_suffix()}@example.test", password=PASSWORD
            )
            is None
        )


class TestSelectionCredential:
    async def test_round_trip_carries_subject_purpose_and_allowed_tenants(self, db):
        account = await _account(db)
        suffix = _suffix()
        first = await _tenant(db, name=f"A {suffix}", slug=f"a-{suffix}")
        second = await _tenant(db, name=f"B {suffix}", slug=f"b-{suffix}")
        await _membership(db, user=account, tenant=first)
        await _membership(db, user=account, tenant=second)
        memberships = await list_active_memberships(db, user=account)

        token = create_workspace_selection_token(
            user=account, memberships=memberships
        )
        claims = validate_workspace_selection_token(token)

        assert claims is not None
        assert claims.sub == account.sub
        assert set(claims.allowed_tenants) == {first.id, second.id}
        assert claims.jti
        # Minutes-scale lifetime (single-purpose, short-lived).
        assert 0 < WORKSPACE_SELECTION_TTL_SECONDS <= 15 * 60

    async def test_expired_credential_is_rejected(self, db):
        token = _expired_selection_token(
            sub=f"platform_account:{uuid.uuid4()}", allowed=[uuid.uuid4()]
        )
        assert validate_workspace_selection_token(token) is None

    async def test_wrong_purpose_is_rejected(self, db):
        token = _expired_selection_token(
            sub=f"platform_account:{uuid.uuid4()}",
            allowed=[uuid.uuid4()],
            purpose="password_reset",
        )
        # Not expired only in the purpose sense — craft a live one too.
        now = int(time.time())
        live_wrong_purpose = jwt.encode(
            {
                "sub": f"platform_account:{uuid.uuid4()}",
                WORKSPACE_SELECTION_CLAIM: "password_reset",
                WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [str(uuid.uuid4())],
                "iat": now,
                "exp": now + 600,
                "jti": str(uuid.uuid4()),
            },
            get_settings().secret_key,
            algorithm="HS256",
        )
        assert validate_workspace_selection_token(token) is None
        assert validate_workspace_selection_token(live_wrong_purpose) is None

    async def test_empty_allowed_set_is_rejected(self, db):
        now = int(time.time())
        token = jwt.encode(
            {
                "sub": f"platform_account:{uuid.uuid4()}",
                WORKSPACE_SELECTION_CLAIM: WORKSPACE_SELECTION_PURPOSE,
                WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM: [],
                "iat": now,
                "exp": now + 600,
                "jti": str(uuid.uuid4()),
            },
            get_settings().secret_key,
            algorithm="HS256",
        )
        assert validate_workspace_selection_token(token) is None

    async def test_session_token_is_not_a_selection_credential(self, db):
        account = await _account(db)
        tenant = await _tenant(db, name=f"S {_suffix()}", slug=f"s-{_suffix()}")
        await _membership(db, user=account, tenant=tenant)
        session_token = create_platform_account_token(
            user=account, tenant=tenant, tenant_role="member"
        )

        assert validate_workspace_selection_token(session_token) is None

    async def test_selection_credential_is_not_an_api_bearer_token(self, db):
        account = await _account(db)
        tenant = await _tenant(db, name=f"T {_suffix()}", slug=f"t-{_suffix()}")
        await _membership(db, user=account, tenant=tenant)
        memberships = await list_active_memberships(db, user=account)
        selection_token = create_workspace_selection_token(
            user=account, memberships=memberships
        )

        # The platform-account validator (the API tier for these tokens) refuses
        # it: no ``platform_account`` marker, no tenant binding, purpose set.
        assert validate_platform_account_token(selection_token) is None


class TestSelectWorkspaceMembership:
    async def test_matches_normalized_slug_and_rejects_foreign_workspace(self, db):
        account = await _account(db)
        suffix = _suffix()
        member = await _tenant(db, name=f"M {suffix}", slug=f"member-{suffix}")
        other = await _tenant(db, name=f"O {suffix}", slug=f"other-{suffix}")
        await _membership(db, user=account, tenant=member)

        memberships = await list_active_memberships(db, user=account)

        chosen = select_workspace_membership(memberships, f"  MEMBER-{suffix} ")
        assert chosen is not None
        assert chosen.tenant_id == member.id
        assert select_workspace_membership(memberships, f"other-{suffix}") is None
        assert select_workspace_membership(memberships, None) is None
        assert normalize_workspace("   ") is None
