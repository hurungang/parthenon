# Implementation Plan: platform-user-password-reset

## Overview

Implements self-service password reset and signed-in password change for **platform-issued accounts only** (email + bcrypt credential), on top of the existing platform-account auth tier, the platform email integration (`PlatformMailDispatcher` + `PlatformEmailDelivery`), and a new credential-generation invalidation point. Reset links are single-use, short-lived, hashed at rest and never persisted by the delivery record (which stores no body); account existence is never revealed (federated-only addresses are the one documented exception). The work is sequenced schema → token core → generation enforcement → mail path → public endpoints → change endpoint → frontend → tests → docs.

## Task Checklist

### Phase 1 — Data foundation

- [x] 1.1 — Add the `PasswordResetRequest` model with status/source enums
- [x] 1.2 — Export the new model from the models package
- [x] 1.3 — Add credential-generation and invalidation fields to `PlatformUser`
- [x] 1.4 — Extend `TenantAuditEventType` with the four password lifecycle events
- [x] 1.5 — ~~Extend notification `SourceType` with `password_reset` and `password_changed`~~ — **superseded by `platform-email-integration`**: password mail is carried by the platform-scoped `PlatformEmailDelivery` record (`consumer` vocabulary), the tenant `NotificationLog` source types stay unchanged.
- [x] 1.6 — Generate, review and apply the Alembic migration

### Phase 2 — Reset token core

- [x] 2.1 — Implement reset-token issuing (keyed hash at rest, TTL, supersede older requests)
- [x] 2.2 — Implement reset-token resolution and single-use consumption
- [x] 2.3 — Implement credential replacement that reuses the existing password rules
- [x] 2.4 — Implement reset throttling (per source visible, per account silent)

### Phase 3 — Credential generation enforcement

- [x] 3.1 — Stamp `credential_version` on platform-account tokens
- [x] 3.2 — Enforce the generation at Control Center token validation
- [x] 3.3 — Enforce the generation for token validation used by Communication Hub

### Phase 4 — Account-lifecycle mail on the platform email integration

- [x] 4.1 — ~~Designate the platform (root-tenant) account-lifecycle email channel via a platform setting~~ — **superseded — implemented via `PlatformMailDispatcher`**: no root-tenant channel designation, no platform setting key; mail rides the singleton platform email integration.
- [x] 4.2 — ~~Add a direct channel send that records a redacted delivery body~~ — **superseded — implemented via `PlatformMailDispatcher`**: the platform-scoped `PlatformEmailDelivery` record stores no body at all.
- [x] 4.3 — Compose the reset-link and password-changed messages
- [x] 4.4 — Surface real delivery outcomes (sent / unavailable / failed)
- [x] 4.5 — Expose the email-availability capability probe

### Phase 5 — Public reset endpoints

- [x] 5.1 — Add the non-enumerable reset request endpoint
- [x] 5.2 — Add the reset redemption endpoint
- [x] 5.3 — Allowlist the public paths and apply request limits
- [x] 5.4 — Record the reset request/completed/failed audit events

### Phase 6 — Authenticated change endpoint

- [x] 6.1 — Add the authenticated change-password endpoint with current-password verification
- [x] 6.2 — Keep the acting session signed in and record audit + notification

### Phase 7 — Frontend surfaces

- [x] 7.1 — Add i18n keys for all new copy
- [x] 7.2 — Add the password-reset API client module
- [x] 7.3 — Build the forgot-password page and its confirmation state
- [x] 7.4 — Build the reset-password page with valid/expired/used states
- [x] 7.5 — Build the signed-in change-password page
- [x] 7.6 — Build the shared password-rules checklist and federated notice
- [x] 7.7 — Add the forgot-password entry point to the sign-in page
- [x] 7.8 — Register the new routes and the account menu entry
- [x] 7.9 — Handle local session teardown after reset and token replacement after change

### Phase 8 — Tests

- [x] 8.1 — Backend unit tests for token issuing, hashing, expiry and password rules
- [x] 8.2 — Backend API tests for non-enumerability, throttling and the federated exception
- [x] 8.3 — Backend API tests for single-use redemption and session invalidation
- [x] 8.4 — Backend tests for the change endpoint and delivery-record redaction
- [x] 8.5 — Frontend tests for the three new surfaces

### Phase 9 — Documentation

- [ ] 9.1 — Apply the master product / architecture / data-model update instructions
- [ ] 9.2 — Document the operator obligation, honest degradation and administrator fallback
- [ ] 9.3 — Final consistency pass over change docs and master docs

---

## Phase 1 — Data foundation

### 1.1 — Add the `PasswordResetRequest` model with status/source enums

Create `backend/app/db/models/password_reset_request.py`. Entity holds: owning platform account reference, `token_reference` (opaque one-way digest — never the token), status enum (`pending`, `consumed`, `expired`, `revoked`), source enum (`sign_in_self_service`, `resend_link`, `operator_assisted`), coarse `request_context` string, `is_superseded` flag, `expires_at`, `consumed_at`, `revoked_at`, `created_at`. Add the expiry and supersede indexes needed for the per-account lookup and the token lookup, and a reverse relationship on `PlatformUser` only if it does not introduce a cascade that would delete audit-value history. Follow the declarative style used by the neighbouring tenancy models (UUID primary key, `DateTime(timezone=True)` timestamps, `func.now()` server default).

**Done when**: the model imports cleanly, the enums are typed Python enums, and the table definition contains no plaintext-token column.

### 1.2 — Export the new model from the models package

Register the new model and both enums in `backend/app/db/models/__init__.py` alongside `PlatformUser` and `TenantUserMembership`, re-exporting the names without adding them to `__all__` lists that do not exist.

**Done when**: `from app.db.models import PasswordResetRequest, PasswordResetStatus, PasswordResetSource` succeeds and the model is visible to Alembic autogenerate.

### 1.3 — Add credential-generation and invalidation fields to `PlatformUser`

Add `credential_version` (non-null integer, default `0`, monotonic), `password_changed_at` (nullable timestamp) and `credential_invalidated_at` (nullable timestamp) to `backend/app/db/models/platform_user.py`. Do **not** add a stored `is_federated` flag: federated-ness stays derived from the absence of `password_credential`, as the data model permits. Document in the model docstring that the generation is the account-wide session invalidation point and that no session rows are introduced.

**Done when**: the three columns exist on the model, the default is `0` so existing rows keep working, and no session entity was added.

### 1.4 — Extend `TenantAuditEventType` with the four password lifecycle events

Add `password_reset_requested`, `password_reset_completed`, `password_reset_failed` and `password_changed` to `TenantAuditEventType` in `backend/app/db/models/tenant_audit_event.py`. Keep `TenantAuditActorType` unchanged; the account holder uses `tenant_user`, system-initiated failures use `system`.

**Done when**: all four members exist and existing enum members are untouched.

### 1.5 — Extend notification `SourceType` with `password_reset` and `password_changed`

> **Superseded by `platform-email-integration`.** Password-lifecycle mail is carried
> by the platform-scoped `PlatformEmailDelivery` record (its `consumer` vocabulary
> already includes `password_reset` / `password_changed`). The tenant `NotificationLog`
> source types are **not** extended and no second delivery entity is introduced. No
> schema change is made here.

**Done when**: not applicable — superseded before implementation.

### 1.6 — Generate, review and apply the Alembic migration

Run autogenerate from `backend/`, then hand-review the migration as `AGENTS.md` requires: correct revision chain (on top of the platform email integration revision), enum declarations that do not attempt to recreate an existing type, no parameterized DDL statements, explicit value-addition handling for the audit enum only (the tenant notification `SourceType` is not extended), the explicit `credential_version = 0` backfill, and a reversible downgrade. Apply with `alembic upgrade head` and confirm with `alembic current`.

**Done when**: `alembic current` shows the new revision as head, the table and the three `platform_users` columns exist, and a downgrade/re-upgrade round trip succeeds on a scratch database.

## Phase 2 — Reset token core

### 2.1 — Implement reset-token issuing (keyed hash at rest, TTL, supersede older requests)

Create `backend/app/services/tenancy/platform_password_lifecycle_service.py` with a service that, for a resolved account: revokes every prior `pending` request (`revoked` + `is_superseded = true`), creates the new request with a keyed digest of a freshly generated high-entropy token in `token_reference`, sets `expires_at` to 30 minutes out, and returns the raw token **only** to the caller for the email body. Throttle state is read from prior request `created_at` values — no counter table.

**Done when**: a second request leaves exactly one redeemable row, the raw token never appears in the database, and the returned expiry matches the configured TTL.

### 2.2 — Implement reset-token resolution and single-use consumption

Add resolution that digests the presented token, looks the request up by `token_reference`, and decides between `valid`, `expired` (past `expires_at`), `consumed` (already redeemed) and `unusable` (revoked, superseded, unknown). Consumption is a conditional transition from `pending` to `consumed` that must not succeed twice under concurrency (compare-and-set on status or row lock). No request row, no digest and no token value may be logged.

**Done when**: unit tests show a token redeems once, a superseded token is refused, an expired token is refused with the expiry reason, and a concurrent double redeem yields exactly one success.

### 2.3 — Implement credential replacement that reuses the existing password rules

Add the credential-update path to the lifecycle service. It validates the candidate with the **existing** `validate_password_rules` and `hash_password` from `backend/app/services/tenancy/platform_account_auth_service.py` (no second hashing scheme, no duplicated rule set), replaces `password_credential`, increments `credential_version`, sets `password_changed_at`, and sets `credential_invalidated_at`. Return the field-level rejection reason so the endpoint can echo it verbatim.

**Done when**: a weak candidate is rejected with the existing wording, a valid candidate rehashes with bcrypt, and `credential_version` is exactly one higher than before.

### 2.4 — Implement reset throttling (per source visible, per account silent)

Two layers, deliberately different:

- **Per source (IP)**: an in-process sliding window mirroring the pattern already used by `_throttle_check` in `backend/app/services/tenancy/tenant_registration_service.py`; exceeding it returns an explicit 429 with a retry hint, independent of whether the address has an account.
- **Per account**: derived from the account's recent request history (for example a minimum interval plus an hourly cap); exceeding it creates no request row and sends no mail, but the caller still receives the neutral confirmation, because a visible per-account refusal would disclose that the account exists.

Record the suppressed attempt as an audit event so operators can see the abuse pattern.

**Done when**: a burst from one IP produces 429 with no mail, a burst for one account produces neutral 200 responses with no second mail, and neither path reveals account existence.

## Phase 3 — Credential generation enforcement

### 3.1 — Stamp `credential_version` on platform-account tokens

Add the account's current `credential_version` as a claim in `create_platform_account_token` in `backend/app/services/tenancy/platform_account_auth_service.py`, next to the existing `platform_account` marker and tenant claim. Tokens issued before this change carry no claim and must read as generation `0`.

**Done when**: a newly minted token carries the current generation, and a legacy token without the claim is treated as `0` rather than rejected outright.

### 3.2 — Enforce the generation at Control Center token validation

Add a DB-aware validation step used by the platform tier of `JWTAuthMiddleware` (`_try_platform_account_token` in `backend/app/middleware/auth.py`) that resolves the account by `sub` and rejects the token when the claim generation differs from the stored generation. Keep the synchronous signature/claim-only check for callers that cannot touch the database. There is no cached token validity to reconcile today — confirm that no cache is introduced.

**Done when**: after a reset or change, a token minted at the previous generation is rejected with the ordinary 401 path on the next request, and an unchanged account still validates.

### 3.3 — Enforce the generation for token validation used by Communication Hub

Communication Hub validates the platform-account token locally on its `/mcp*` surface (`backend/app/communication_hub/middleware/oauth_bearer_auth.py`) and must not gain database access. Add a Control Center internal validation route under the existing `/internal/auth` prefix that performs the generation check, and have the hub call it for tokens carrying the `platform_account` claim (OIDC tokens keep their current path). Internal calls use `internal_httpx_client`; no hand-built client, no tenant headers merged by hand.

**Done when**: a stale-generation token presented to the hub is refused, OIDC tokens are unaffected, and the hub still holds no database connection.

## Phase 4 — Account-lifecycle mail on the platform email integration

> **Historical note:** tasks 4.1 and 4.2 originally proposed a designated root-tenant
> notification channel and a `NotificationService.send_to_channel` helper. Both were
> superseded by `platform-email-integration` before implementation: mail is delivered by
> `PlatformMailDispatcher` and recorded in the platform-scoped `PlatformEmailDelivery`
> (no body, no `NotificationLog`, no root-tenant channel, no `send_to_channel`).
> 4.3–4.5 were implemented in `platform_account_mail_service.py` and
> `PlatformPasswordLifecycleService` on the dispatcher path.

### 4.1 — ~~Designate the platform (root-tenant) account-lifecycle email channel via a platform setting~~

Superseded. No platform setting key (such as `account_lifecycle_email_channel_id`) is added, and `PlatformSettingsService` is not extended. The operator configures the singleton **platform email integration** in platform settings; that integration is the only source of sender identity and credential for password mail.

**Done when**: not applicable — superseded before implementation.

### 4.2 — ~~Add a direct channel send that records a redacted delivery body~~

Superseded. Password mail does not go through `NotificationService`; `PlatformMailDispatcher` sends through the existing SMTP/SendGrid/Resend provider implementations and writes exactly one platform-scoped `PlatformEmailDelivery` row per attempt. That record has **no body column**, so the reset link/token can never be persisted as a second copy of the credential.

**Done when**: not applicable — superseded before implementation.

### 4.3 — Compose the reset-link and password-changed messages

Add `backend/app/services/tenancy/platform_account_mail_service.py`. It composes the reset message (containing the single-use link built from `settings.frontend_base_url` and the raw token) and the change notice (no link, no credential material), and sends both through `PlatformMailDispatcher` with consumers `password_reset` / `password_changed`. Compose from i18n-agnostic plain text; no user-supplied content is interpolated into the mail beyond the account's own address. No tenant is resolved and no root-tenant delivery attribution is written.

**Done when**: both message builders exist, the reset message is the only place the raw token appears, and every send is recorded as a platform delivery row with no body.

### 4.4 — Surface real delivery outcomes (sent / unavailable / failed)

Have the mail service and the endpoints distinguish the outcomes: `sent`, `unconfirmed` (the provider accepted but no terminal delivered evidence), `unavailable` (no integration, disabled, undecryptable credential, or unsupported provider family) and `failed` (provider error). `unavailable` and `failed` must never be reported to the user as a successful send. Map provider errors to `failed` without leaking provider credentials in the response or the recorded reason.

**Done when**: an unconfigured or disabled integration reports `unavailable` on both the request and the change path, a forced provider error reports `failed`, and neither case returns a success message.

### 4.5 — Expose the email-availability capability probe

Add a tiny public capability read (`GET /auth/password-reset/capability`) returning only whether account-lifecycle email is currently available (derived from the platform email integration) and the reset-link lifetime. It carries no account information, so it cannot be used to enumerate. The forgot-password page uses it to render the honest unavailable state before submission; the request endpoint also reports the same fact.

**Done when**: the probe answers without authentication, reflects the integration's derived availability, and returns no account-derived data.

## Phase 5 — Public reset endpoints

### 5.1 — Add the non-enumerable reset request endpoint

Add `backend/app/api/v1/auth_password.py` with a router under the existing `/auth` prefix. `POST /auth/password-reset/request` accepts an email address and always returns the same body and status for an unknown address and a platform account. It must: throttle per source, normalise the address with the existing helper, resolve the account unscoped, silently suppress on account throttle, create the request and send the mail when the account exists and mail is available, and never include a "found/not found" signal. The only documented exception is a federated-only address (an existing account with no password credential), which returns the explicit "use your identity provider" code and creates no request row.

**Done when**: known, unknown and federated addresses are covered by one handler; known and unknown are byte-identical; federated returns the documented distinct code; no row is created for unknown or federated.

### 5.2 — Add the reset redemption endpoint

`POST /auth/password-reset/redeem` accepts the raw token and the new password. It resolves the token, refuses unusable/expired/consumed tokens with a distinguishable reason code (so the UI can offer "request a new link"), enforces the existing password rules before writing, then consumes the token and replaces the credential. On success it returns no session and no token; the account is signed out everywhere by the generation bump.

**Done when**: a valid token sets the new password once and invalidates every session including the requester's; reused, superseded and expired tokens are refused with their reasons; a weak password is refused without consuming the token.

### 5.3 — Allowlist the public paths and apply request limits

Add the capability, request and redeem paths to `PUBLIC_PATHS` in `backend/app/middleware/auth.py` (they run before authentication) and confirm the tenant-resolution middleware bypass covers them. Apply slowapi per-IP limits to the router in the same style as the existing registration and sign-in routes.

**Done when**: all three paths work unauthenticated, an unauthenticated call to the change endpoint still 401s, and the per-IP limiter produces 429 rather than 500.

### 5.4 — Record the reset request/completed/failed audit events

Write `password_reset_requested` and `password_reset_completed` on the happy paths and `password_reset_failed` for unusable/expired/reused/throttled attempts, through `TenantAuditService`, actor resolved to the account (or `system` when unresolved), attributed to the root tenant, `is_security_relevant = true`. Details may include the request source and coarse context only — never the token, digest or link.

**Done when**: all three event types appear in the audit table for their scenarios and no audit detail contains token material.

## Phase 6 — Authenticated change endpoint

### 6.1 — Add the authenticated change-password endpoint with current-password verification

`POST /auth/password/change` (authenticated) accepts the current password and the new password. It resolves the caller's account, verifies the current password with the existing verifier, rejects a wrong current password with a **400-level** refusal (never 401, because the frontend interceptor treats 401 as session expiry and would log the user out), rejects a federated account with a dedicated "managed by your identity provider" code, and applies the existing password rules to the new one.

**Done when**: wrong current password returns the dedicated 400 code and changes nothing; federated accounts are refused with their code; a valid request replaces the credential and bumps the generation.

### 6.2 — Keep the acting session signed in and record audit + notification

After a successful change, mint a fresh platform token at the new generation for the acting session and return it, so the device that performed the change stays signed in while every other device's older-generation token stops validating. Record `password_changed` (security-relevant) and send the change notice, reporting the real delivery outcome. The response must state that the change is account-wide.

**Done when**: the returned token validates, a token captured before the change no longer validates, the audit row exists, and the response carries the delivery outcome and the account-wide note.

## Phase 7 — Frontend surfaces

### 7.1 — Add i18n keys for all new copy

Add the new strings to `frontend/src/i18n/locales/en.json` under the auth/account namespaces: entry point, request form, neutral confirmation, unavailable-email state, throttled state, reset form with rule labels, expired/used/invalid states, success copy, change form (including the account-wide notice and the other-sessions note), federated notice, and error codes surfaced from the API. No hardcoded UI strings.

**Done when**: every new component renders through `t()` and a scan finds no literal user-facing copy in the new files.

### 7.2 — Add the password-reset API client module

Create `frontend/src/api/passwordResetApi.ts` exposing typed calls for the capability probe, request, redeem and change operations, plus the response/error shapes. Use the shared `apiClient` so tenant header and auth injection keep working; the public calls simply carry no token.

**Done when**: all four calls are typed, no `any` is introduced, and the module matches the backend route shapes.

### 7.3 — Build the forgot-password page and its confirmation state

Create `frontend/src/pages/auth/ForgotPasswordPage.tsx` matching the prototype: back-to-sign-in, email field with validation, single primary action, and a confirmation panel whose wording and next step are identical for known and unknown addresses. Render the honest unavailable-email panel when the capability probe says mail is unavailable or the response says `unavailable`/`failed`; render the throttled panel with the retry hint on 429; render the federated panel when the server returns the identity-provider code. "Send another link" re-submits and therefore hits the throttle.

**Done when**: the page produces visually identical confirmations for known and unknown addresses, and each of the three degraded states is reachable and shows what to do next.

### 7.4 — Build the reset-password page with valid/expired/used states

Create `frontend/src/pages/auth/ResetPasswordPage.tsx`, reading the token from the query string. Valid state: new password + confirmation with client-side match checking and the shared rules checklist; submit is blocked until valid. Expired/used/unusable states: the reason-specific panel with "request a new link" and "back to sign in". Success state: "all sessions were signed out, including this one", the account-wide note and a continue-to-sign-in action. A missing token renders the unusable state rather than an error page.

**Done when**: all four states render from real server reason codes, the token is never written to storage, and success clears local session state.

### 7.5 — Build the signed-in change-password page

Create `frontend/src/pages/settings/ChangePasswordPage.tsx` matching the prototype's Settings/Security surface: account-wide notice that names the effect on other workspaces, current password, new password with rules checklist, confirmation with match checking, inline refusal for a wrong current password, and a success panel stating that other sessions were signed out and that this device stays signed in. Show the delivery outcome honestly instead of claiming the notification email arrived.

**Done when**: wrong current password renders inline without a logout, success replaces the stored token, and the page is unreachable for federated sessions.

### 7.6 — Build the shared password-rules checklist and federated notice

Create `frontend/src/components/auth/PasswordRulesChecklist.tsx` (length/letter/digit indicators driven by local state) and `frontend/src/components/auth/FederatedPasswordNotice.tsx` (identity-provider explanation, provider name when known, and the "go to your identity provider" action). Both are used by the reset and change pages to avoid divergent rule sets or copy.

**Done when**: both components are reused by at least two surfaces and reflect the backend rule set exactly.

### 7.7 — Add the forgot-password entry point to the sign-in page

Add a "Forgot password?" action to the platform password form in `frontend/src/pages/auth/LoginPage.tsx`, shown only when password sign-in is available (never for a blocked or sign-in-unavailable workspace), linking to the forgot-password route. Keep the existing federated/password distinction intact.

**Done when**: the link appears on the platform password form, is absent on blocked workspaces, and navigates to the new route.

### 7.8 — Register the new routes and the account menu entry

Add `/forgot-password` and `/reset-password` as public routes, `/check-email` and `/verify-email` as public routes (the latter two owned by `platform-email-integration`), and the change-password route `/settings/security` as a protected route in `frontend/src/app/AppRouter.tsx`; `/account` is the protected account surface. In `frontend/src/app/AppShell.tsx`, turn the avatar into a small menu offering "Account" and "Change password" (only when the session claims carry the platform-account marker) and "Sign out"; add the nav/i18n label.

**Done when**: all three routes resolve, the menu entry appears only for platform-issued sessions, and sign-out behaviour is unchanged.

### 7.9 — Handle local session teardown after reset and token replacement after change

On reset success, clear the stored access token, refresh token, id token and super-admin token and route to sign-in (no auto sign-in). On change success, store the returned token through the auth store so the in-memory claims and the `parthenon:access_token_refreshed` broadcast update. Ensure a 400 refusal on change does not trigger the global 401 logout path.

**Done when**: a completed reset leaves no usable local session, a completed change keeps the tab signed in with the new token, and a wrong current password keeps the user on the page.

## Phase 8 — Tests

### 8.1 — Backend unit tests for token issuing, hashing, expiry and password rules

Cover supersede-on-new-request, digest determinism, 30-minute expiry boundary, consumption idempotence, and reuse of the existing password rules. Assert the raw token is absent from every persisted field.

**Done when**: the new unit test module passes and a grep of the test assertions confirms no plaintext-token persistence is expected.

### 8.2 — Backend API tests for non-enumerability, throttling and the federated exception

Assert identical status and body for a platform account and an unknown address, identical behaviour under account throttling, explicit 429 for per-source bursts, and the distinct federated code with no request row created.

**Done when**: all assertions pass against a real database session, and the federated case is asserted to write zero request rows.

### 8.3 — Backend API tests for single-use redemption and session invalidation

Cover: token redeems once; second attempt refused; superseded token refused; expired token refused; a token minted before the reset no longer validates on a protected endpoint; the acting tab is signed out too (no token returned).

**Done when**: tests prove the generation bump invalidates old tokens end to end through the auth middleware.

### 8.4 — Backend tests for the change endpoint and delivery-record redaction

Cover wrong current password (no change, no 401), federated refusal, successful change returning a working token while the pre-change token fails, audit rows written, and the platform delivery record containing neither token nor link (it has no body column) for both reset and change mail.

**Done when**: the redaction assertion runs against the persisted delivery row, not a mock.

### 8.5 — Frontend tests for the three new surfaces

Add tests under `frontend/src/__tests__/` for identical confirmation rendering, each reset-link state, the change form's inline current-password refusal, and the federated/unavailable states.

**Done when**: the new tests pass with the JSON reporter and existing auth tests still pass.

## Phase 9 — Documentation

### 9.1 — Apply the master product / architecture / data-model update instructions

Apply the update instructions recorded in `prd.md`, `spec-change.md`, `architecture.md` and `data-model.md`: the multi-tenancy and foundation-platform product pages, the identity and multi-tenancy architecture module pages, deployment services/environment-variables, system overview, and the tenancy/operations data-model pages. Keep product docs business-level and data-model docs free of storage types.

**Done when**: every listed master file reflects the change and no implementation detail leaked into product pages.

### 9.2 — Document the operator obligation, honest degradation and administrator fallback

Document the platform email integration (configure + test in Platform Settings → Platform Email), what happens when it is missing, disabled or failing, and the administrator's fallback for a locked-out user (the runbook addition). Also document `FRONTEND_BASE_URL` as the one new variable used to build reset/verification links. Cross-reference the platform email integration documentation rather than inventing new email settings.

**Done when**: an operator can configure and test the integration from the documented steps and an administrator has a written fallback.

### 9.3 — Final consistency pass over change docs and master docs

Re-read `implementation-plan.md`, `tech-spec.md` and the change docs against the shipped code: confirm every referenced path exists, every named symbol is in the Code Reference Map, and no doc contains code, SQL or DDL.

**Done when**: the path check reports zero missing files and the two developer documents agree with each other and with the code.

## Completion Checklist

- [ ] Migration generated, reviewed and applied; `alembic current` is at head
- [ ] Reset requests persist only a keyed digest; no plaintext token anywhere at rest
- [ ] Reset link is single-use, 30-minute, and superseded by a newer request
- [ ] Known, unknown and federated addresses return their documented, distinct responses
- [ ] Reset revokes every session including the requesting one; change keeps the acting session
- [ ] `credential_version` enforced on Control Center and on the hub's platform-token path
- [ ] Password mail is delivered by `PlatformMailDispatcher` and recorded in `PlatformEmailDelivery` (no body, no `NotificationLog`)
- [ ] Missing or failing email is reported honestly as unavailable/failed, never as success
- [ ] Account-lifecycle mail is platform-scoped through the singleton platform email integration and operator-configured (no channel designation)
- [ ] All four audit event types are written with security relevance set
- [ ] Forgot, reset and change screens match the approved prototype and use `t()` for all copy
- [ ] Backend and frontend test suites pass with no new regressions
- [ ] Master product, architecture, data-model, deployment and operations docs updated
- [ ] Administrator fallback for unavailable email documented
