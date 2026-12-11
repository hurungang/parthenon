# Technical Specification: platform-user-password-reset

## Technical Overview

The feature extends the existing platform-account auth tier in Control Center — it does not add a service, a trust path or an email capability. Two lifecycle operations join register/sign-in: an unauthenticated, non-enumerable **reset request + redemption** pair, and an authenticated **change password**. Reset links are random, single-use, 30-minute tokens whose keyed digest alone is persisted; the token itself exists only in the outgoing email body. Session invalidation is expressed as a monotonic **credential generation** on the account, stamped into platform tokens and compared on validation, so a reset invalidates every session including the requester's while a change only invalidates the others (the acting session is re-minted at the new generation).

Account-lifecycle mail is delivered by the **platform email integration** through `PlatformMailDispatcher`: the singleton integration is configured in platform settings (not a channel designation, not a `PlatformSetting` key), the existing SMTP/SendGrid/Resend provider implementations send the message, and a platform-scoped `PlatformEmailDelivery` record stores one metadata-only row per attempt (no body column, so the reset link can never be persisted). Because delivery is operator-owned, every email-dependent step returns the real outcome (`sent`, `unconfirmed`, `unavailable`, `failed`) instead of assuming success.

Everything runs inside Control Center, the only database gateway. Agent Runtime and Communication Hub gain no new trust path; the hub's local platform-token check is delegated to a Control Center internal validation call rather than reaching the database.

## Component Breakdown

| Component | Responsibility | Location |
|---|---|---|
| Reset-request entity | One row per requested reset: owner, digest-only token reference, status, source, supersede flag, expiry and terminal timestamps | `backend/app/db/models/password_reset_request.py` (new) |
| Account credential generation | Monotonic generation plus change/invalidation timestamps on the platform account; the single invalidation point | `backend/app/db/models/platform_user.py` |
| Password lifecycle service | Issues, resolves and consumes reset tokens; throttles; applies password rules; replaces the credential and advances the generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` (new) |
| Account-lifecycle mail service | Composes reset and change messages and sends them via `PlatformMailDispatcher`; no channel, no `NotificationLog` | `backend/app/services/tenancy/platform_account_mail_service.py` (new) |
| Platform email integration (consumed) | Singleton platform-scoped sender configured in platform settings; supplies the sender identity and credential used by the dispatcher | `backend/app/services/email/platform_mail_dispatcher.py`, `backend/app/db/models/platform_email_integration.py` |
| Platform email delivery record (consumed) | One metadata-only row per attempt (consumer, recipient, outcome, reason); never a body, link or token | `backend/app/db/models/platform_email_delivery.py` |
| Public password routes | Capability probe, reset request and reset redemption under the public `/auth` surface | `backend/app/api/v1/auth_password.py` (new) |
| Authenticated change route | Current-password verification, federated refusal, re-mint of the acting session token | `backend/app/api/v1/auth_password.py` (new) |
| Verification surfaces (consumed) | Registration verification status, resend and confirm, and the verification requirement carried on reset completion | `backend/app/api/v1/auth_verification.py` |
| Token validation tiers (existing, extended) | Platform tier gains a generation comparison; the hub's platform-token path delegates to Control Center | `backend/app/middleware/auth.py` |
| Audit (existing, extended) | Four new event types written through the existing audit service, attributed to the root tenant | `backend/app/db/models/tenant_audit_event.py` |
| Frontend reset surfaces | Forgot-password and reset-password pages, including degraded and link-state panels | `frontend/src/pages/auth/ForgotPasswordPage.tsx`, `frontend/src/pages/auth/ResetPasswordPage.tsx` (new) |
| Frontend change surface | Signed-in change-password page with account-wide notice and inline refusal | `frontend/src/pages/settings/ChangePasswordPage.tsx` (new) |
| Shared auth UI | Password-rules checklist and federated-identity notice reused by both flows | `frontend/src/components/auth/PasswordRulesChecklist.tsx`, `frontend/src/components/auth/FederatedPasswordNotice.tsx` (new) |
| Frontend API client | Typed calls for capability, request, redeem and change | `frontend/src/api/passwordResetApi.ts` (new) |

### Platform email integration (binding)

> **History:** this supersedes the earlier "designated root-tenant notification channel" design. No root-tenant channel is designated, no channel-id platform setting exists, and `NotificationService.send_to_channel` is not used.

Account mail is a consumer of the `platform-email-integration` capability — not new email work:

- Provider implementations are reused unchanged: SMTP, SendGrid and Resend already exist and already receive decrypted provider properties. `PlatformMailDispatcher` selects the provider from the singleton integration.
- Configuration lives in the singleton `PlatformEmailIntegration` (provider family, sender identity, provider fields, operator `enabled`, health facts) and its protected property rows; there is no `NotificationChannel` row, no recipient group and no `PlatformSetting` key on this path.
- Delivery tracking is the platform-scoped `PlatformEmailDelivery` record: one immutable row per attempt with status `pending` → `delivered`/`failed`, consumer, recipient and failure reason — no body column.
- Password reset arrives before any tenant context exists and an account can span workspaces, so mail is sent by the dispatcher against the platform integration, never from a tenant-scoped group, channel or the caller's tenant.
- The genuinely new operator-facing fact is the integration's derived availability (not configured / configured-not-verified / working / failing), read by the capability probe. That is a configuration/health read, not a new delivery entity.

### How the reset token avoids the delivery log (binding)

`PlatformEmailDelivery` has **no body column at all**, so the reset link/token can never be persisted as a second copy of the credential; it records consumer/recipient/outcome metadata only. The reset request row's `token_reference` digest remains the only stored pointer to an issued token, and the raw token exists only in memory between issuance and provider dispatch plus the outbound message. The same rule applies to the password-changed notice, which contains no link at all.

## API Changes

All routes live under the existing `/api/v1/auth` prefix. None of them touches tenant resolution for the sender: the reset flow is account-scoped, and the platform email integration decision never depends on a resolved tenant.

### `GET /auth/password-reset/capability`

- **Auth**: public.
- **Response**: whether account-lifecycle email is currently available, plus the reset-link lifetime in minutes.
- **Purpose**: lets the forgot-password page render the honest unavailable state before submission. Carries no account-derived data, so it is not an enumeration vector.

### `POST /auth/password-reset/request`

- **Auth**: public; per-IP limited.
- **Input**: email address.
- **Response**: one neutral acknowledgement shape — same status, same wording, same next step for an unknown address and a platform account. The body carries the **deployment-level** email availability (the same fact the capability probe returns) and the retry hint when the source is throttled; it never carries a per-address send outcome.
- **Distinct response**: an address that belongs to an account with no password credential (federated-only) receives an explicit "continue with your identity provider" code instead of the neutral acknowledgement. This is the single, deliberate disclosure documented in the data model; no reset row is created.
- **Failure modes**: 429 for per-source throttling; 422 for a syntactically invalid address; account-level throttling produces the neutral response with no mail and no new row.

### `POST /auth/password-reset/redeem`

- **Auth**: public.
- **Input**: the raw token and the new password.
- **Response**: success with no session and no token — the account is signed out everywhere, so the caller must sign in again. Carries the new `credential_version`, the account's `email_status` (an unverified account stays blocked until verification) and the password-changed delivery outcome.
- **Failure modes**: distinguishable reason codes so the UI can offer a new link — expired, consumed, superseded, revoked, unknown (`410`/`400`), a weak candidate (`422`; returned before consumption, leaving the token usable) and a federated account (`409`); 429 for per-source throttling.

### `POST /auth/password/change`

- **Auth**: authenticated platform-issued session.
- **Input**: current password and new password.
- **Response**: a freshly minted platform token at the new credential generation (the acting session stays signed in), the account-wide note, and the change-notice delivery outcome.
- **Failure modes**: wrong current password returns a client-error code that is deliberately **not** 401 (the frontend interceptor treats 401 as session expiry and would sign the user out); federated accounts return a dedicated "managed by your identity provider" code; password-rule rejection; 401 only for a genuinely invalid session.

### Modified internal and platform surfaces

- **`POST /api/v1/internal/auth/validate-platform-token`** — the internal validation route for platform-issued tokens (service-certificate guarded), used by Communication Hub so the signature check *and* the credential-generation check happen in Control Center without giving the hub database access. It answers `200` with `{valid, claims | reason}` so the hub can distinguish a rejection from an unreachable Control Center (both reject at the hub).
- **`GET/PUT/DELETE /platform/settings/email-integration` and `POST .../test-send`** — the operator surface is the singleton platform email integration, not a channel-designation setting. There is no `account_lifecycle_email_channel_id`; the integration carries the sender and credential consumed by `PlatformMailDispatcher`.
- **JWT validation semantics** — the platform tier now rejects a token whose `credential_version` claim generation is older than the account's current generation. Tokens without the claim read as generation zero.

## State Management (frontend)

- **No new global store.** The flows use local component state for form values, validation, submit status, server reason codes and delivery outcomes; the confirmation state of the forgot page is a local view switch, not persisted.
- **Session state stays in the existing auth provider/hook.** A successful change stores the returned token through the hook's token setter, which updates the in-memory claims and broadcasts the token-refreshed event so long-lived surfaces pick it up. A successful reset clears stored tokens and routing state and navigates to sign-in; it never mints a session.
- **The raw reset token is component-local.** It is read from the URL once and never written to local or session storage; success or navigation discards it.
- **Claims drive surface visibility, not authorisation.** The change surface is hidden when the session claims lack the platform-account marker, but the server remains authoritative: a federated session that reaches the route is refused with the dedicated code.
- **Tenant binding is untouched.** The per-tab workspace slug binding is unrelated to credentials and is neither cleared nor altered by these flows.
- **Copy is fully translated.** Every new string, including the rule labels, the account-wide notice and each degraded state, comes from the locale file.

## Data Access Patterns

- **Control Center is the only database gateway.** Reset requests, credential updates, delivery records and audit rows are written in Control Center services. The hub and runtime never read these tables; the hub asks Control Center to validate.
- **Account resolution is unscoped.** The reset request and redemption paths resolve the platform account by normalised email or by digest without a tenant context, because membership is resolved after a successful sign-in, not during recovery. No tenant header is required or trusted.
- **Lookups are non-enumerable by construction.** The handler decides the response shape before and independently of whether a row was created; an absent account produces no row, no mail and no timing-visible branch beyond the ordinary request path.
- **Throttle state is derived, not stored.** Per-account limits read the timestamps of existing request rows; per-source limits use the same in-process sliding-window shape the registration path already uses. No counter or bucket table is introduced.
- **Delivery reads are platform-scoped.** Password mail is sent by `PlatformMailDispatcher` against the singleton platform email integration; it resolves no tenant, channel or group. Delivery evidence lives in the platform-scoped `PlatformEmailDelivery` record, which stores no body (see `platform-email-integration`).
- **Token consumption is a conditional write.** Status transition, credential replacement and generation bump join one transaction, so a redeeming request can neither double-consume nor leave a half-applied credential.
- **No token caching.** Generation checks resolve the account on each validation; no in-process token-validity cache is introduced, so invalidation is effective on the next request rather than after expiry.
- **Audit writes never break the flow.** Lifecycle audit events use the audit service's safe-write variant on rejection paths, and the transactional variant where the event belongs to the same unit of work as the action.

## Code Reference Map

Every symbol named above is listed here. Existing paths were verified on disk; rows marked **(new)** are the planned locations for code this change introduces.

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformUser` | class | Platform account; holds the hashed credential and now the credential generation | `backend/app/db/models/platform_user.py` |
| `TenantUserMembership` | class | Account-to-workspace membership resolved after sign-in; unchanged by this change | `backend/app/db/models/tenant_membership.py` |
| `PasswordResetRequest` | class | New reset-request entity, digest-only token reference, status/source, supersede and expiry | `backend/app/db/models/password_reset_request.py` **(new)** |
| `PasswordResetStatus` | enum | `pending` / `consumed` / `expired` / `revoked` | `backend/app/db/models/password_reset_request.py` **(new)** |
| `PasswordResetSource` | enum | `sign_in_self_service` / `resend_link` / `operator_assisted` | `backend/app/db/models/password_reset_request.py` **(new)** |
| `PlatformEmailIntegration` | class | Singleton platform-scoped sender configured in platform settings (provider family, sender, enabled, health facts) | `backend/app/db/models/platform_email_integration.py` |
| `PlatformEmailIntegrationProperty` | class | Per-key integration property; every value protected at rest under the platform scope | `backend/app/db/models/platform_email_integration.py` |
| `PlatformEmailDelivery` | class | Platform-scoped delivery evidence; stores no body, link, token or credential | `backend/app/db/models/platform_email_delivery.py` |
| `PlatformEmailConsumer` | enum | `registration_verification` / `password_reset` / `password_changed` / `test_send` | `backend/app/db/models/platform_email_delivery.py` |
| `TenantAuditEvent` | class | Existing audit entity used for the four password lifecycle events | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditEventType` | enum | Extended with reset requested/completed/failed and password changed | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditActorType` | enum | Actor classification; account holder or system for password events | `backend/app/db/models/tenant_audit_event.py` |
| `normalize_email` | function | Canonical email form used to resolve the account | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `is_valid_email` | function | Address syntax check reused by the request endpoint | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_password_rules` | function | The only password rule set; reused at reset and change | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `hash_password` | function | bcrypt hashing; the only credential hashing scheme | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `verify_password` | function | Constant-time credential verification for the change flow | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_platform_account_token` | function | Mints the tenant-bound platform JWT; stamps the credential generation under the `credential_version` claim | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PLATFORM_CREDENTIAL_VERSION_CLAIM` | constant | Claim name carrying the account generation (`credential_version`); absent reads as generation 0 | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `platform_token_credential_generation` | function | Reads a token's generation claim: absent → 0, non-numeric → `None` (malformed, rejected) | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_platform_account_token` | function | Signature/claim validation of a platform JWT; generation-free and DB-free | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_platform_token_with_generation` | function | DB-aware validation comparing claim generation to the stored generation | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `authenticate_platform_account` | function | Existing email+password sign-in; unchanged | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PLATFORM_ACCOUNT_TOKEN_EXPIRY_SECONDS` | constant | Existing platform token lifetime | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PlatformPasswordLifecycleService` | class | Orchestrates reset request, redemption and change, including throttling and audit | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.request_reset` | method | Supersedes prior requests, stores the digest, returns the raw token for the mail | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.redeem_reset` | method | Resolves the token, applies rules, consumes it and advances the generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.change_password` | method | Verifies the current password, replaces the credential, returns the new generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.describe_capability` | method | Reports email availability and link lifetime for the probe | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `ResetRequestOutcome` | dataclass | Typed issue result: status, created request, true mail outcome, retry hint | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `ResetRedemptionOutcome` | dataclass | Typed redeem result: status/reason, request/account ids, new generation, true mail outcome | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `ChangePasswordOutcome` | dataclass | Typed change result: status/reason, new generation, true mail outcome | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `ResetTokenState` | enum | `valid` / `expired` / `consumed` / `superseded` / `revoked` / `unknown` / `already_verified` (reserved) | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PasswordLifecycleCapability` | dataclass | `email_available`, derived availability status and `reset_link_ttl_minutes` | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `RESET_TOKEN_TTL_MINUTES` | constant | 30-minute reset-link lifetime | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `SOURCE_THROTTLE_MAX_REQUESTS` / `SOURCE_THROTTLE_WINDOW_SECONDS` | constant | Per-source in-process window (5 per hour) | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `ACCOUNT_THROTTLE_MIN_INTERVAL_SECONDS` / `ACCOUNT_THROTTLE_WINDOW_MAX` / `ACCOUNT_THROTTLE_WINDOW_SECONDS` | constant | Derived per-account throttle (60 s minimum interval, 3 per hour) | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `hash_reset_token` | function | Keyed digest of the raw token; the only stored pointer form | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `reset_request_throttle_check` | function | Per-source sliding-window check returning the retry hint | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformMailDispatcher` | class | The single outbound platform mail path used for password mail | `backend/app/services/email/platform_mail_dispatcher.py` |
| `PlatformMailOutcome` | dataclass | Typed dispatcher result: `sent` / `unconfirmed` / `unavailable` / `failed` | `backend/app/services/email/platform_mail_dispatcher.py` |
| `PlatformEmailDelivery` | class | Platform-scoped delivery evidence; stores no body, link, token or credential | `backend/app/db/models/platform_email_delivery.py` |
| `resolve_platform_email_availability` | function | Derived platform availability used by the capability probe | `backend/app/services/email/platform_email_availability.py` |
| `frontend_base_url` | setting | Browser-facing origin used to build the reset link (`FRONTEND_BASE_URL`) | `backend/app/core/config.py` |
| `PlatformAccountMailService` | class | Composes password lifecycle mail and sends it via `PlatformMailDispatcher` (no channel, no `NotificationLog`) | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PlatformAccountMailService.send_reset_link` | method | Sends the reset mail with the single-use link via consumer `password_reset` | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PlatformAccountMailService.send_change_notice` | method | Sends the no-link password-changed notice via consumer `password_changed` | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `build_reset_link` | function | Builds the absolute reset link from `settings.frontend_base_url` and the raw token | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PasswordMailOutcome` | enum | Lifecycle outcome vocabulary: `sent` / `unconfirmed` / `unavailable` / `failed` / `not_attempted` | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PasswordMailResult` | dataclass | True delivery outcome plus provider detail and delivery record id | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `NotificationService` | class | Existing tenant notification orchestrator; deliberately not on the platform mail path | `backend/app/services/notifications/notification_service.py` |
| `SMTPChannelProvider` | class | Existing SMTP email provider reused unchanged by the platform dispatcher | `backend/app/services/notifications/providers/smtp.py` |
| `SendGridChannelProvider` | class | Existing SendGrid email provider reused unchanged by the platform dispatcher | `backend/app/services/notifications/providers/sendgrid.py` |
| `ResendChannelProvider` | class | Existing Resend email provider reused unchanged by the platform dispatcher | `backend/app/services/notifications/providers/resend.py` |
| `ChannelDeliveryResult` | class | Provider result type carrying success, error and metadata | `backend/app/services/notifications/providers/base.py` |
| `JWTAuthMiddleware` | class | Existing auth middleware; platform tier now enforces the generation | `backend/app/middleware/auth.py` |
| `validate_raw_token` | function | Existing tiered token validation pipeline | `backend/app/middleware/auth.py` |
| `_try_platform_account_token` | function | Platform tier; extended to reject stale credential generations | `backend/app/middleware/auth.py` |
| `authorize_identity` | function | Existing permission gate; unaffected in semantics | `backend/app/api/deps.py` |
| `require_permission` | function | Existing permission dependency factory | `backend/app/api/deps.py` |
| `NoWorkspaceAccessError` | class | Existing structured membership denial, unrelated to password refusals | `backend/app/api/deps.py` |
| `TenantAuditService` | class | Existing single audit writer used by the lifecycle service | `backend/app/services/tenancy/tenant_audit_service.py` |
| `TenantAuditService.record` | method | Transactional audit write for lifecycle events | `backend/app/services/tenancy/tenant_audit_service.py` |
| `TenantAuditService.record_safe` | method | Fire-and-forget audit write for rejection paths | `backend/app/services/tenancy/tenant_audit_service.py` |
| `get_root_tenant_id` | function | Resolves the root tenant for password-lifecycle audit attribution (mail evidence is platform-scoped) | `backend/app/services/tenancy/root_tenant.py` |
| `TenantRegistrationService` | class | Existing self-serve registration service, referenced for the throttle pattern | `backend/app/services/tenancy/tenant_registration_service.py` |
| `TenantRegistrationService.register` | method | Existing registration entry point; unchanged by this change | `backend/app/services/tenancy/tenant_registration_service.py` |
| `_throttle_check` | function | Existing in-process per-IP sliding window used as the throttle pattern | `backend/app/services/tenancy/tenant_registration_service.py` |
| `AuthPasswordRouter` | router | New `/auth` router carrying capability, request, redeem and change | `backend/app/api/v1/auth_password.py` |
| `InternalPlatformTokenRouter` | router | Internal `POST /internal/auth/validate-platform-token` used by Communication Hub (service-certificate guarded) | `backend/app/api/v1/internal/platform_token.py` **(new)** |
| `AuthVerificationRouter` | router | `/auth/verification` routes: authenticated status, public resend and public confirm (used by the verification requirement on reset completion and sign-in) | `backend/app/api/v1/auth_verification.py` |
| `PlatformEmailIntegrationRouter` | router | `/platform/settings/email-integration` route group — the singleton mail configuration the reset path consumes (read/save/remove/test-send/deliveries) | `backend/app/api/v1/platform/email_integration.py` |
| `PlatformEmailDeliveryRead` | schema | Metadata-only delivery row returned by the platform delivery-record endpoint (no body, link or token) | `backend/app/api/v1/platform/email_integration.py` |
| `VERIFICATION_LINK_PATH` | constant | Public frontend verification route `/verify-email`; the link is `<FRONTEND_BASE_URL>/verify-email?token=...` | `backend/app/services/tenancy/email_verification_service.py` |
| `build_verification_link` | function | Builds the absolute verification link from `settings.frontend_base_url` and the raw token | `backend/app/services/tenancy/email_verification_service.py` |
| `validate_platform_token_via_control_center` | function | CH helper calling the CC internal route through `internal_httpx_client`; fail-closed (unreachable = reject) | `backend/app/communication_hub/mcp/cc_client.py` |
| `has_platform_account_marker` | function | Unverified routing hint deciding whether a JWT takes the OIDC path or the CC platform-token path | `backend/app/communication_hub/mcp/cc_client.py` |
| `_validate_token` | function | Hub middleware token validation: OIDC locally, platform tokens via Control Center | `backend/app/communication_hub/middleware/oauth_bearer_auth.py` |
| `LoginPage` | component | Sign-in page; gains the forgot-password entry point and the `email_not_verified` refusal with resend | `frontend/src/pages/auth/LoginPage.tsx` |
| `SignUpPage` | component | Registration page; routes the verification-required result to the check-email screen | `frontend/src/pages/auth/SignUpPage.tsx` |
| `CheckEmailPage` | component | Post-registration check-email screen (route `/check-email`) with resend | `frontend/src/pages/auth/CheckEmailPage.tsx` **(new)** |
| `VerifyEmailPage` | component | Public verification result page (route `/verify-email?token=...`), issues no session | `frontend/src/pages/auth/VerifyEmailPage.tsx` |
| `ForgotPasswordPage` | component | Request form (route `/forgot-password`), neutral confirmation, unavailable and throttled states | `frontend/src/pages/auth/ForgotPasswordPage.tsx` **(new)** |
| `ResetPasswordPage` | component | Token redemption form (route `/reset-password`), valid/expired/used/unusable and success states | `frontend/src/pages/auth/ResetPasswordPage.tsx` **(new)** |
| `ChangePasswordPage` | component | Signed-in change form (route `/settings/security`), account-wide notice and inline refusal | `frontend/src/pages/settings/ChangePasswordPage.tsx` **(new)** |
| `AccountSettingsPage` | component | Verified-only account view (route `/account`) linked to the security change surface | `frontend/src/pages/account/AccountSettingsPage.tsx` |
| `PasswordRulesChecklist` | component | Live length/letter/digit indicators shared by both password forms | `frontend/src/components/auth/PasswordRulesChecklist.tsx` **(new)** |
| `evaluatePasswordRules` / `isPasswordValid` | function | Client mirror of the backend rule set used by the checklist and submit state | `frontend/src/utils/passwordRules.ts` **(new)** |
| `FederatedPasswordNotice` | component | Explains provider-owned credentials and routes the user to the provider | `frontend/src/components/auth/FederatedPasswordNotice.tsx` **(new)** |
| `PasswordMailDeliveryNotice` | component | Honest rendering of the password-lifecycle mail outcome (never a false success) shared by both success surfaces | `frontend/src/components/auth/PasswordMailDeliveryNotice.tsx` **(new)** |
| `AuthProvider` | component | Existing auth provider holding session claims and token state; gains `clearSession` for post-reset teardown | `frontend/src/stores/AuthContext.tsx` |
| `clearSession` | method | Clears stored credential tokens and in-memory claims with no redirect (workspace binding untouched) | `frontend/src/stores/AuthContext.tsx` |
| `useAuthStore` | hook | Existing consumer hook exposing claims, token setter and logout | `frontend/src/stores/authStore.ts` |
| `apiClient` | module | Shared axios instance with auth and tenant-header injection | `frontend/src/api/apiClient.ts` |
| `loginPassword` | function | Existing platform-password sign-in call | `frontend/src/api/tenantAuthApi.ts` |
| `discoverTenant` | function | Existing public tenant discovery call | `frontend/src/api/tenantAuthApi.ts` |
| `requestPasswordReset` | function | Public capability/request call returning the neutral acknowledgement | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `redeemPasswordReset` | function | Public redemption call returning the success or reason code | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `changePassword` | function | Authenticated change call returning the re-minted token | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `getPasswordResetCapability` | function | Public capability probe used to render the unavailable state | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `PASSWORD_RESET_CAPABILITY_QUERY_KEY` | constant | Shared React Query key so the sign-in note and forgot page read one availability fact | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `extractPasswordApiError` | function | Typed extraction of the lifecycle refusal (code / retry hint / weak-password reason) | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `resetLinkStateFromErrorCode` | function | Maps a redemption refusal code to the reset-link panel state | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `AppRouter` | component | Route tree; gains public `/check-email`, `/verify-email`, `/forgot-password`, `/reset-password`, protected `/account` and `/settings/security` | `frontend/src/app/AppRouter.tsx` |
| `AppShell` | component | Application chrome; avatar becomes an account menu with the change entry | `frontend/src/app/AppShell.tsx` |
| `ProtectedRoute` | component | Existing authenticated-route guard used for the change page | `frontend/src/app/ProtectedRoute.tsx` |
