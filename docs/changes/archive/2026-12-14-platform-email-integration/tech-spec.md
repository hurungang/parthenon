# Technical Specification: platform-email-integration

## Technical Overview

The platform gains a **second, platform-scoped email sender** beside the tenant notification channels: a singleton platform email integration stored as its own entity in Control Center, configured in platform settings by platform admins, and used by every platform-level consumer (`registration_verification`, `password_reset`, `password_changed`, `test_send`). The integration's credential is envelope-encrypted under the **platform scope** (no tenant, no tenant parent) through the existing credential vault and secret registry, and every surface reports only a *configured* indicator.

Outbound mail reuses the **existing SMTP / SendGrid / Resend provider implementations unchanged** through a new platform mail dispatch seam that needs no `NotificationChannel` row, no recipient group and no tenant resolution; delivery is recorded in a new platform-scoped delivery record rather than the tenant delivery log. Availability is **derived** from recorded attempt outcomes (never stored as a mutable status), so "configured" can never render as "working", and it is simultaneously a **deployment-level admission input**: self-serve registration is refused before any write when the integration cannot send. Email verification for self-serve accounts is a **hard gate**: registration creates the account, workspace and root membership in one commit but issues **no session**, an unverified platform account is refused at sign-in with a distinct `email_not_verified` outcome and a resend path, and confirmation admits the account without issuing a session. Password-reset and password-changed *flow* remain owned by `platform-user-password-reset`; this change supplies the mail carriage and the deployment-level availability fact those flows report, and a completed reset never bypasses verification.

All backend work lives in **Control Center** (the only database gateway and the only credential holder). Agent Runtime and Communication Hub gain no endpoint, no credential and no trust path. The Web UI gains the platform settings surface, the check-email screen, the verification result page, the sign-in refusal with resend, the verified-only account view and the deployment-level availability messaging; tenant notification channels are untouched.

## Component Breakdown

| Component | Responsibility | Location |
|---|---|---|
| Platform email integration entity | Singleton sender: provider family, sender identity, operator `enabled` switch, health timestamps and last failure reason; objective facts only, no stored status | `backend/app/db/models/platform_email_integration.py` **(new)** |
| Integration property entity | One row per configuration key, every value protected at rest, `is_secret` governs disclosure only | `backend/app/db/models/platform_email_integration.py` **(new)** |
| Platform email delivery record | Append-only per-attempt evidence (consumer, recipient, sender, outcome, timestamps, failure reason); never a body, link, token or credential | `backend/app/db/models/platform_email_delivery.py` **(new)** |
| Verification request entity | Single-use, expiring request bound to an account and the registered address; digest only | `backend/app/db/models/email_verification_request.py` **(new)** |
| Account verification state | `email_status` / `email_verified_at` on the platform account; the **sign-in admission gate** for platform-issued accounts (unverified blocks sign-in and all workspace use); existing rows grandfathered verified | `backend/app/db/models/platform_user.py` |
| Integration repository | Singleton read, upsert, delete, property read/replace, configured-key lookup | `backend/app/services/email/platform_email_repository.py` **(new)** |
| Platform credential helper | Encrypt/decrypt integration property values under the platform secret scope | `backend/app/services/email/platform_email_secrets.py` **(new)** |
| Integration service | Validation per provider family, save/disable/remove, credential preservation, configured indicators, audit | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| Availability resolver | Derives the closed four-value availability from the integration and recorded attempts, and feeds both the settings surface and the registration admission gate | `backend/app/services/email/platform_email_availability.py` **(new)** |
| Delivery service | Opens and closes one delivery record per attempt; updates integration health facts | `backend/app/services/email/platform_email_delivery_service.py` **(new)** |
| Provider selection + property adapter | Maps the integration's provider family and stored keys onto the existing provider contract | `backend/app/services/email/platform_email_providers.py` **(new)** |
| Platform mail dispatcher | The one outbound path for platform mail: resolve, decrypt at send time, send, record, return the true outcome | `backend/app/services/email/platform_mail_dispatcher.py` **(new)** |
| Verification service | Issue, supersede, throttle, consume and publicly resend verification requests | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| Registration integration | Refuses before any write when the gate is closed; otherwise creates the account unverified with no session and attempts verification after commit | `backend/app/services/tenancy/tenant_registration_service.py` |
| Registration availability gate | Derived predicate that allows registration only when the integration is configured, enabled and not failing; enforces it before any write | `backend/app/services/email/platform_email_availability.py` |
| Sign-in admission check | After password verification, requires a platform-issued account to be email-verified and reports the distinct `email_not_verified` refusal | `backend/app/services/tenancy/platform_account_auth_service.py` |
| Platform settings email router | Read/save/remove the integration, test send, read delivery record | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| Verification auth router | Authenticated status, public resend and public confirmation | `backend/app/api/v1/auth_verification.py` **(new)** |
| Public registration availability probe | Deployment-level readiness for self-serve registration, identical for every visitor | `backend/app/api/v1/auth_tenant.py` |
| Account-lifecycle mail callers | Password-reset and password-changed mail now call the platform dispatcher instead of a designated channel | `backend/app/services/tenancy/platform_account_mail_service.py` |
| Platform email API client (UI) | Typed integration, test-send and delivery-record calls | `frontend/src/api/platformEmailApi.ts` **(new)** |
| Verification API client (UI) | Typed status, public resend and public confirm calls | `frontend/src/api/verificationApi.ts` **(new)** |
| Email integration card | Provider, sender, configured indicator, availability and actions | `frontend/src/components/platform/EmailIntegrationCard.tsx` **(new)** |
| Email integration dialog | Provider-family-specific fields, validation and credential preservation | `frontend/src/components/platform/EmailIntegrationDialog.tsx` **(new)** |
| Test send dialog | Operator-chosen recipient, true outcome and status refresh | `frontend/src/components/platform/TestSendDialog.tsx` **(new)** |
| Remove/disable dialog | Explicit confirmation, credential-destruction acknowledgement | `frontend/src/components/platform/RemoveIntegrationDialog.tsx` **(new)** |
| Delivery record table | Consumer, recipient, outcome, time, failure reason | `frontend/src/components/platform/PlatformDeliveryRecordTable.tsx` **(new)** |
| Account settings page | Verified-only account view; no verification prompt, dismiss control or banner (an unverified account cannot reach it) | `frontend/src/pages/account/AccountSettingsPage.tsx` **(new)** |
| Check-email screen | Post-registration screen: address, honest send outcome, throttled resend, expiry note; never onboarding | `frontend/src/pages/auth/CheckEmailPage.tsx` **(new)** |
| Verification result page | Public success / expired / already-used panels directing the user to sign in; issues no session | `frontend/src/pages/auth/VerifyEmailPage.tsx` **(new)** |
| Verification resend hook | Shared in-flight dedupe, throttle hint and last honest outcome for check-email and the sign-in refusal | `frontend/src/hooks/useVerificationResend.ts` **(new)** |
| Availability notice | One shared deployment-level "email unavailable" message reused by every email-dependent surface | `frontend/src/components/email/PlatformEmailAvailabilityNotice.tsx` **(new)** |

### Derived availability — precedence (binding decision)

Availability is a pure function of stored facts; there is **no stored status column** and no code path that can set a health claim. The resolver applies these rules in order and stops at the first match:

1. **No integration row** → `not_configured`.
2. **Row exists but `enabled` is false** → `not_configured`. This short-circuits before any send history: a disabled integration keeps its configuration and credential but never reports `working`, so the product never implies mail will go out.
3. **Enabled, latest terminal attempt succeeded** → `working`, with the latest success time.
4. **Enabled, latest terminal attempt failed** → `failing`, with the latest failure time and the provider-supplied reason.
5. **Enabled, no terminal attempt yet** (no attempts at all, or only a `pending` one) → `configured_unverified`.

Ordering and tie-break: terminal attempts are ordered by completion time (falling back to creation time), newest first; when two attempts share an equal terminal timestamp the **failed** one wins (the conservative reading — the product never claims health it cannot prove). A `pending` attempt proves nothing and never produces `working`. Only attempts belonging to the **current** integration record count: attempts recorded while no integration existed (or while it was disabled) carry a null integration reference and cannot make a newly created integration look failing; a fresh integration therefore always starts `configured_unverified`.

The integration's `last_success_at` / `last_failure_at` / `last_failure_reason` / `last_tested_at` columns are a write-through convenience written in the same transaction as the attempt; the delivery records remain the authority the resolver reads. The resolver is the single source used by the platform settings surface, the registration admission gate and every visitor-facing email-dependent step, so the operator and the visitor see the same fact.

### Verification as an admission gate (binding decision)

The same derived availability that labels the integration also decides admission. There is no second source and no stored "registration open" flag.

- **Registration is server-enforced, not UI-enforced.** `TenantRegistrationService.register` evaluates the gate **before any write**: registration is open only when availability is `working` or `configured_unverified` (configured + enabled + not derivably failing). `not_configured` and `failing` refuse with one stable deployment-level reason and the same message for every visitor, and no account, tenant, membership or verification request is written. The public probe and the service call use the same predicate, so a direct API call cannot bypass a closed form.
- **Registration issues no session.** On an open gate, account, workspace and root membership commit together, then a verification request is opened and delivery is attempted. The response is a **verification-required result carrying no token, token type or session artifact**; the Web UI routes to the check-email screen and never to onboarding.
- **A post-commit send failure does not roll back.** The account and workspace stay; the account stays `unverified`; the response reports the real outcome (failed, with the reason) and offers resend. No pre-asserted success and no transaction around the send.
- **Sign-in is admission-gated for platform-issued accounts.** After password verification succeeds, the platform password path requires `email_status == verified`. An unverified account is refused with the distinct **`email_not_verified`** outcome (a stable code plus an actionable message and a resend affordance), not the generic auth failure. A wrong password still returns the generic failure, so the gate never widens the authentication oracle. No session and no workspace capability is granted on refusal.
- **Federated accounts are unaffected.** They have no platform credential, never reach the platform password path, receive no verification mail, and are not gated by `email_status`.
- **Resend is public.** An unverified user has no session, so resend is a public, throttled endpoint that takes the caller's own address, answers neutrally whether or not an account or live request exists, supersedes older pending requests, and never creates a second account/workspace or invalidates the existing one. It is reachable from the check-email screen and the sign-in refusal.
- **Confirmation issues no session.** Consuming the token (`pending → used`), setting `email_status = verified` and stamping `email_verified_at` are one transaction; the result page tells the user they can sign in. Re-opening a used link reports already verified with no further effect.
- **Password reset never verifies.** The predecessor's reset/change paths never write either verification field. Completion on an unverified account leaves the sign-in gate closed, and the completion surface states that plainly and offers resend.
- **Grandfathering.** The migration backfills every pre-existing account to `verified` with a verified timestamp; only new self-serve registrations start `unverified`. There is no "unverified but usable" state to support.

### Provider reuse seam (binding decision)

The seam is a thin adapter plus the existing provider contract, deliberately **not** `NotificationService`:

- `select_platform_email_provider` maps the integration's provider family to the existing provider class (`SMTPChannelProvider`, `SendGridChannelProvider`, `ResendChannelProvider`). Those classes are used unchanged.
- `build_provider_properties` maps the integration's stored keys onto the property names the providers already read (SMTP host/port/username/password/from address/TLS flag; API key/from address/from name for the API providers), injecting the integration's sender identity so one sender is authoritative.
- `PlatformMailDispatcher.send` is the single outbound entry point. It resolves the singleton integration, decrypts the credential **only for that call**, calls the provider's existing `send(recipients, subject, body, properties)` with exactly one recipient, opens and closes one platform delivery record, and updates the integration's health facts.
- The seam requires **no `NotificationChannel` row, no `GroupChannelMapping`, no recipient group and no tenant id**. It writes **no `NotificationLog`**: the tenant delivery record is channel- and tenant-bound and its body column is mandatory, while a platform mail body contains the verification or reset link. The platform-scoped `PlatformEmailDelivery` record replaces it for these messages.
- The predecessor's originally planned `NotificationService.send_to_channel` helper was never implemented (that design is superseded); platform mail keeps its own dispatcher, and the tenant path is untouched.

### Credential protection (binding)

- The integration's secret property value is stored only as an AES-256-GCM envelope produced by the existing `CredentialVault` with a `SecretContext` whose tenant id is `None` (platform scope) and whose binding is `(table, column, record id)`. The column is registered in the secret registry as an envelope location owned by the platform scope.
- The vault is the only decryptor and decryption happens inside `PlatformMailDispatcher.send`. No API response, log line, audit payload, delivery record or error message carries a value, fragment or length.
- Saving without a credential preserves the stored value; a supplied credential replaces it; neither path echoes it back. The integration view exposes only a per-secret-key *configured* indicator (derived from row presence), never the value.
- `is_secret` decides what may be disclosed, not what is protected: every property value in this table is envelope-encrypted, secret or not.

### Verification token handling (binding)

- A verification request stores only a keyed one-way digest of a high-entropy random token; the raw token exists only in the outbound link. The digest is unique, so a presented token maps to at most one request.
- Lifetime is 24 hours. Issue supersedes every prior `pending` request for the same account and address, so at most one request is redeemable.
- Consumption is a conditional `pending → used` transition in the same transaction that sets the account verified; a used, expired, superseded or revoked request is refused with a distinct reason, and re-opening a link for an already-verified account reports "already verified" with no further write.
- Resend is **required**, public (the caller has no session) and throttled from request history (a minimum interval plus a rolling window cap); no counter entity is added. Throttled resends return a retry hint and send nothing; a resend for an unknown address answers identically to a known one.
- The address on the request is copied at issue time and is the address verification confirms; verification never creates, forks or invalidates an account or workspace.
- No platform verification mail is produced for a federated account (no platform-issued credential); the account resolves as provider-owned.
- No step on this path issues a session: issue, resend and confirm each return a result only, and the confirm result page directs the user to sign in.

### Boundary notes

- **No new resource type and no new platform permission.** The integration routes reuse `platform::settings` (read for the view and the delivery record, manage for save/disable/remove/test-send). `platform::settings` is already registered in the backend manifest, module groups and the frontend mirror.
- **No `PlatformSetting` key is added.** The integration row *is* the configuration state; a pointer key would be a second truth, and a settings JSON value is a disclosure-shaped surface unsuitable for a credential.
- **No availability cache.** The singleton and its latest attempt are two cheap reads; serving them fresh avoids cross-worker staleness and the Redis invalidation machinery the settings cache uses.
- **Rollout grandfathering.** The migration backfills every account that already exists when this capability ships to `verified` with a verified timestamp, so nobody is retroactively locked out of an address supplied before verification existed. Only new self-serve registrations start `unverified`, and federated accounts resolve as provider-owned.

## API Changes

All routes live under the existing `/api/v1` prefix and are served by Control Center.

**Platform settings — email integration**

- `GET /platform/settings/email-integration` — platform admins with `platform::settings` read. Returns the singleton view: presence, provider family, sender identity, non-secret settings, per-secret configured indicators, the operator switch, health timestamps and the derived availability. Returns a well-formed "not configured" view (not an error) when no integration exists.
- `PUT /platform/settings/email-integration` — `manage`. Creates or updates the singleton. Validates the sender address and the provider family's required non-secret settings; rejects incomplete input without persisting a half-configured integration. A credential supplied in the request replaces the stored one; omitting it preserves the stored one on update. Creating when one exists is an update, never a second row. The body may also flip `enabled` (the disable path). Returns the refreshed view.
- `DELETE /platform/settings/email-integration` — `manage`. Removes the integration and its properties, destroying the credential; historical delivery records survive with a cleared integration reference. Returns the resulting "not configured" view. Intended for the explicit confirmation dialog.
- `POST /platform/settings/email-integration/test-send` — `manage`. Sends one real message to an operator-chosen address through the configured integration, records the attempt with consumer `test_send`, updates last-test time and therefore the derived availability, and returns the true outcome plus the provider reason on failure. A test against a not-configured or disabled integration is refused with the honest unavailable message and no send. Audit records the operator, recipient and outcome — never a credential.
- `GET /platform/settings/email-integration/deliveries` — `platform::settings` read. Returns the platform delivery record, newest first, filterable by consumer, status and date range with paging. Contains metadata only; this is the support answer to "did it send, and why not?".

Route-registration caveat: the existing `/platform/settings/{key}` route matches any single segment. The email-integration router must be registered **before** the generic platform settings router so `email-integration` is not swallowed as a setting key; a test asserts the read returns the integration view rather than a setting 404.

**Auth — email verification**

- `GET /auth/verification/status` — authenticated platform account. Returns the account's email status, verified time when present, whether a live request exists, and the resend retry hint when throttled. Federated accounts report provider-owned rather than unverified-and-actionable.
- `POST /auth/verification/resend` — **public**; throttled. Takes the caller's own address (an unverified user has no session), issues a new request superseding any older pending one, and attempts delivery through the platform dispatcher. Always answers neutrally and identically whether or not an account or live request exists; when mail is unavailable it returns the honest unavailable/unconfirmed outcome, never a claim of sending, and never creates a second account or workspace. Added to the JWT public-path allowlist and the tenant-resolution bypass list.
- `POST /auth/verification/confirm` — **public**, issues **no session**. Takes the presented token only. Redeems a valid request and, in one transaction, marks the account verified with the verified timestamp; returns the verified result; refuses expired, used, superseded and unknown tokens with distinct reasons; reports "already verified" for an account whose address is already confirmed, with no further effect. Added to the JWT public-path allowlist and the tenant-resolution bypass list (a visitor may open the link without a session or workspace context).

**Registration, sign-in and reset surfaces**

- `GET /auth/registration/availability` — **public**, account-free. Returns the derived availability plus whether registration is open (open only when configured, enabled and not failing). Identical for every visitor; carries no address and no per-account detail. This is the probe the sign-up screen uses before offering the form.
- `POST /auth/register` — **server-enforced gate, no session**. Before any write it evaluates the same availability predicate; when closed it refuses with one deployment-level reason and writes nothing. When open it commits account, workspace and root membership, then issues and attempts verification. The response carries the account's starting email status and the attempt outcome (sent / unconfirmed / unavailable) and **no access token, token type or session artifact**. A post-commit send failure is reported honestly and leaves the account/workspace intact and unverified.
- `POST /auth/login-password` — unchanged credential verification, new admission outcome. After a correct password, an unverified platform account is refused with the distinct `email_not_verified` outcome (stable code, actionable message, resend affordance) and no session; a wrong password keeps the single generic auth failure so no new enumeration is introduced. Federated accounts do not use this path and are unaffected.
- `GET /auth/password-reset/capability` (owned by `platform-user-password-reset`) — its availability answer is now supplied by the platform availability resolver instead of a designated root-tenant channel. Route, shape and non-enumerability are unchanged.
- `POST /auth/password-reset/request`, `POST /auth/password-reset/redeem`, `POST /auth/password/change` (owned by `platform-user-password-reset`) — unchanged flows; their mail is composed by the predecessor's mail service and delivered by the platform dispatcher, so the outcome they already return now reflects the platform integration. Reset and change **never write verification state**; the completion outcome carries the account's verification state so the surface can state that an unverified account remains blocked and offer resend.

## State Management

- **React Query owns server state.** Keys: `['platform','email-integration']` for the singleton view, `['platform','email-integration','deliveries']` for the delivery record, and `['account','email-verification']` for a signed-in account's verification status. Every mutation (save, disable, remove, test send) invalidates the integration key; an availability change also invalidates the public registration-availability query used by the sign-up screen so a closed form opens without a reload.
- **Registration never populates auth state.** `AuthContext` / `useAuthStore` are unchanged and are **not** written by registration: the registration result carries no token, so nothing is stored in memory, local storage or session storage and no authenticated state exists until the user signs in after verifying. Onboarding is not reachable from registration.
- **No verification context or banner exists.** Because an unverified account cannot sign in, there is no unverified session to remind: the account-settings prompt, its in-memory dismiss flag, the persistent `AppShell` banner and the verification query refresh tied to them are all removed. `AuthClaims` carries the typed `platform_account` marker only for the account-menu gating; no email status is put in the token, because it can change mid-session and would go stale.
- **Resend state is component-local and shared by a hook.** `useVerificationResend` owns the in-flight dedupe flag, the throttle retry hint/countdown and the last honest outcome for both the check-email screen and the sign-in refusal. It persists nothing; a reload starts fresh and the server remains the throttle authority.
- **The verification token is component-local.** `VerifyEmailPage` reads it from the URL once, posts it, and never stores it; on success it renders the verified panel and a route to sign in. No global cache is updated because no session exists to reflect it.
- **Post-registration messaging is route-local.** `SignUpPage` passes the verification-required result to `CheckEmailPage` (router state or query-free local state), which renders the honest sent / unconfirmed / unavailable line; a failed send never turns into a success and never changes the fact that the account exists.
- **Sign-in refusal state is local.** `LoginPage` derives the `email_not_verified` panel from the login response and holds the resend state through the shared hook; it writes no token and does not touch the auth store on refusal.
- **Dialog errors follow the house standard.** Every integration dialog uses the shared dialog-error hook, clears the error on open/close, and shows permission denials first in the dialog content — existing `PermissionDeniedAlert` and `useDialogErrorHandler` are reused.
- **All copy goes through i18next `t()`**; keys are added to the single English locale file, `frontend/src/i18n/locales/en.json`.

## Data Access Patterns

- **Control Center is the only database gateway.** The integration, its properties, verification requests, delivery records, account verification fields and audit rows are read and written only inside Control Center services. Agent Runtime and Communication Hub never read these tables, never receive the credential and gain no endpoint.
- **No tenant resolution on the platform mail path.** The dispatcher, availability resolver and verification service resolve the singleton and the account without a tenant id. The platform routes still resolve the session's root-tenant context for permission evaluation (they are not tenant-less endpoints), but the mail path itself never reads a tenant setting, channel or credential.
- **Admission is checked before any write.** The registration service resolves the derived availability and refuses before touching the account/tenant/membership tables when registration is closed; there is no UI-only check and no partially written registration. The public probe calls the same predicate.
- **Registration is gate-then-commit-then-send, without a session.** After an open gate, the account/workspace/membership transaction commits before verification issuance and the send attempt, and no token is minted at any point. An email failure cannot roll back or block registration; it is recorded as an attempt plus an honest response, and the account stays unverified. The route returns a verification-required result only.
- **Sign-in admission is a read after password verification.** The platform password path reads `email_status` after a successful password check and refuses unverified accounts with the distinct `email_not_verified` outcome; it never writes verification state and never issues a session on refusal. The wrong-password path returns before the check, so it stays generic.
- **Confirmation is one write transaction.** The `pending → used` transition, `email_status = verified` and `email_verified_at` commit together; a token can never be consumed without admitting the account, and no session is minted. Reset and change paths never write either field.
- **Mail delivery is best-effort and never raises into the caller.** The dispatcher converts every failure (not configured, disabled, decryption failure, provider error) into a typed outcome; callers map that outcome to their response and never pre-assert success. No silent retry loop and no background queue is introduced.
- **Delivery records are append-only.** One row per attempt, transitioned `pending → delivered` or `failed`, never rewritten into a success. Attempts made while no integration is configured are recorded with a null integration reference so support can still answer the question, but they are excluded from availability derivation for the current integration.
- **Throttle and expiry are derived, not stored.** The public resend reads prior request timestamps for its limits; expiry reads the request's expiry timestamp. No counters, buckets or cron jobs are added.
- **Audit attribution follows the house rule**: platform-level events attribute to the root tenant and are written through the existing audit service; per-send evidence lives in the delivery record rather than the audit trail, except for the operator test send.
- **The frontend never talks to the database and never sees a credential.** It calls REST endpoints; the integration response carries only configured indicators and the derived availability.

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformEmailIntegration` | class | Singleton platform sender entity; objective facts only, no stored status | `backend/app/db/models/platform_email_integration.py` **(new)** |
| `PlatformEmailProviderFamily` | enum | `smtp` / `sendgrid` / `resend` — the email families the platform already supports | `backend/app/db/models/platform_email_integration.py` **(new)** |
| `PLATFORM_EMAIL_INTEGRATION_SINGLETON_KEY` | constant | Fixed sentinel value that keeps the integration a singleton at the data layer | `backend/app/db/models/platform_email_integration.py` **(new)** |
| `PlatformEmailIntegrationProperty` | class | Per-key configuration row, every value protected at rest under the platform scope | `backend/app/db/models/platform_email_integration.py` **(new)** |
| `PlatformEmailDelivery` | class | Append-only platform-scoped per-attempt delivery record | `backend/app/db/models/platform_email_delivery.py` **(new)** |
| `PlatformEmailConsumer` | enum | `registration_verification` / `password_reset` / `password_changed` / `test_send` | `backend/app/db/models/platform_email_delivery.py` **(new)** |
| `PlatformEmailDeliveryStatus` | enum | `pending` / `delivered` / `failed` for a platform attempt | `backend/app/db/models/platform_email_delivery.py` **(new)** |
| `EmailVerificationRequest` | class | Single-use, expiring verification request; digest only, bound to the registered address | `backend/app/db/models/email_verification_request.py` **(new)** |
| `EmailVerificationRequestStatus` | enum | `pending` / `used` / `expired` / `superseded` / `revoked` | `backend/app/db/models/email_verification_request.py` **(new)** |
| `EmailVerificationRequestSource` | enum | `registration` / `resend` / `operator_assisted` | `backend/app/db/models/email_verification_request.py` **(new)** |
| `EmailStatus` | enum | `unverified` / `verified` on the platform account — the sign-in admission gate | `backend/app/db/models/platform_user.py` |
| `PlatformUser` | class | Platform account; gains `email_status` and `email_verified_at` (admission gate; existing rows grandfathered) | `backend/app/db/models/platform_user.py` |
| `TenantAuditEventType` | enum | Gains the seven platform email event members | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditActorType` | enum | Actor classification reused for the new events | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditEvent` | class | Existing audit entity used for integration and verification events | `backend/app/db/models/tenant_audit_event.py` |
| `PlatformEmailIntegrationRepository` | class | Singleton read/upsert/delete, property read and replace, configured-key lookup | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.get_integration` | method | Loads the singleton integration or None | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.upsert_integration` | method | Creates or updates the singleton's non-secret facts | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.delete_integration` | method | Removes the integration and cascades its properties | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.replace_properties` | method | Reconciles the property row set for one save, preserving an omitted secret | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.list_properties` | method | Loads property rows for decrypt-or-indicate decisions | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `PlatformEmailIntegrationRepository.set_enabled` | method | Flips the operator switch without touching the configuration (disable/enable-only path) | `backend/app/services/email/platform_email_repository.py` **(new)** |
| `encrypt_integration_property` | function | Encrypts one property value under the platform secret scope | `backend/app/services/email/platform_email_secrets.py` **(new)** |
| `decrypt_integration_property` | function | Decrypts one property value at send time only | `backend/app/services/email/platform_email_secrets.py` **(new)** |
| `build_secret_context` | function | Builds the AAD context; called with a null tenant id for platform scope | `backend/app/core/secret_registry.py` |
| `SecretContext` | class | AAD binding tuple of tenant-or-platform scope, table, column and record id | `backend/app/core/secret_envelope.py` |
| `CredentialVault` | class | Existing envelope crypto façade; the only encryptor/decryptor | `backend/app/core/credential_vault.py` |
| `get_vault` | function | Returns the vault singleton | `backend/app/core/credential_vault.py` |
| `SecretLocation` | class | Registry record for one protected column | `backend/app/core/secret_registry.py` |
| `SecretScopeOwner` | enum | `platform` scope marks the integration property column tenant-agnostic | `backend/app/core/secret_registry.py` |
| `PROVIDER_SPECS` | constant | Required non-secret keys and the secret key per provider family | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `ProviderSpec` | dataclass | One provider family's required/optional non-secret keys and its single secret key name | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationService` | class | Validation, save/disable/remove, configured indicators, audit | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationService.get_view` | method | Assembles the singleton view with configured indicators and derived availability | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationService.save_integration` | method | Validates and persists create/update/disable, preserving an omitted credential | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationService.remove_integration` | method | Removes the integration and its credential-bearing properties | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationService.list_deliveries` | method | Reads the delivery record with filters | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailIntegrationView` | dataclass | Read-side projection: configured indicators, readable settings and derived availability | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailConfigError` | exception | Typed, field-level validation rejection for the settings API | `backend/app/services/email/platform_email_integration_service.py` **(new)** |
| `PlatformEmailAvailability` | enum | `not_configured` / `configured_unverified` / `working` / `failing` | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `PlatformEmailAvailabilityView` | dataclass | Derived state plus last success/failure times and failure reason | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `resolve_platform_email_availability` | function | Applies the documented precedence over the integration and recorded attempts | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `is_registration_available` | function | Predicate over the derived availability: open only when configured, enabled and not failing | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `require_registration_email_available` | function | Enforces the gate before any write; raises the typed deployment-level refusal | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `registration_unavailable_reason` | function | Maps a closed availability state to the single stable refusal reason | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `RegistrationUnavailableReason` | enum | `not_configured` / `failing` — the closed-gate reason vocabulary | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `REGISTRATION_UNAVAILABLE_MESSAGE` | constant | The one deployment-level registration refusal message | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `RegistrationUnavailableError` | exception | Typed, deployment-level registration refusal (stable reason, one visitor-facing message) | `backend/app/services/email/platform_email_availability.py` **(new)** |
| `PlatformEmailDeliveryService` | class | Opens and closes one delivery record per attempt and updates health facts | `backend/app/services/email/platform_email_delivery_service.py` **(new)** |
| `PlatformEmailDeliveryService.begin_attempt` | method | Creates the pending attempt record (integration reference nullable) | `backend/app/services/email/platform_email_delivery_service.py` **(new)** |
| `PlatformEmailDeliveryService.complete_attempt` | method | Records the terminal outcome and reason, and stamps the integration's health facts | `backend/app/services/email/platform_email_delivery_service.py` **(new)** |
| `PlatformEmailDeliveryAlreadyClosedError` | exception | Raised when a delivery record is closed a second time | `backend/app/services/email/platform_email_delivery_service.py` **(new)** |
| `select_platform_email_provider` | function | Maps the provider family to the existing provider class | `backend/app/services/email/platform_email_providers.py` **(new)** |
| `build_provider_properties` | function | Adapts integration keys to the property names the providers read | `backend/app/services/email/platform_email_providers.py` **(new)** |
| `UnsupportedPlatformEmailProviderError` | exception | Unknown provider family, raised before any network call | `backend/app/services/email/platform_email_providers.py` **(new)** |
| `PlatformMailOutcomeStatus` | enum | `sent` / `unconfirmed` / `unavailable` / `failed` | `backend/app/services/email/platform_mail_dispatcher.py` **(new)** |
| `PlatformMailOutcome` | dataclass | Typed send result: status, provider reason, delivery record id | `backend/app/services/email/platform_mail_dispatcher.py` **(new)** |
| `PlatformMailDispatcher` | class | The single outbound platform mail path | `backend/app/services/email/platform_mail_dispatcher.py` **(new)** |
| `PlatformMailDispatcher.send` | method | Resolves, decrypts at send time, sends once, records the attempt and reports the true outcome | `backend/app/services/email/platform_mail_dispatcher.py` **(new)** |
| `SMTPChannelProvider` | class | Existing SMTP provider, used unchanged | `backend/app/services/notifications/providers/smtp.py` |
| `SendGridChannelProvider` | class | Existing SendGrid provider, used unchanged | `backend/app/services/notifications/providers/sendgrid.py` |
| `ResendChannelProvider` | class | Existing Resend provider, used unchanged | `backend/app/services/notifications/providers/resend.py` |
| `BaseChannelProvider` | class | Existing provider contract exposing `send(recipients, subject, body, properties)` | `backend/app/services/notifications/providers/base.py` |
| `ChannelDeliveryResult` | dataclass | Existing provider result: success, error, metadata | `backend/app/services/notifications/providers/base.py` |
| `NotificationService` | class | Existing tenant notification orchestrator — deliberately bypassed by the platform seam | `backend/app/services/notifications/notification_service.py` |
| `NotificationChannel` | class | Tenant-owned channel; platform mail creates none | `backend/app/db/models/notifications.py` |
| `ChannelProperty` | class | Tenant channel property shape mirrored by the platform property entity | `backend/app/db/models/notifications.py` |
| `GroupChannelMapping` | class | Tenant channel-to-group mapping; platform mail requires none | `backend/app/db/models/notifications.py` |
| `NotificationLog` | class | Tenant delivery record; platform mail writes none | `backend/app/db/models/notifications.py` |
| `EmailVerificationService` | class | Issue, supersede, throttle, consume and publicly resend verification requests | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `EmailVerificationService.issue_verification` | method | Issues a request, supersedes pending ones, attempts delivery (used by registration and resend) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `EmailVerificationService.consume_verification` | method | Redeems a token once and, in the same transaction, sets the account verified with the verified timestamp; issues no session | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `EmailVerificationService.get_status` | method | Account verification status, live-request flag and retry hint | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `EmailVerificationService.resend_verification` | method | Public, throttled, neutral resend that supersedes the older pending request, never creates an account, and reports only a deployment-level outcome (identical for every visitor) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `generate_verification_token` | function | High-entropy URL-safe raw token (returns it only for the outbound link) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `hash_verification_token` | function | Keyed one-way digest of the raw token (purpose-separated from reset) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `build_verification_link` | function | Builds `<frontend_base_url>/verify-email?token=...` from the configured base URL and raw token | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `frontend_base_url` | setting | Browser-facing origin used to build verification and reset links (`FRONTEND_BASE_URL`, default `http://localhost:5173`) | `backend/app/core/config.py` |
| `compose_verification_message` | function | Plain-text verification subject/body (link only, no workspace detail) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VerificationIssueStatus` | enum | `sent` / `unconfirmed` / `unavailable` / `throttled` issue outcome | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VerificationTokenState` | enum | `verified` / `already_verified` / `expired` / `consumed` / `superseded` / `revoked` / `unknown` | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VERIFICATION_TOKEN_TTL_HOURS` | constant | 24-hour verification link lifetime | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VERIFICATION_LINK_PATH` | constant | Public frontend route `/verify-email` (token query parameter) | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VERIFICATION_RESEND_INTERVAL_SECONDS` | constant | Minimum interval between resends | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `VERIFICATION_RESEND_WINDOW_MAX` | constant | Resend cap inside the rolling window | `backend/app/services/tenancy/email_verification_service.py` **(new)** |
| `TenantRegistrationService` | class | Existing self-serve registration service | `backend/app/services/tenancy/tenant_registration_service.py` |
| `TenantRegistrationService.register` | method | Refuses before any write when the gate is closed; otherwise creates the account unverified with no session and leaves verification to the caller | `backend/app/services/tenancy/tenant_registration_service.py` |
| `RegistrationResult` | dataclass | Registration outcome shape returned to the route; carries no token or session artifact | `backend/app/services/tenancy/tenant_registration_service.py` |
| `normalize_email` | function | Canonical address form reused by validation and verification | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `is_valid_email` | function | Address syntax check reused by the sender and test-recipient validation | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_platform_account_token` | function | Existing platform JWT minting; **not called by registration or confirmation** | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `check_platform_account_admitted` | function | Sign-in admission check: after password verification, requires a platform-issued account to be email-verified | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PlatformAccountEmailNotVerifiedError` | exception | Distinct `email_not_verified` refusal carrying the resend affordance; never a session | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `EMAIL_NOT_VERIFIED_CODE` | constant | Stable refusal code shared by the sign-in route and the frontend | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PlatformAccountMailService` | class | Predecessor-owned composer of reset and password-changed messages, delivered by the platform dispatcher | `backend/app/services/tenancy/platform_account_mail_service.py` |
| `PlatformPasswordLifecycleService` | class | Predecessor-owned reset/change orchestration; unchanged flow | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `PlatformPasswordLifecycleService.describe_capability` | method | Reports reset-mail availability sourced from the platform availability resolver | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `TenantAuditService` | class | Existing audit writer | `backend/app/services/tenancy/tenant_audit_service.py` |
| `TenantAuditService.record_safe` | method | Fire-and-forget audit write used where audit must not break the flow | `backend/app/services/tenancy/tenant_audit_service.py` |
| `TenantAuditService.record` | method | Transactional audit write for the integration's unit of work | `backend/app/services/tenancy/tenant_audit_service.py` |
| `get_root_tenant_id` | function | Root tenant attribution for platform-level audit events | `backend/app/services/tenancy/root_tenant.py` |
| `get_platform_settings_service` | function | Existing cached platform settings service; no integration key is added to it | `backend/app/services/tenancy/platform_settings_service.py` |
| `PlatformSetting` | class | Existing tenant-agnostic setting store; explicitly unchanged | `backend/app/db/models/platform_setting.py` |
| `RT_PLATFORM_SETTINGS` | constant | `platform::settings` guard reused by the new routes | `backend/app/core/resource_types.py` |
| `require_permission` | function | Existing permission dependency factory | `backend/app/api/deps.py` |
| `DbSession` | type alias | Existing request-scoped async session dependency | `backend/app/db/session.py` |
| `PlatformEmailIntegrationRead` | schema | Integration view including configured indicators and derived availability | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailAvailabilityRead` | schema | Derived availability plus last success/failure/test times and failure reason | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailIntegrationWrite` | schema | Save/disable input; credential optional on update | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailTestSendRequest` | schema | Operator-chosen test recipient | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailTestSendResponse` | schema | True send outcome, provider reason, refreshed availability | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailDeliveryRead` | schema | Delivery record row without any content or credential | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailDeliveryListResponse` | schema | Paged delivery record with the applied limit/offset | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `PlatformEmailIntegrationRouter` | router | `/platform/settings/email-integration` route group | `backend/app/api/v1/platform/email_integration.py` **(new)** |
| `VerificationStatusResponse` | schema | Account status, live-request flag, retry hint | `backend/app/api/v1/auth_verification.py` **(new)** |
| `VerificationResendResponse` | schema | Neutral public-resend outcome and retry hint | `backend/app/api/v1/auth_verification.py` **(new)** |
| `VerificationConfirmResponse` | schema | Verified / already-verified / refusal reason; carries no session | `backend/app/api/v1/auth_verification.py` **(new)** |
| `AuthVerificationRouter` | router | `/auth/verification` route group (status authenticated; resend and confirm public) | `backend/app/api/v1/auth_verification.py` **(new)** |
| `AuthPasswordRouter` | router | Predecessor-owned `/auth` password routes (capability, reset request/redeem, change); reset mail is carried by this change's dispatcher | `backend/app/api/v1/auth_password.py` |
| `InternalPlatformTokenRouter` | router | Predecessor-owned internal `POST /internal/auth/validate-platform-token` (service-certificate guarded); unchanged by this change | `backend/app/api/v1/internal/platform_token.py` |
| `RegistrationAvailabilityResponse` | schema | Public probe: derived availability plus whether registration is open | `backend/app/api/v1/auth_tenant.py` |
| `RegisterAccountResponse` | schema | Verification-required result: created workspace identity, starting email status and attempt outcome; **no token** | `backend/app/api/v1/auth_tenant.py` |
| `LoginPasswordResponse` | schema | Session response on admission; refused unverified accounts receive the distinct `email_not_verified` outcome instead | `backend/app/api/v1/auth_tenant.py` |
| `PUBLIC_PATHS` | constant | JWT allowlist; gains the public verification resend and confirm paths and the public registration availability probe | `backend/app/middleware/auth.py` |
| `BYPASS_PATHS` | constant | Tenant-resolution bypass; gains the public verification resend and confirm paths and the public registration availability probe | `backend/app/middleware/tenant_resolution.py` |
| `EmailIntegrationCard` | component | Availability, provider, sender, configured indicator and actions | `frontend/src/components/platform/EmailIntegrationCard.tsx` **(new)** |
| `EmailIntegrationDialog` | component | Provider-family fields, validation and credential preservation | `frontend/src/components/platform/EmailIntegrationDialog.tsx` **(new)** |
| `TestSendDialog` | component | Recipient input, true outcome and status refresh | `frontend/src/components/platform/TestSendDialog.tsx` **(new)** |
| `RemoveIntegrationDialog` | component | Explicit remove and disable confirmations | `frontend/src/components/platform/RemoveIntegrationDialog.tsx` **(new)** |
| `PlatformDeliveryRecordTable` | component | Delivery record rows: consumer, recipient, outcome, time, reason | `frontend/src/components/platform/PlatformDeliveryRecordTable.tsx` **(new)** |
| `PlatformSettingsPage` | component | Hosts the integration card beside the tenancy switch | `frontend/src/pages/platform/PlatformSettingsPage.tsx` |
| `getPlatformEmailIntegration` | function | Reads the singleton view | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `savePlatformEmailIntegration` | function | Creates/updates/disables the integration | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `removePlatformEmailIntegration` | function | Removes the integration | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `sendPlatformEmailTest` | function | Sends a test message and returns the true outcome | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `listPlatformEmailDeliveries` | function | Reads the delivery record | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `PlatformEmailAvailability` | type | Frontend mirror of the four derived states | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `PlatformEmailIntegrationRead` | type | Frontend view type; configured indicators only | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `PlatformEmailIntegrationWrite` | type | Frontend save/disable input type | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `PlatformEmailTestSendResult` | type | Frontend test-send outcome type | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `PlatformEmailDelivery` | type | Frontend delivery record type | `frontend/src/api/platformEmailApi.ts` **(new)** |
| `getRegistrationAvailability` | function | Reads the public deployment-level registration readiness | `frontend/src/api/verificationApi.ts` |
| `registerAccount` | function | Posts registration; returns the verification-required result with no token | `frontend/src/api/tenantAuthApi.ts` |
| `RegisterAccountResult` | type | Verification-required result: workspace identity, starting email status and attempt outcome; **no token field** | `frontend/src/api/tenantAuthApi.ts` |
| `EmailNotVerifiedOutcome` | type | Typed `email_not_verified` sign-in refusal with its resend affordance | `frontend/src/api/tenantAuthApi.ts` |
| `getEmailVerificationStatus` | function | Reads the account's verification status (authenticated) | `frontend/src/api/verificationApi.ts` **(new)** |
| `resendEmailVerification` | function | Public, throttled resend of the verification message | `frontend/src/api/verificationApi.ts` **(new)** |
| `confirmEmailVerification` | function | Redeems a verification token (public, no session) | `frontend/src/api/verificationApi.ts` **(new)** |
| `EmailVerificationStatus` | type | Live account verification facts (status, verified time, live-request flag, retry hint) | `frontend/src/api/verificationApi.ts` **(new)** |
| `VerificationOutcome` | type | Honest `sent` / `unconfirmed` / `unavailable` delivery outcome | `frontend/src/api/verificationApi.ts` **(new)** |
| `VerificationTokenState` | type | `verified` / `already_verified` / `expired` / `consumed` / `superseded` / `revoked` / `unknown` | `frontend/src/api/verificationApi.ts` **(new)** |
| `VerificationConfirmResult` | type | Confirmation result with its next step; carries no session or token | `frontend/src/api/verificationApi.ts` **(new)** |
| `RegistrationAvailability` | type | Public readiness shape: gate state, derived availability, stable reason and message | `frontend/src/api/verificationApi.ts` **(new)** |
| `getRegistrationUnavailableDetail` | function | Extracts the structured `registration_unavailable` 503 refusal | `frontend/src/api/verificationApi.ts` **(new)** |
| `getEmailNotVerifiedOutcome` | function | Extracts the structured `email_not_verified` sign-in refusal; null for every other failure | `frontend/src/api/tenantAuthApi.ts` |
| `useVerificationResend` | hook | Shared in-flight dedupe, throttle hint and last honest outcome for check-email and the sign-in refusal | `frontend/src/hooks/useVerificationResend.ts` **(new)** |
| `CheckEmailPage` | component | Post-registration screen with address, honest outcome, throttled resend and expiry note; never onboarding | `frontend/src/pages/auth/CheckEmailPage.tsx` **(new)** |
| `AccountSettingsPage` | component | Verified-only account view with verified-time; no prompt, dismiss control or banner | `frontend/src/pages/account/AccountSettingsPage.tsx` **(new)** |
| `VerifyEmailPage` | component | Public success / expired / already-used result that directs the user to sign in; issues no session | `frontend/src/pages/auth/VerifyEmailPage.tsx` **(new)** |
| `PlatformEmailAvailabilityNotice` | component | Shared deployment-level unavailability message | `frontend/src/components/email/PlatformEmailAvailabilityNotice.tsx` **(new)** |
| `SignUpPage` | component | Registration page; routes the verification-required result to the check-email screen and never signs in | `frontend/src/pages/auth/SignUpPage.tsx` |
| `LoginPage` | component | Sign-in entry point; renders the `email_not_verified` refusal with resend and the reset-mail availability note | `frontend/src/pages/auth/LoginPage.tsx` |
| `ForgotPasswordPage` | component | Reset entry point; consumes the availability notice and renders the neutral confirmation / unavailable / throttled / federated states | `frontend/src/pages/auth/ForgotPasswordPage.tsx` |
| `ChangePasswordPage` | component | Signed-in change page; reports the password-changed delivery outcome honestly | `frontend/src/pages/settings/ChangePasswordPage.tsx` |
| `AppShell` | component | Shell; hosts the account menu entry only (no verification banner) | `frontend/src/app/AppShell.tsx` |
| `AppRouter` | component | Route tree; gains `/account`, the check-email route, the public `/verify-email` route and (`platform-user-password-reset`) `/forgot-password`, `/reset-password` and `/settings/security` | `frontend/src/app/AppRouter.tsx` |
| `AuthProvider` | component | Existing auth provider; unchanged by this change | `frontend/src/stores/AuthContext.tsx` |
| `AuthContext` | context | Existing auth context; the account surface reads its claims only, unchanged | `frontend/src/stores/AuthContext.tsx` |
| `useAuthStore` | hook | Existing auth consumer hook; unchanged | `frontend/src/stores/authStore.ts` |
| `AuthClaims` | interface | Typed claims; gains the `platform_account` marker field | `frontend/src/types/index.ts` |
| `useDialogErrorHandler` | hook | Existing dialog error state helper reused by the integration dialogs | `frontend/src/hooks/useDialogErrorHandler.ts` |
| `PermissionDeniedAlert` | component | Existing permission error surface shown in dialogs | `frontend/src/components/permissions/PermissionDeniedAlert.tsx` |
| `apiClient` | module | Shared axios instance with auth/token injection | `frontend/src/api/apiClient.ts` |
| `en.json` | locale resources | All new copy (platform email, verification, availability) | `frontend/src/i18n/locales/en.json` |
| `i18n` | config module | i18next initialisation; only the English locale is loaded | `frontend/src/i18n/config.ts` |
