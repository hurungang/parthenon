"""Focused end-to-end flow test for platform-user-password-reset (Phases 3/5/6).

Runs against the REAL development database and the REAL FastAPI app (ASGI),
then removes every row it created.  Not a unit test — a one-off verification
script, per AGENTS.md temporary-script guidance.

Covers:
- request -> redeem -> old token rejected / new sign-in works;
- stale-generation rejection through the auth middleware (CC tier);
- CC-internal platform-token validation route used by Communication Hub;
- change flow: 400 (not 401) for a wrong current password, re-minted token
  validates, the pre-change token stops validating;
- non-enumerability of unknown vs known addresses, federated disclosure.

Usage:  cd backend && ../.venv/bin/python ../scripts/test-password-reset-flow.py
"""
from __future__ import annotations

import asyncio
import uuid
from unittest.mock import patch

import httpx
from sqlalchemy import delete, select

from app.api.v1.auth_password import _resolve_account_by_sub
from app.api.v1.internal.platform_token import (
    PlatformTokenValidateRequest,
    validate_platform_token_internal,
)
from app.db.models.identity import Identity
from app.db.models.password_reset_request import PasswordResetRequest
from app.db.models.platform_email_delivery import PlatformEmailDelivery
from app.db.models.platform_user import EmailStatus, PlatformUser
from app.db.models.tenant import Tenant, TenantRole, TenantStatus
from app.db.models.tenant_audit_event import TenantAuditEvent, TenantAuditEventType
from app.db.models.tenant_membership import (
    TenantUserMembership,
    TenantUserMembershipStatus,
)
from app.db.session import AsyncSessionLocal
from app.main import create_app
from app.middleware.auth import validate_raw_token
from app.services.tenancy.platform_account_auth_service import (
    hash_password,
    platform_token_credential_generation,
)
from app.services.tenancy.platform_account_mail_service import (
    PasswordMailOutcome,
    PasswordMailResult,
    PlatformAccountMailService,
)
from app.services.tenancy.root_tenant import get_root_tenant_id

OLD_PASSWORD = "OldPass123"
NEW_PASSWORD = "NewPass456"

failures: list[str] = []


def check(label: str, condition: bool, detail: object = None) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}" + ("" if condition else f" -> {detail!r}"))
    if not condition:
        failures.append(label)


async def main() -> int:
    app = create_app()
    tag = uuid.uuid4().hex[:8]
    email = f"pwreset-flow-{tag}@example.invalid"
    federated_email = f"pwreset-fed-{tag}@example.invalid"

    async with AsyncSessionLocal() as db:
        root_id = await get_root_tenant_id(db)

    # A dedicated workspace for the seeded account: the root tenant already has
    # its own root membership (one root per tenant), and the account must own an
    # ACTIVE tenant with a root membership to sign in via /auth/login-password.
    tenant_slug = f"pwreset-{tag}"
    tenant_name = f"Password Reset Flow {tag}"
    print(f"root tenant id: {root_id} (used for audit attribution)")

    async def cleanup() -> None:
        async with AsyncSessionLocal() as db:
            users = (
                await db.execute(
                    select(PlatformUser.id).where(
                        PlatformUser.email.in_([email, federated_email])
                    )
                )
            ).scalars().all()
            subs = (
                await db.execute(
                    select(PlatformUser.sub).where(
                        PlatformUser.email.in_([email, federated_email])
                    )
                )
            ).scalars().all()
            for uid in users:
                await db.execute(
                    delete(PlatformEmailDelivery).where(
                        PlatformEmailDelivery.platform_user_id == uid
                    )
                )
                await db.execute(
                    delete(TenantAuditEvent).where(
                        TenantAuditEvent.target_resource == f"platform_user:{uid}"
                    )
                )
                await db.execute(
                    delete(PasswordResetRequest).where(
                        PasswordResetRequest.platform_user_id == uid
                    )
                )
                await db.execute(
                    delete(TenantUserMembership).where(
                        TenantUserMembership.user_id == uid
                    )
                )
                await db.execute(delete(PlatformUser).where(PlatformUser.id == uid))
            for sub in subs:
                await db.execute(delete(Identity).where(Identity.subject == sub))
            await db.execute(delete(Tenant).where(Tenant.slug == tenant_slug))
            await db.commit()

    try:
        # ── Seed: verified platform account with a root membership ─────────
        sub = f"platform_account:{uuid.uuid4()}"
        async with AsyncSessionLocal() as db:
            tenant = Tenant(
                name=tenant_name,
                slug=tenant_slug,
                status=TenantStatus.active,
            )
            db.add(tenant)
            await db.flush()
            tenant_id = tenant.id
            user = PlatformUser(
                sub=sub,
                email=email,
                display_name="Password Reset Flow",
                password_credential=hash_password(OLD_PASSWORD),
                email_status=EmailStatus.verified,
            )
            db.add(user)
            await db.flush()
            db.add(
                TenantUserMembership(
                    user_id=user.id,
                    tenant_id=tenant_id,
                    tenant_role=TenantRole.tenant_admin,
                    status=TenantUserMembershipStatus.active,
                    is_root=True,
                )
            )
            federated = PlatformUser(
                sub=f"platform_account:{uuid.uuid4()}",
                email=federated_email,
                display_name="Federated Only",
                password_credential=None,
                email_status=EmailStatus.verified,
            )
            db.add(federated)
            await db.commit()
            user_id = user.id

        captured: dict[str, str] = {}

        async def fake_send_reset_link(
            self, db, *, account, raw_token, ttl_minutes, request_id=None
        ):
            captured["token"] = raw_token
            captured["account_id"] = str(account.id)
            return PasswordMailResult(outcome=PasswordMailOutcome.sent)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            # ── Capability probe (public) ──────────────────────────────────
            r = await client.get("/api/v1/auth/password-reset/capability")
            check("capability 200", r.status_code == 200, r.text)
            check(
                "capability reports TTL",
                r.json().get("reset_link_ttl_minutes") == 30,
                r.json(),
            )
            check(
                "capability is public (no tenant header required under tenancy ON)",
                r.status_code == 200,
                r.status_code,
            )
            r = await client.post(
                "/api/v1/auth/password/change",
                json={"current_password": "x", "new_password": "y"},
                headers={"X-Tenant": tenant_slug},
            )
            check(
                "change endpoint still 401s unauthenticated",
                r.status_code == 401,
                (r.status_code, r.text),
            )

            # ── Sign in (generation 0) ─────────────────────────────────────
            r = await client.post(
                "/api/v1/auth/login-password",
                json={"email": email, "password": OLD_PASSWORD},
            )
            check("old password signs in", r.status_code == 200, r.text)
            old_token = r.json().get("access_token", "")
            claims, _ = await validate_raw_token(old_token)
            check("gen-0 token validates", claims is not None, claims)
            check(
                "gen-0 token stamped credential_version=0",
                claims and claims.get("credential_version") == 0,
                claims,
            )

            # ── Reset request: known address (captures the raw token) ──────
            with patch.object(
                PlatformAccountMailService, "send_reset_link", fake_send_reset_link
            ):
                known = await client.post(
                    "/api/v1/auth/password-reset/request", json={"email": email}
                )
            check("request (known) 200", known.status_code == 200, known.text)
            neutral = known.json()
            check(
                "request (known) is the neutral acknowledgement",
                neutral.get("status") == "acknowledged"
                and neutral.get("next_step") == "check_inbox",
                neutral,
            )
            check("raw token captured for redemption", bool(captured.get("token")))
            raw_token = captured["token"]

            # ── Reset request: unknown address → byte-identical body ───────
            unknown = await client.post(
                "/api/v1/auth/password-reset/request",
                json={"email": f"nobody-{tag}@example.invalid"},
            )
            check("request (unknown) 200", unknown.status_code == 200, unknown.text)
            check(
                "known and unknown bodies are identical",
                known.json() == unknown.json(),
                (known.json(), unknown.json()),
            )
            async with AsyncSessionLocal() as db:
                unknown_account = (
                    await db.execute(
                        select(PlatformUser).where(
                            PlatformUser.email == f"nobody-{tag}@example.invalid"
                        )
                    )
                ).scalar_one_or_none()
            check(
                "unknown address created no account and no reset row",
                unknown_account is None,
                unknown_account,
            )

            # ── Reset request: federated-only address ─────────────────────
            fed = await client.post(
                "/api/v1/auth/password-reset/request", json={"email": federated_email}
            )
            check("request (federated) 200", fed.status_code == 200, fed.text)
            check(
                "federated returns the documented identity-provider status",
                fed.json().get("status") == "use_identity_provider",
                fed.json(),
            )
            check(
                "federated acknowledgement is distinguishable",
                fed.json() != known.json(),
                fed.json(),
            )
            async with AsyncSessionLocal() as db:
                fed_user = (
                    await db.execute(
                        select(PlatformUser).where(PlatformUser.email == federated_email)
                    )
                ).scalar_one()
                fed_rows = (
                    await db.execute(
                        select(PasswordResetRequest).where(
                            PasswordResetRequest.platform_user_id == fed_user.id
                        )
                    )
                ).scalars().all()
            check("federated created zero reset rows", len(fed_rows) == 0, len(fed_rows))

            # ── Redeem: weak password leaves the token usable ─────────────
            weak = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw_token, "new_password": "short"},
            )
            check("weak password is 422", weak.status_code == 422, weak.text)
            check(
                "weak password code is weak_password",
                weak.json().get("detail", {}).get("code") == "weak_password",
                weak.json(),
            )
            async with AsyncSessionLocal() as db:
                still_pending = (
                    await db.execute(
                        select(PasswordResetRequest).where(
                            PasswordResetRequest.platform_user_id == user_id
                        )
                    )
                ).scalars().all()
            check(
                "weak password did not consume the token",
                len(still_pending) == 1
                and still_pending[0].status.value == "pending",
                [row.status for row in still_pending],
            )

            # ── Redeem: success (no session/token returned) ───────────────
            done = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw_token, "new_password": NEW_PASSWORD},
            )
            check("redeem 200", done.status_code == 200, done.text)
            body = done.json()
            check(
                "redeem returns no session/token",
                "access_token" not in body and "token" not in body,
                body,
            )
            check(
                "redeem bumps the generation to 1",
                body.get("credential_version") == 1,
                body,
            )
            check(
                "redeem reports email_status",
                body.get("email_status") == "verified",
                body,
            )

            # ── Old token invalidated through the middleware ──────────────
            claims, _ = await validate_raw_token(old_token)
            check("pre-reset token no longer validates", claims is None, claims)

            # ── Old password refused; new password signs in ───────────────
            r = await client.post(
                "/api/v1/auth/login-password",
                json={"email": email, "password": OLD_PASSWORD},
            )
            check("old password refused after reset", r.status_code == 401, r.text)
            r = await client.post(
                "/api/v1/auth/login-password",
                json={"email": email, "password": NEW_PASSWORD},
            )
            check("new password signs in after reset", r.status_code == 200, r.text)
            new_token = r.json()["access_token"]
            new_claims, _ = await validate_raw_token(new_token)
            check(
                "post-reset token validates at generation 1",
                new_claims is not None
                and new_claims.get("credential_version") == 1,
                new_claims,
            )

            # ── Reuse refused ─────────────────────────────────────────────
            reuse = await client.post(
                "/api/v1/auth/password-reset/redeem",
                json={"token": raw_token, "new_password": "Another123"},
            )
            check("reused token is 410", reuse.status_code == 410, reuse.text)
            check(
                "reused token code is reset_link_used",
                reuse.json().get("detail", {}).get("code") == "reset_link_used",
                reuse.json(),
            )

            # ── Change: wrong current password → 400, not 401 ─────────────
            headers = {"Authorization": f"Bearer {new_token}", "X-Tenant": tenant_slug}
            wrong = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": "WrongPass1",
                    "new_password": "Changed789",
                },
                headers=headers,
            )
            check(
                "wrong current password is 400 (not 401)",
                wrong.status_code == 400,
                (wrong.status_code, wrong.text),
            )
            check(
                "wrong current password code",
                wrong.json().get("detail", {}).get("code")
                == "invalid_current_password",
                wrong.json(),
            )

            # ── Change: weak new password → 422 ──────────────────────────
            weak_change = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": NEW_PASSWORD,
                    "new_password": "weak",
                },
                headers=headers,
            )
            check("weak new password is 422", weak_change.status_code == 422, weak_change.text)

            # ── Change: success re-mints this session ────────────────────
            changed = await client.post(
                "/api/v1/auth/password/change",
                json={
                    "current_password": NEW_PASSWORD,
                    "new_password": "Changed789",
                },
                headers=headers,
            )
            check("change 200", changed.status_code == 200, changed.text)
            change_body = changed.json()
            check(
                "change returns a re-minted token",
                bool(change_body.get("access_token")),
                change_body,
            )
            check(
                "change bumps the generation to 2",
                change_body.get("credential_version") == 2,
                change_body,
            )
            check(
                "change is account-wide with a note",
                change_body.get("account_wide") is True
                and bool(change_body.get("note")),
                change_body,
            )
            check(
                "change reports delivery + email_status",
                "delivery" in change_body and "email_status" in change_body,
                change_body,
            )

            minted = change_body["access_token"]
            minted_claims, _ = await validate_raw_token(minted)
            check(
                "re-minted token validates at generation 2",
                minted_claims is not None
                and minted_claims.get("credential_version") == 2,
                minted_claims,
            )
            stale_claims, _ = await validate_raw_token(new_token)
            check(
                "pre-change token no longer validates",
                stale_claims is None,
                stale_claims,
            )

            # ── CC-internal validation route (what CH calls) ─────────────
            check(
                "a token without the claim reads as generation 0",
                platform_token_credential_generation({}) == 0,
                platform_token_credential_generation({}),
            )
            async with AsyncSessionLocal() as db:
                valid = await validate_platform_token_internal(
                    PlatformTokenValidateRequest(token=minted), db
                )
                stale = await validate_platform_token_internal(
                    PlatformTokenValidateRequest(token=new_token), db
                )
                garbage = await validate_platform_token_internal(
                    PlatformTokenValidateRequest(token="not.a.jwt"), db
                )
                # A legacy token without the claim reads as generation 0.
                account = await _resolve_account_by_sub(db, sub)
                from app.core.config import get_settings
                from jose import jwt as jose_jwt
                import time as _time

                legacy_claims = {
                    "sub": account.sub,
                    "email": account.email,
                    "platform_account": True,
                    "tenant": tenant_slug,
                    "tenant_id": str(tenant_id),
                    "iat": int(_time.time()),
                    "exp": int(_time.time()) + 600,
                }
                legacy_token = jose_jwt.encode(
                    legacy_claims, get_settings().secret_key, algorithm="HS256"
                )
                legacy = await validate_platform_token_internal(
                    PlatformTokenValidateRequest(token=legacy_token), db
                )
            check(
                "internal route accepts the current-generation token",
                valid.valid is True and valid.claims is not None,
                valid,
            )
            check(
                "internal route rejects the stale-generation token",
                stale.valid is False
                and stale.reason == "stale_credential_generation",
                stale,
            )
            check(
                "internal route rejects a non-platform token",
                garbage.valid is False and garbage.reason == "invalid_token",
                garbage,
            )
            check(
                "internal route rejects a claim-less token whose implicit "
                "generation 0 is stale for this account",
                legacy.valid is False
                and legacy.reason == "stale_credential_generation",
                legacy,
            )

        # ── Audit events written ─────────────────────────────────────────
        async with AsyncSessionLocal() as db:
            events = (
                await db.execute(
                    select(TenantAuditEvent.event_type).where(
                        TenantAuditEvent.target_resource == f"platform_user:{user_id}"
                    )
                )
            ).scalars().all()
        seen = {event.value for event in events}
        check(
            "password_reset_requested audited",
            "password_reset_requested" in seen,
            seen,
        )
        check(
            "password_reset_completed audited",
            "password_reset_completed" in seen,
            seen,
        )
        check(
            "password_reset_failed audited (weak password attempt)",
            "password_reset_failed" in seen,
            seen,
        )
        check("password_changed audited", "password_changed" in seen, seen)
    finally:
        await cleanup()
        print("cleanup done")

    print()
    if failures:
        print(f"FAILURES ({len(failures)}):")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
