# Test Plan: Platform User Password Reset & Change

Scope: self-service password reset and signed-in password change for **platform-issued accounts only**
(email + password). Covers the new reset-request entity, the account credential-generation invalidation
point, the account-lifecycle mail path on the platform email integration, the public reset endpoints,
the authenticated change endpoint, throttling, audit, redaction, and cross-tenant/account-wide behaviour.
The plan maps to `prd.md` acceptance criteria and the scenarios in `tech-spec.md` / `implementation-plan.md`.

---

## Pre-Test Checklist (Database Change — `has_db_changes: true`)

This change adds the `PasswordResetRequest` entity, three `platform_users` columns
(`credential_version`, `password_changed_at`, `credential_invalidated_at`), and extends the
`TenantAuditEventType` enum. It does **not** extend the tenant notification `SourceType` enum —
password mail is recorded in the platform-scoped `PlatformEmailDelivery` (owned by
`platform-email-integration`). The schema **must** be current before any test layer runs.

- [ ] Confirm migration state matches the latest revision: `python -m alembic current` equals the newest
      file in `backend/alembic/versions/` (expected new head for this change).
- [ ] Apply migrations before running tests: `python -m alembic upgrade head` (from `backend/`).
- [ ] If `alembic current` is behind head, **do not** run tests until `upgrade head` succeeds.
- [ ] Verify the round trip on a scratch DB: `downgrade` one revision then `upgrade head` again succeeds.
- [ ] Test fixture/setup applies migrations so the test DB schema matches the migrated schema.
- [ ] Confirm application services are healthy (`/start-app`) before E2E and real-backend runs; a 500 on
      the new routes is almost always an unapplied migration.

Migration/schema verification is done with real database queries (e.g. `information_schema` /
reflection), not mocks, so a mocked suite cannot mask an unapplied migration.

---

## Test Strategy

Multi-layer, with the real database and real backend treated as the source of truth for a schema change.

1. **Backend unit tests** — token issuing, keyed digest determinism, expiry boundary, supersede logic,
   single-use consumption (including concurrent double-redeem), password-rule reuse, throttle derivation,
   mail composition and platform delivery evidence (no stored body), capability probe shape.
2. **Backend integration / API tests (real DB session)** — schema-effect verification (entity + columns +
   enum members actually present), non-enumerability of the request endpoint, the federated exception,
   per-source vs per-account throttling, redemption reason codes, generation-based session invalidation
   end to end through the auth middleware, the change endpoint, platform delivery-record evidence (no body,
   link or token in the persisted row), audit rows, cross-tenant/account-wide behaviour, and regression on
   register / login-password / platform JWT validation.
3. **Frontend component tests (Vitest)** — identical confirmation rendering, reset-link states
   (valid/expired/used/unusable/success), change form inline wrong-current-password refusal without logout,
   account-wide notice, federated and unavailable-email panels, i18n `t()` coverage.
4. **E2E (Playwright)** — full user flows against mocked routes for speed **and** at least one real-backend
   scenario (no mocks) labelled `Real Backend Integration - platform password reset`.
5. **Manual exploratory** — email-unavailable degradation, provider failure, platform email integration
   configure/test validation, and cross-workspace messaging.

All layers must pass for the feature to be considered tested; a single green layer is insufficient.

---

## Coverage Areas

| Area | Why it is critical |
|---|---|
| Reset-request entity + account credential fields (schema) | New storage must actually exist and behave; negative tests prove constraints. |
| Reset token lifecycle (single-use, TTL, supersede) | Core security promise; link reuse/supersede/expiry are the attack surface. |
| Non-enumerability of the request response | Account existence must not leak; the federated case is the one documented exception. |
| Throttling (per source visible, per account silent) | Abuse control must not become an enumeration oracle. |
| Session invalidation via credential generation | Reset must kill all sessions incl. the requester's; change must keep the acting one. |
| Password rules reuse | No second rule set or hashing scheme; rejections must be actionable and must not consume the token. |
| Account-lifecycle mail + delivery-log redaction | Token must never be persisted in the delivery body; honest send outcomes. |
| Email-unavailable / provider-failure degradation | Must be honest and non-enumerating; never a fake success. |
| Audit events (request, completed, failed, changed) | Security trail with `is_security_relevant`; no token material in details. |
| Cross-tenant / account-wide effect | Accounts span workspaces; one tenant must not act on or read another's account. |
| OIDC/federated refusal | Federated users must be routed to their provider, not offered a dead flow. |
| Regressions: register / login-password / platform JWT | The generation claim must not break existing sign-in or token validation. |

---

## Critical Scenarios (WHEN / THEN)

### Reset request & non-enumerability
- **WHEN** a reset is requested for an existing platform-issued account with email configured,
  **THEN** one `PasswordResetRequest` row is created (digest only, no plaintext token), the reset email is
  dispatched, and the response is the neutral acknowledgement.
- **WHEN** a reset is requested for an email that matches no account,
  **THEN** the status code, body wording and next step are identical to the platform-account case, and
  **no** reset row is created.
- **WHEN** a reset is requested for a federated-only address (account exists, no password credential),
  **THEN** the response is the explicit "continue with your identity provider" code (the documented
  exception), no email is sent, and **no** reset row is created.

### Token lifecycle
- **WHEN** a token is redeemed with a valid new password,
  **THEN** the request transitions `pending → consumed`, the credential is replaced, and the same token is
  refused on a second attempt with the `consumed` reason.
- **WHEN** a token is redeemed after the TTL has elapsed — tested at the exact boundary (just inside vs.
  just after `expires_at`), **THEN** the just-inside token succeeds and the just-after token is refused
  with `expired` and offered "request a new link".
- **WHEN** a newer reset is requested for the same account, **THEN** all prior `pending` requests become
  `revoked` with `is_superseded = true` and the older link is refused as `unusable`; exactly one request
  remains redeemable.
- **WHEN** an unknown/revoked/garbage token is presented, **THEN** it is refused as `unusable` without
  disclosing whether it ever existed.
- **WHEN** two redeems of the same token race, **THEN** exactly one succeeds and the other is refused
  (no double-consume, no half-applied credential).

### Throttling
- **WHEN** one source (IP) exceeds the request window, **THEN** an explicit 429 with a retry hint is
  returned regardless of whether the address has an account, and no mail is sent.
- **WHEN** one account exceeds its derived per-account limit, **THEN** the caller still receives the
  neutral confirmation with no second mail and no new redeemable row, and account existence is not
  leaked; the suppressed attempt is recorded in audit.

### Password rules on redemption
- **WHEN** a new password fails the existing policy, **THEN** the existing, specific field-level wording is
  returned **before** consumption and the token remains usable.
- **WHEN** a valid new password is submitted, **THEN** it is hashed with the existing scheme and
  `credential_version` advances by exactly one.

### After a successful reset
- **WHEN** a reset completes, **THEN** **all** sessions for the account are invalidated including the
  acting session, no session/token is returned (no auto sign-in), the old password is refused at
  login-password, the new password succeeds, and the password-changed notification email is sent.

### Authenticated change
- **WHEN** the current password is wrong, **THEN** the refusal is a 400-level code (**not** 401), the user
  is **not** signed out, nothing is written, and the acting session survives.
- **WHEN** the change succeeds, **THEN** a fresh token at the new generation is returned and validated, the
  acting tab stays signed in, every other session's older-generation token is refused on next request, the
  response states the change is account-wide, and the change-notice email outcome is reported honestly.

### Redaction
- **WHEN** a `password_reset` or `password_changed` mail is dispatched, **THEN** the persisted
  `PlatformEmailDelivery` row contains no token, no link, no digest and no recipient-specific secret
  (verified against the real stored row, not a mock); the record has no body column at all, and exactly
  one delivery row exists per attempt.

### Email unavailable / failure
- **WHEN** the platform email integration is not configured, disabled or failing, **THEN** the
  capability probe reports unavailable, request/change report `unavailable`, the user sees an honest,
  actionable message, and there is no fake success — while behaviour is identical for known and unknown
  addresses (no enumeration).
- **WHEN** the provider errors, **THEN** the outcome is `failed` (not success) and no provider
  credentials/secret leak into the response or the log body.

### Audit
- **WHEN** a request is made, a reset completes, a redemption fails (unusable/expired/reused/throttled), or
  a change succeeds, **THEN** the matching audit event is written with `is_security_relevant = true`,
  attributed to the root tenant, with actor = account holder (or `system` for unresolved failures), and
  no token/digest/link in the details.

### Cross-tenant / account-wide
- **WHEN** a platform account belonging to two workspaces changes its password,
  **THEN** the change applies account-wide (new password works in both workspaces) and both workspaces'
  sessions are invalidated as specified.
- **WHEN** a request is made from one tenant context to affect or read another tenant's account,
  **THEN** no tenant can trigger a reset or read reset state for another tenant's account; the reset path
  resolves the account unscoped without trusting a tenant header.

### Federated users
- **WHEN** a federated (OIDC) user calls the reset or change endpoints, **THEN** the endpoints refuse with
  the dedicated "managed by your identity provider" code and a clear message; the change surface is not
  offered to federated sessions.

### Regression
- **WHEN** the normal suites run, **THEN** register, login-password, and platform JWT validation (including
  legacy tokens without a generation claim reading as generation 0) still pass unchanged.

---

## Edge Cases & Risks

- **Migration not applied** → 500s on the new routes and "column does not exist"; caught by the pre-test
  checklist and real-DB integration tests.
- **Enum extension pitfalls** → the `TenantAuditEventType` value additions must not recreate existing
  types or fail downgrade; verify both `upgrade` and `downgrade` round trip.
- **Legacy token without generation claim** → must read as generation 0, not be rejected outright; otherwise
  every pre-existing session is force-logged-out at deploy.
- **No token-validity cache** → invalidation must take effect on the next request; assert there is no
  in-process cache keeping a stale token valid.
- **Timing side channel** → unknown vs known address should not produce a distinguishable timing branch in
  the ordinary path (federated exception excepted).
- **Throttle state derived vs stored** → per-account limiting derives from request history; ensure deleting/
  revoking rows or a burst does not break the derivation and does not leak existence.
- **Hub token validation** → Communication Hub must delegate to the CC internal validation route and hold no
  DB access; a stale-generation token on `/mcp*` must be refused, OIDC tokens unaffected.
- **Redaction regression** → a refactor that routes password mail through the tenant notification/log path
  (or adds a body column to the platform record) could persist the rendered body; the redaction assertion
  must run against the real persisted row.
- **Provider failure vs unavailable** → must be distinguished and never surfaced as success; provider
  credential leakage into responses/logs is a defect.
- **Change refusal status code** → wrong current password must never return 401 (frontend interceptor would
  log the user out).
- **Cross-workspace messaging** → account-wide effect must be communicated before the change; "silent"
  cross-workspace sign-out is a UX defect.
- **Concurrency** → parallel redeems and parallel new-request supersede must remain consistent (conditional
  write / row lock).

---

## Acceptance Criteria Checklist

Maps to PRD acceptance criteria.

**Self-service reset**
- [ ] Platform user can request a reset from sign-in and receive a reset email with no admin/support involvement.
- [ ] Confirmation is identical (wording, timing, next step) for a platform account and for an unknown address.
- [ ] Reset link works once; refused with a clear explanation and a route to a new link after use, after a
      newer request, or after expiry.
- [ ] After a successful reset the user is signed out everywhere including the current session; must sign in
      again; old password no longer works.
- [ ] Repeated requests are throttled with a "try again later" message naming the next step.
- [ ] A non-compliant new password is rejected with a specific, actionable message before acceptance.

**After reset or change**
- [ ] Reset invalidates every session including the acting one; no auto sign-in.
- [ ] Change invalidates every other session; the acting session stays signed in.
- [ ] The account's email receives a password-changed notification.
- [ ] The change is account-wide; the product says so before the change is made.

**Signed-in change**
- [ ] Change requires current + new password; wrong current password refused with a clear message.
- [ ] New password confirmation match is enforced before submission.
- [ ] Federated users are not offered the flow and are directed to their provider.

**Federated users**
- [ ] A federated user requesting a reset is told credentials are managed by their provider and how to reach
      it; no link and no generic confirmation; no reset row created.

**Email availability**
- [ ] Unconfigured/failed email yields an honest "could not be sent" message with what to do instead; never a
      fake success.
- [ ] Other product behaviour is unaffected when email is unavailable; only email-dependent steps degrade,
      visibly.

**Change-specific requirements (from tech-spec/implementation-plan)**
- [ ] New reset-request entity and account credential fields verified present with negative constraint tests.
- [ ] Platform delivery rows for both reset and change mail carry no body, link or token.
- [ ] All four audit events written with security relevance.
- [ ] No regression to register / login-password / platform JWT validation.

---

## Test File References

Paths follow `easyspec-config.yaml` `source.tests` (`backend/tests/`, `frontend/src/__tests__/`,
`e2e/tests/`). The files below were created/updated for this change. Backend integration tests run
against the real DB session fixture; the E2E suite includes a real-backend spec.

### Backend — new modules
- `backend/tests/services/test_platform_password_lifecycle_service.py` — token generation/high-entropy + keyed
  digest determinism + "raw token never persisted", 30-minute TTL boundary, supersede-on-new-request,
  single-use conditional consumption, password-rule reuse (weak candidate leaves the token usable),
  per-source visible throttle vs per-account silent throttle, generation bump +1 on reset/change, reset
  never writes `email_status`, and the four audit events (security-relevant, no token/digest/password).
- `backend/tests/api/v1/test_password_reset_api.py` — capability probe shape, byte-identical
  non-enumerability (known vs unknown vs silently throttled), federated exception (zero rows, no delivery),
  invalid email 422, per-source 429, redemption success (no session/token, `email_status` carried),
  expired/used/superseded/revoked 410, unknown 400, weak 422 leaving the token usable, federated 409,
  honest delivery outcome.
- `backend/tests/api/v1/test_password_change_api.py` — unauthenticated 401, wrong current password 400 (not
  401, no write), weak 422, federated 409, success re-mints a token at the new generation while the
  pre-change token fails, credential replaced + audit written.
- `backend/tests/services/test_credential_generation.py` — `credential_version` claim stamping/reading
  (absent→0, malformed→None), DB-aware validation (current/stale/legacy/missing account), reset invalidates
  the requester's own token, change keeps the re-minted acting token while other tokens fail, Control Center
  platform tier enforcement (`_try_platform_account_token`), and the internal validation route's answer shape.
- `backend/tests/communication_hub/test_platform_token_validation_cc.py` — CH delegates platform-token
  validation to Control Center and **fails closed** (unreachable/unconfigured/non-200/`valid:false`/missing
  claims all reject); platform-vs-OIDC routing hint and middleware dispatch.
- `backend/tests/services/test_platform_account_mail_path.py` (extended) — reset/change use
  `PlatformMailDispatcher` with consumers `password_reset` / `password_changed`; delivery rows contain no
  token/link/body; no `NotificationLog`/channel/group row is written; a mail failure never blocks a password
  change; reset never writes verification state; capability probe reflects derived availability.

### Backend — existing suites used for regression
- `backend/tests/test_tenant_registration.py` — register + login-password regression.
- `backend/tests/test_auth_middleware_full.py` — platform JWT validation incl. legacy no-generation tokens.
- `backend/tests/test_internal_endpoint_allowlist_coverage.py` — the new internal validation route's
  registration/allowlist.
- `backend/tests/services/test_email_verification_service.py`, `backend/tests/api/v1/test_email_verification_api.py`,
  `backend/tests/api/v1/test_signin_admission_gate.py` — verification interaction (reset never verifies).
- `backend/tests/test_platform_settings_service.py`, `backend/tests/services/test_platform_mail_dispatcher.py`,
  `backend/tests/services/test_platform_email_availability.py`,
  `backend/tests/services/test_platform_email_integration_service.py`,
  `backend/tests/api/v1/test_platform_email_integration_api.py` — platform email path the lifecycle mail rides.

### Frontend — component tests (Vitest)
- `frontend/src/__tests__/ForgotPasswordPage.test.tsx` — neutral confirmation (known/unknown identical),
  unavailable (never a fake success), throttled 429 panel, federated routing, invalid-address validation.
- `frontend/src/__tests__/ResetPasswordPage.test.tsx` — success clears the local session + stores no token,
  expired/used/superseded/revoked panels, missing-token unusable panel, weak-password retains the token,
  confirmation mismatch caught, unverified success shows the verification block + resend.
- `frontend/src/__tests__/ChangePasswordPage.test.tsx` — account-wide notice, inline wrong-current refusal
  with no sign-out, weak password, success stores the re-minted token + honest delivery outcome, federated.
- `frontend/src/__tests__/PasswordRulesChecklist.test.tsx` — rule indicators mirror the backend rule set.
- `frontend/src/__tests__/FederatedPasswordNotice.test.tsx` — provider-directed message + provider action.
- `frontend/src/__tests__/PasswordMailDeliveryNotice.test.tsx` — each outcome rendered honestly (no upgrade).
- `frontend/src/__tests__/LoginPage.passwordReset.test.tsx` — forgot-password link + deployment-level
  reset-mail availability note (added; the existing `LoginPage*.test.tsx` suites remain green).

### E2E — Playwright
- `e2e/tests/password-reset.spec.ts` — mocked-route full journey (request → neutral confirmation → open link
  → weak password blocked client-side → valid reset → signed out → continue to sign in) plus expired / used /
  missing-token panels.
- `e2e/tests/password-change.spec.ts` — mocked signed-in change: account-wide notice, success keeps the device
  signed in (re-minted token stored) with an honest delivery outcome, wrong current is inline with no
  sign-out, federated routed to the provider.
- `e2e/tests/password-reset.real-backend.spec.ts` — **`Real Backend Integration - password reset`**: a
  token-gated full journey (SMTP capture sink, never real email) request → capture token → redeem → old
  session/token rejected → new password signs in → signed-in change re-mints and invalidates others; plus a
  non-token-gated live smoke of the public reset contract (capability, non-enumerability, 422/400, 401).

### Not created (and why)
- A dedicated `test_password_reset_schema.py` was not added: schema liveness is proven against the real
  database by the migration check in the pre-test checklist and the real-backend smoke (a missing
  `platform_users.credential_version` / `password_reset_requests` would 500 the new routes). The existing
  `backend/tests/db/` migration pattern remains the reference for a future explicit schema test.
- A dedicated cross-tenant test file was not added: the reset path resolves the account unscoped by design
  (`execute_unscoped`), and the account-wide effect is exercised by the change + real-backend suites.
