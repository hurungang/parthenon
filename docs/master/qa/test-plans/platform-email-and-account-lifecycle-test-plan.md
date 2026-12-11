# Platform Email & Account Lifecycle Test Plan

Covers the platform-owned email path and the account-lifecycle flows that ride on it: the
platform email integration (its own entity, platform-scope credential envelope, derived
availability, delivery record and test send), email verification as a **hard admission gate** at
self-serve registration, and self-service password reset / signed-in password change for
**platform-issued accounts only**.

Built from `platform-email-integration` and `platform-user-password-reset`. Identity/tenancy
interactions live on [Identity & Auth](identity-test-plan.md) and [Multi-Tenancy](multi-tenancy-test-plan.md);
tenant notification channels are a separate boundary and are covered by the assistant/notification
coverage.

Index: [QA documentation](../../qa/README.md)

## Scope

**In scope**

- Platform email integration (singleton per deployment): provider families (SMTP relay, SendGrid,
  Resend) reusing the existing provider classes; sender identity; platform-scope (tenant-less)
  credential envelope; credential preservation on update; derived four-state availability; test
  send; platform delivery record (append-only, metadata-only); disable/remove; delivery-record
  filters/paging; platform settings surface (React Query invalidation, no manual reload).
- Registration availability gate: self-serve registration is offered **only** when the integration
  can send; when it cannot, registration is refused **before any write** with one
  deployment-level message.
- Verification hard gate: a self-serve registration creates the account, workspace and root
  membership in one commit but returns **no access token and no session**; an `unverified`
  platform account cannot sign in and has no usable workspace. There is no advisory/dismissible
  "continue anyway" state.
- Sign-in admission gate: correct password for an unverified account → distinct
  `email_not_verified` refusal with resend and no session; wrong password stays generic (no
  enumeration oracle); federated accounts bypass the gate.
- Verification token lifecycle: keyed one-way digest, single use, 24-hour TTL, supersede on resend,
  throttle window, terminal result panels, `POST /auth/verification/confirm` working without a
  session or tenant header.
- Password reset/change: new reset-request entity, token lifecycle (single use, TTL, supersede),
  non-enumerability, per-source vs per-account throttling, password-rule reuse,
  `credential_version` session invalidation, authenticated change (wrong current password is 400,
  not 401), account-wide effect, federated refusal.
- Mail carriage: reset and password-changed mail delivered through the platform dispatcher,
  recorded as `PlatformEmailDelivery`, never through a tenant channel/log.
- Audit events (integration lifecycle, test send, verification request/completion, reset/change)
  with no credential, body, link or token material.
- Schema: four new platform-email tables, two `platform_users` email-status columns,
  `PasswordResetRequest`, three `platform_users` credential columns, enum extensions,
  grandfathering backfill of pre-existing accounts as `verified`.

**Out of scope**

- Tenant notification channels/recipients and their delivery logs (separate module; platform mail
  must never create or read them).
- OIDC/federated credential management, workspace selection and the chooser (see
  [Identity & Auth](identity-test-plan.md)).
- MCP hub, agent runtime and Communication Hub surfaces — they expose no platform email endpoint
  and hold no credential (asserted, not exercised).

---

## Test Strategy

| Layer | Approach | Real vs stubbed |
|---|---|---|
| **Backend unit / service** | Provider-family validation, credential preserve/replace, property reconciliation, availability precedence (all rules + tie-break + scope isolation), token digest determinism and purpose separation, expiry/throttle derivation, dispatcher outcome mapping, secret round-trip and AAD record binding, audit payload shape, gate decisions | Pure in-process; no real mail |
| **Backend API / integration (real DB session)** | Route CRUD + ordering, test send, delivery filters, permission guards, schema constraints, migration backfill, refusal-before-write, admission refusal with no token minted, write-side effects asserted against real rows | Real handlers + migrated schema; provider stubbed at the boundary |
| **Frontend component (Vitest)** | Availability states, dialog populate/preserve/validate, test-send outcomes, delivery table, remove/disable confirmation, check-email / verify result panels, blocked sign-in, reset/change forms, i18n `t()` coverage, cache-invalidation assertions | React Query harness with mocked API |
| **E2E (Playwright)** | Operator and visitor journeys with mocked routes, plus one **real-backend** scenario per area (`Real Backend Integration - platform email`, `Real Backend Integration - password reset`) using a local capture sink | Mocked for speed; one unmocked variant per area |
| **Manual** | First-run operator walkthrough (<10 min), provider-failure reproduction, email-down degradation across all dependents, tenancy on/off parity | Real stack |

**Hard rule:** all automated layers stub the provider boundary (SMTP/SendGrid/Resend provider
contract or an outbound double). No test sends real email. The real-backend variants use a stub
provider / local capture mailbox so the real HTTP + migrated-database path is exercised without
outbound mail.

All layers must pass 100% before the feature is considered tested.

---

## Coverage Areas

| Area | Why critical |
|---|---|
| Integration CRUD (create/read/update/disable/remove/recreate) | The single sender every lifecycle message depends on |
| Credential protection (platform scope, secret registry, configured indicator) | A copy of the database must reveal nothing usable |
| Credential preservation on update (omit → keep, supply → replace, never echoed) | The most common secret-handling regression; silent wiping breaks mail with no error |
| Derived availability precedence (four states, no stored status) | "Configured" must never render as "working" |
| Test send (success/failure → status move, one attempt row) | The operator's only proof the integration works |
| Provider reuse seam without tenant channel/log rows | Reuse must not smuggle platform mail into tenant-owned tables |
| Platform delivery record (append-only, metadata only, survives removal) | "Did it send, and why not?" must be answerable and must never hold body/link/token/credential |
| Route ordering (`/platform/settings/email-integration` vs `/platform/settings/{key}`) | A swallowed route blocks the whole capability |
| Permissions & tenant isolation; tenancy on/off parity | Tenant admins must learn nothing; platform mail must not depend on `multi_tenancy_enabled` |
| Registration availability gate (refuse before any write) | Offering sign-up that cannot complete strands accounts; a pre-check write leaks ghost accounts |
| No-session registration outcome | A token here hands an unverified account a workspace |
| Sign-in admission gate (`email_not_verified`, no token) | The single enforcement point for "unverified cannot use the workspace" |
| Verification token lifecycle (digest, single use, TTL, supersede, throttle) | Core security surface for confirming the address |
| Verification result states + non-enumerability + no session | Already-used / expired / superseded / unknown tokens must be honest and never re-admit |
| Reset/change token lifecycle, throttling, password rules | Core account-security promise |
| Reset/password-changed mail carriage + non-bypass + identical neutral confirmation | Non-enumeration is a product requirement; a reset must not launder an unverified account into a session |
| Session invalidation via `credential_version` | Reset kills all sessions; change keeps the acting one and invalidates the rest |
| Audit (actor, time, outcome; zero credential material) | Compliance trail without becoming a disclosure surface |
| Frontend state management (React Query invalidation, no session on verification paths) | Stale cards after a dialog and a stored verification token are classic defects |
| i18n (`t()` coverage for every new string) | Project convention: no hardcoded copy |
| Migration & schema constraints (real DB, grandfathering) | A mocked suite passes while production is unmigrated or while every pre-existing user is locked out |

---

## Critical Scenarios

### Platform email integration
- **WHEN** a platform admin saves a complete SMTP / SendGrid / Resend configuration **THEN** exactly one integration row exists, property rows match the submitted keys, and availability reads `configured_unverified` with provider family, sender address and a `configured` credential indicator.
- **WHEN** a save omits a required field or supplies an invalid address/port/unknown key **THEN** a specific field-level message returns, nothing is persisted and no half-configured row is left.
- **WHEN** the integration is reopened **THEN** every non-secret setting is pre-populated, the credential field is blank and marked `configured`, and no ciphertext or length appears anywhere in the payload.
- **WHEN** an update omits the credential **THEN** the stored value is preserved and availability is not reset by the omission; **WHEN** a new credential is supplied **THEN** it replaces the old one and only the `configured` indicator is returned.
- **WHEN** the provider family or sender identity changes **THEN** health facts reset to `configured_unverified`; a non-identity edit does not falsely reset a proven `working` state.
- **WHEN** the admin disables after confirmation **THEN** configuration and credential are retained, the derived state reads not configured, dependent surfaces say so honestly, and re-enabling restores the previous configuration.
- **WHEN** the admin removes after confirmation **THEN** the row and its property rows are deleted, the surface reads not configured, historical delivery rows survive with `integration_id` nulled, and a brand-new integration can be created (true removal).
- **WHEN** create/update/disable/remove completes in a dialog **THEN** platform settings reflects it without a page reload.

### Credential protection
- **WHEN** the database is read directly **THEN** the credential column holds only envelope ciphertext — no plaintext, prefix or recoverable value.
- **WHEN** the vault round-trips a value under the platform scope (null tenant id) **THEN** it decrypts correctly and a ciphertext from one property record fails to decrypt as another (AAD binding).
- **WHEN** a value is encrypted, decrypted, saved or sent **THEN** no log, error, audit detail, delivery record or API response contains the value, a fragment, a hash or its length.
- **WHEN** the verification reset/verification digest location is registered **THEN** it is classed as hashed (one-way), never as envelope-encrypted.

### Derived availability
- **WHEN** no integration exists **THEN** availability is `not_configured` and the read is a well-formed view (HTTP success).
- **WHEN** a row exists and is enabled with no terminal attempt (or only `pending`) **THEN** availability is `configured_unverified` — never `working`.
- **WHEN** the latest terminal attempt succeeded **THEN** availability is `working` with the latest success time; **WHEN** it failed **THEN** it is `failing` with the time and the provider reason surfaced.
- **WHEN** an integration is disabled but has a past success **THEN** it reads not configured (disabled short-circuit wins before send history).
- **WHEN** a success and a failure share an equal terminal timestamp **THEN** the state reads `failing` (conservative tie-break).
- **WHEN** attempts recorded with a null integration reference exist **THEN** they do not taint a newly created integration.
- **WHEN** the settings surface and a visitor-facing email step read availability in the same deployment state **THEN** they report the same derived fact.

### Test send & delivery record
- **WHEN** a test is sent against a working integration **THEN** exactly one message is dispatched, exactly one `test_send` delivery row closes `delivered`, `last_tested_at` advances and availability moves to `working`.
- **WHEN** the provider rejects the test **THEN** failure plus the provider reason is reported, one row is `failed`, the reason is stamped, availability reads `failing`, and no success copy appears.
- **WHEN** a test is attempted against a not-configured or disabled integration **THEN** it is refused with the honest message, no send occurs and no `delivered` row is written.
- **WHEN** any consumer (`registration_verification`, `password_reset`, `password_changed`, `test_send`) completes **THEN** exactly one row records consumer, recipient, sender identity, outcome and timestamps — with no body, subject, link, token or credential.
- **WHEN** the recipient has no platform account **THEN** the row is still recorded with a null account reference.
- **WHEN** delivery rows are read through the API **THEN** newest-first ordering, consumer/status/date filters and paging behave, and no row contains content.
- **WHEN** the integration is removed **THEN** past rows remain listable with a nulled integration reference.

### Provider reuse & dispatch boundary
- **WHEN** a platform send occurs **THEN** it resolves no tenant, tenant setting or tenant credential, creates no `NotificationChannel`/`ChannelProperty`/group mapping/`NotificationLog` row, and succeeds with no tenant context at all.
- **WHEN** decryption fails, the provider raises/times out, or the family is unknown **THEN** the dispatcher returns a typed outcome and never raises into the caller, with no silent retry into a false success.
- **WHEN** a send is attempted with no integration configured **THEN** an attempt row with a null integration reference is recorded and no current integration's availability is affected.

### Registration gate & admission
- **WHEN** the integration is configured, enabled and not known-failing and a visitor registers **THEN** account + workspace + root membership commit in one transaction, the account starts `unverified`, exactly one `registration_verification` attempt is recorded, and the response is a verification-required result carrying **no access token and no session**.
- **WHEN** the integration is not configured, disabled, or derivably failing **THEN** registration is refused **before any write** with one deployment-level message and no account/tenant/membership/request row.
- **WHEN** two visitors attempt registration on the same unavailable deployment **THEN** both get the same status, message and next step.
- **WHEN** the account commits but the verification send fails **THEN** the account exists and stays `unverified`, the response says the message could not be sent (never "sent"), one attempt is recorded `failed`, a resend is offered, and no session is returned.
- **WHEN** the correct password is submitted for an `unverified` account **THEN** sign-in is refused with `email_not_verified`, offers a resend, mints no token and exposes no workspace/tenant detail.
- **WHEN** an incorrect password is submitted **THEN** the failure stays generic with no verification detail and no resend affordance.
- **WHEN** a verified account signs in **THEN** it succeeds normally; after a verification the next sign-in succeeds (no cached refusal).
- **WHEN** a federated account signs in **THEN** the gate does not apply and no platform verification mail is produced.

### Verification token lifecycle
- **WHEN** a verification request is issued **THEN** only a keyed one-way digest is stored (unique), and the raw token appears only in the outbound link.
- **WHEN** a token is redeemed **THEN** the request moves `pending → used` **and** the account becomes `verified` with `email_verified_at` stamped in one transaction; a partial failure rolls both back and the token stays redeemable.
- **WHEN** a valid redemption completes **THEN** no session or token is issued and the UI says "you can now sign in".
- **WHEN** two redemptions race **THEN** exactly one succeeds (conditional write).
- **WHEN** a token is presented just after the 24-hour boundary **THEN** it is refused as expired with a route to request a new link.
- **WHEN** a newer request is issued **THEN** prior pending requests become superseded and at most one is redeemable.
- **WHEN** an unknown token is presented **THEN** it is refused as unknown without disclosing whether a request existed.
- **WHEN** a link for an already-verified account is reopened **THEN** "already verified" is reported with no write and no session.
- **WHEN** a resend is requested inside the throttle interval or beyond the window cap **THEN** a retry hint is returned, nothing is sent and no new redeemable request is created.
- **WHEN** `POST /auth/verification/confirm` is called with only a token **THEN** it works without a session, without `X-Tenant`, and without workspace context, while status/request still require authentication.
- **WHEN** pre-existing accounts are read after migration **THEN** they are `verified` with `email_verified_at` set and can sign in; new registrations start `unverified`.

### Password reset & change
- **WHEN** a reset is requested for an existing platform account **THEN** one `PasswordResetRequest` row is created (digest only) and the neutral acknowledgement is returned.
- **WHEN** a reset is requested for an unknown address **THEN** status, wording and next step are identical and no row is created.
- **WHEN** a reset is requested for a federated-only address **THEN** the explicit "continue with your identity provider" code is returned, no mail is sent and no row is created.
- **WHEN** a token is redeemed with a valid new password **THEN** `pending → consumed`, the credential is replaced, `credential_version` advances by one, and a second attempt is refused as `consumed`.
- **WHEN** a token is presented just after its TTL **THEN** it is refused as `expired`; a superseded/revoked/unknown token is refused as unusable without disclosure.
- **WHEN** one source exceeds the request window **THEN** an explicit 429 with a retry hint is returned regardless of account existence; per-account limits stay silent (neutral confirmation, no second mail, audited).
- **WHEN** a new password fails the policy **THEN** the existing field-level wording is returned **before** consumption and the token remains usable.
- **WHEN** a reset completes **THEN** all sessions are invalidated including the acting one, no session/token is returned, the old password is refused, the new password succeeds, and the password-changed notice is sent.
- **WHEN** the current password is wrong on the change endpoint **THEN** a 400-level code returns (never 401), the user is not signed out, nothing is written.
- **WHEN** a change succeeds **THEN** a fresh token at the new generation is returned and validated, the acting tab stays signed in, other sessions' older-generation tokens are refused, the response states the change is account-wide, and the notice outcome is reported honestly.
- **WHEN** a reset completes on a still-unverified account **THEN** the credential is replaced and sessions invalidated as before, but `email_status` is not written and sign-in stays blocked with `email_not_verified`.
- **WHEN** reset/change mail is dispatched **THEN** the persisted delivery row contains no token, link, digest or body, and exactly one row exists per attempt.
- **WHEN** the report is inspected **THEN** all four audit events (request, completed, failed, changed) are written with security relevance and no token/digest/link.

---

## Edge Cases & Risks

| Risk | Guard |
|---|---|
| Singleton race on two concurrent first saves | Unique singleton constraint test + convergence on one row |
| Missing/duplicated secret-registry location (plaintext storage) | Registry structural test + round-trip test both mandatory |
| Property reconciliation wiping an omitted secret | Preserve-on-omit test (mandatory) |
| Migration backfill failure (nagging users or NOT NULL violation) | Grandfathering asserted against real pre-existing rows |
| Route shadowing by `/platform/settings/{key}` | Dedicated read test for `/platform/settings/email-integration` |
| Email-down degradation producing a 500 or a false "sent" | Every failure mode exercised through the caller |
| Cached availability showing stale `working` | Availability read fresh after a failed send; no cache |
| Provider timeout/exception raising into the caller | Provider stub that raises and one that stalls; no partial/double row |
| Token replay / concurrent redemption | Conditional `pending → used` write under a racing pair and after supersede |
| Availability tie-break over-reporting health | Explicit equal-timestamp failure test |
| Frontend stale card after a dialog | Mutation invalidates the integration/verification query — no page reload |
| Secret leakage through provider error text | Failure-reason redaction asserted on the record and the response |
| Tenant-visible leakage of the platform integration | Cross-surface sweep: no tenant channel/settings lists it |
| Unverified treated as advisory (product defect) | Gate asserted at sign-in and on a representative workspace endpoint |
| Token minted on a registration/confirm response | Absence of any token/session artifact asserted on every such response |
| Gate/availability drift between operator and visitor views | One deployment state read from both surfaces |
| Sign-in oracle widening | Wrong password stays generic; refusal reveals no workspace/tenant detail |
| Reset laundering the gate | Reset on unverified leaves sign-in blocked |
| Legacy token without a `credential_version` claim | Reads as generation 0 (no mass logout at deploy) |
| In-process token-validity cache | Invalidation effective on the next request |
| Change refusal returning 401 (frontend interceptor logs out) | Status-code assertion on wrong current password |

---

## Acceptance Criteria Checklist

**Platform email integration**
- [ ] One integration can be configured with an already-supported family and sender identity; invalid/missing input is rejected with no half-configured state.
- [ ] Save shows provider family, sender address, `configured` credential indicator and availability.
- [ ] Reopening pre-populates non-secret settings; leaving the credential blank preserves it; a replacement is never echoed.
- [ ] A test send answers sent/failed with the provider reason on failure and updates status + last-test time.
- [ ] Disable/remove after confirmation leaves the surface not configured; a new integration can be configured from scratch; parent surface refreshes without a reload.
- [ ] No response, screen, export, log, error, audit entry or delivery record ever contains a credential value.
- [ ] Availability reports exactly one of four states; "configured" is never shown as "working"; a failure moves it to failing until a later success.
- [ ] Every attempt is recorded once with consumer, recipient, outcome, timestamp and failure reason — never a credential, body, link or token.
- [ ] Tenant admins/users cannot see or change platform email; attempts are refused revealing nothing.
- [ ] The integration works with multi-tenancy on and off; no tenant notification channel is consulted.

**Verification & admission**
- [ ] Self-serve registration creates account + workspace + membership but issues **no session**; the account starts unverified and the visitor is directed to check email.
- [ ] Unverified blocks sign-in with `email_not_verified` + resend; wrong password stays generic.
- [ ] Registration is unavailable (one message, no account) when the integration cannot send.
- [ ] A post-commit send failure is reported honestly, the account stays unverified, resend offered on both surfaces.
- [ ] Resend is throttled with a "try again later" next step.
- [ ] A verification link works once; used/newer/expired links are refused with a route to a new one.
- [ ] Successful verification enables sign-in and performs no sign-in itself; reopening reports already verified with no effect.
- [ ] Repeated requests never create a second account/workspace and never invalidate the existing one.
- [ ] IdP users receive no platform verification mail and are unaffected by the gate.
- [ ] Existing accounts are grandfathered verified and can sign in.

**Password reset & change**
- [ ] A platform user can request a reset from sign-in and gets mail with no admin involvement.
- [ ] Confirmation is identical for a known and an unknown address.
- [ ] Reset links are single-use, expiring, and superseded by a newer request.
- [ ] A successful reset signs the account out everywhere, returns no session, and the old password fails.
- [ ] Repeated requests are throttled with a next step.
- [ ] A non-compliant password is rejected with specific wording before acceptance.
- [ ] A change requires current + new password; a wrong current password is refused without sign-out; the new confirmation must match.
- [ ] A change invalidates every other session, keeps the acting one, is account-wide, and says so before the change.
- [ ] A password-changed notice is sent and its failure outcome is reported honestly without blocking the change.
- [ ] Federated users are directed to their provider and offered no dead flow.

**Schema & regression**
- [ ] New entities/columns/enums are present with negative constraint tests against a real database; downgrade/upgrade round-trips.
- [ ] No regression to register, login-password or platform JWT validation (legacy tokens read as generation 0).
- [ ] Communication Hub delegates platform-token validation to Control Center and fails closed.

---

## Test File References

All paths verified present. Backend integration suites run against a real database session; schema
assertions use real PostgreSQL queries/reflection.

### Backend — unit / service
- `backend/tests/core/test_platform_email_secrets.py` — platform-scope round trip, null tenant, AAD cross-record rejection, loud unregistered/hashed-location failure, no secret logging
- `backend/tests/core/test_secret_registry.py` — platform-scope envelope location, no duplicates, digest not envelope
- `backend/tests/services/test_platform_email_integration_service.py` — per-family validation, preserve/replace, health reset, singleton upsert, property reconciliation, disable, removal retaining delivery rows, audit
- `backend/tests/services/test_platform_email_availability.py` — four states, disabled short-circuit, latest-terminal-wins, tie-break, null-integration attempts, success clearing reason, resolver agreement, registration predicate
- `backend/tests/services/test_platform_mail_dispatcher.py` — family → provider class, property adaptation, one send/recipient/row, no tenant notification rows, typed failure outcomes, log redaction
- `backend/tests/services/test_email_verification_service.py` — digest determinism and purpose separation, supersede, 24h expiry, single use, transactional rollback, resend throttle, neutral resend, federated provider-owned
- `backend/tests/services/test_platform_password_lifecycle_service.py` — token generation/digest, TTL, supersede, conditional consumption, password-rule reuse, per-source vs per-account throttle, generation bump, reset never writes `email_status`, audit events
- `backend/tests/services/test_credential_generation.py` — `credential_version` claim stamping/reading, DB-aware validation, reset/change invalidation semantics, CC platform-tier enforcement
- `backend/tests/services/test_platform_account_mail_path.py` — reset/change attempts recorded with their consumers, outbound link only in the message, no tenant channel lookup, capability probe mapping, failure never blocks a change
- `backend/tests/services/platform_email_helpers.py` — shared fixtures (not a test module)

### Backend — API / security (real DB session)
- `backend/tests/api/v1/test_platform_email_integration_api.py` — read view, route ordering, save/read/disable/remove, validation writes nothing, test-send paths, delivery filters/paging/metadata-only, permission-denial leak sweep
- `backend/tests/api/v1/test_registration_gate.py` — open gate creates unverified account with no token; post-commit failure honest; not-configured/disabled/failing/removed refuse before write; public probe parity
- `backend/tests/api/v1/test_signin_admission_gate.py` — `email_not_verified` with no token, wrong-password/federated generic failure, verified sign-in, confirm unlocks without a session
- `backend/tests/api/v1/test_email_verification_api.py` — status auth boundary, public resend/confirm, live status facts, throttle, distinct refusal panels, no second account, no session
- `backend/tests/api/v1/test_password_reset_api.py` — capability probe, byte-identical non-enumerability, federated exception, 422/429, redemption success (no session), expired/used/superseded/revoked, unknown, weak leaving token usable, honest delivery outcome
- `backend/tests/api/v1/test_password_change_api.py` — unauthenticated 401, wrong current 400 without write, weak 422, federated 409, success re-mints at new generation while the pre-change token fails
- `backend/tests/api/v1/platform_email_api_helpers.py` — shared app/test-client helpers (not a test module)
- `backend/tests/security/test_platform_email_permissions.py` — tenant admin/user denied via the real permission engine with no configuration detail, root platform admin allowed, routes only under `/platform/settings/email-integration`
- `backend/tests/communication_hub/test_platform_token_validation_cc.py` — CH delegates platform-token validation to CC and fails closed
- `backend/tests/test_tenant_registration.py` — token-free registration contract, gate required for open registration, unverified start, verified sign-in, tenancy-off admission
- `backend/tests/test_auth_middleware_full.py` — platform JWT validation incl. legacy no-generation tokens
- `backend/tests/test_internal_endpoint_allowlist_coverage.py` — internal validation route registration/allowlist
- `backend/tests/test_default_tenant_roles.py` — preset-role top-up used by the adopted platform routes

### Backend — schema / migration (real PostgreSQL)
- `backend/tests/db/test_platform_email_schema.py` — four tables and account columns, enum members, singleton/duplicate-property/unique-digest constraints, cascade + delivery `integration_id` nulling, `unverified` default, grandfathering backfill, no content/credential columns, downgrade/upgrade round trip

### Frontend — component (Vitest)
- `frontend/src/__tests__/EmailIntegrationCard.test.tsx` — four availability states, configured chip, no credential input
- `frontend/src/__tests__/EmailIntegrationDialog.test.tsx` — populate/preserve/replace, first-save credential, client + server validation, dialog error standard
- `frontend/src/__tests__/TestSendDialog.test.tsx` — success/failure outcomes, no success copy on failure, refusal when not configured
- `frontend/src/__tests__/RemoveIntegrationDialog.test.tsx` — disable vs remove acknowledgement, no action without acknowledgement
- `frontend/src/__tests__/PlatformDeliveryRecordTable.test.tsx` — rows, filters/paging, empty states, no content fields
- `frontend/src/__tests__/PlatformEmailAvailabilityNotice.test.tsx` — one message per deployment state, identical copy
- `frontend/src/__tests__/CheckEmailPage.test.tsx` — honest outcomes, resend neutral/throttled/error, no token storage
- `frontend/src/__tests__/VerifyEmailPage.test.tsx` — success/already-verified/expired/consumed/superseded/unknown/missing token, no storage, no sign-in
- `frontend/src/__tests__/SignUpPage.verification-gate.test.tsx` — closed probe and refusal, post-commit failure routed honestly to check-email with no token
- `frontend/src/__tests__/SignUpPage.test.tsx` — routes to check-email, stores no token, never onboarding
- `frontend/src/__tests__/LoginPage.emailNotVerified.test.tsx` — distinct refusal + resend, wrong password generic
- `frontend/src/__tests__/LoginPage.passwordReset.test.tsx` — forgot-password entry + deployment-level reset-mail availability note
- `frontend/src/__tests__/AccountSettingsPage.test.tsx` — verified badge/time, provider-owned, no dismissible unverified prompt
- `frontend/src/__tests__/PlatformSettingsPage.test.tsx` — integration card + delivery table alongside the tenancy switch
- `frontend/src/__tests__/ForgotPasswordPage.test.tsx` — neutral confirmation, unavailable, throttled, federated routing, invalid address
- `frontend/src/__tests__/ResetPasswordPage.test.tsx` — success clears local session + stores no token, expired/used/superseded/revoked/missing token panels, weak password retains token, unverified success shows verification block
- `frontend/src/__tests__/ChangePasswordPage.test.tsx` — account-wide notice, inline wrong-current refusal with no sign-out, success stores re-minted token + honest outcome, federated
- `frontend/src/__tests__/PasswordRulesChecklist.test.tsx` — rule indicators mirror the backend rule set
- `frontend/src/__tests__/FederatedPasswordNotice.test.tsx` — provider-directed message + action
- `frontend/src/__tests__/PasswordMailDeliveryNotice.test.tsx` — each outcome rendered honestly

### E2E — Playwright
- `e2e/tests/platform-email.spec.ts` — operator path (configure, client validation, test send success/failure, disable, remove, derived failing state) and visitor path (registration unavailable, register → check-email with no token, blocked sign-in + resend, valid link → sign in); verification-link terminal states; tenant-boundary refusal
- `e2e/tests/platform-email.real-backend.spec.ts` — `Real Backend Integration - platform email`: real API + migrated DB + local SMTP capture sink; configure → test send → register (no session) → blocked sign-in → capture and confirm token (no session) → sign in → delivery/DB assertions → removal keeps evidence
- `e2e/tests/password-reset.spec.ts` — mocked journey: request → neutral confirmation → weak blocked → reset → signed out; expired / used / missing-token panels; unverified account stays blocked
- `e2e/tests/password-change.spec.ts` — mocked signed-in change: account-wide notice, keeps the device signed in with a re-minted token, honest delivery outcome, inline wrong-current refusal, federated routed to provider
- `e2e/tests/password-reset.real-backend.spec.ts` — `Real Backend Integration - password reset`: token-gated full journey plus a live smoke of the public reset contract

### Known gaps
- Platform email does not target MCP Hub, Agent Runtime or Communication Hub; the "no new trust path" claim is asserted structurally rather than through a browser journey.
- Availability precedence rules that depend on equal timestamps and null-integration attempts are service-level only (no UI surface renders them).

---

## Change History

| Change | Description | Added |
|--------|-------------|-------|
| platform-email-integration | Platform-scoped singleton email integration with platform-scope credential envelope, derived four-state availability, metadata-only delivery record, test send, provider-reuse seam without tenant tables, route ordering, registration availability gate and no-session verification, sign-in admission gate, verification token lifecycle, reset/change mail carriage, grandfathering backfill | 2026-12 |
| platform-user-password-reset | Self-service reset and signed-in change for platform-issued accounts: reset-request entity, single-use/TTL/supersede tokens, non-enumerability, throttling, password-rule reuse, `credential_version` invalidation, account-wide effect, federated refusal, audit and redaction | 2026-12 |
