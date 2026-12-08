# Technical Specification: platform-user-password-reset

## Technical Overview

The feature extends the existing platform-account auth tier in Control Center — it does not add a service, a trust path or an email capability. Two lifecycle operations join register/sign-in: an unauthenticated, non-enumerable **reset request + redemption** pair, and an authenticated **change password**. Reset links are random, single-use, 30-minute tokens whose keyed digest alone is persisted; the token itself exists only in the outgoing email body. Session invalidation is expressed as a monotonic **credential generation** on the account, stamped into platform tokens and compared on validation, so a reset invalidates every session including the requester's while a change only invalidates the others (the acting session is re-minted at the new generation).

Account-lifecycle mail rides the **existing notification email subsystem**: a root-tenant email channel is designated through a platform setting, the existing provider implementations send the message, and the existing immutable delivery record still records one row per attempt — with an explicitly redacted body, because that row would otherwise become a second copy of the reset link. Because delivery is optional and operator-owned, every email-dependent step returns the real outcome (`sent`, `unavailable`, `failed`) instead of assuming success.

Everything runs inside Control Center, the only database gateway. Agent Runtime and Communication Hub gain no new trust path; the hub's local platform-token check is delegated to a Control Center internal validation call rather than reaching the database.

## Component Breakdown

| Component | Responsibility | Location |
|---|---|---|
| Reset-request entity | One row per requested reset: owner, digest-only token reference, status, source, supersede flag, expiry and terminal timestamps | `backend/app/db/models/password_reset_request.py` (new) |
| Account credential generation | Monotonic generation plus change/invalidation timestamps on the platform account; the single invalidation point | `backend/app/db/models/platform_user.py` |
| Password lifecycle service | Issues, resolves and consumes reset tokens; throttles; applies password rules; replaces the credential and advances the generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` (new) |
| Account-lifecycle mail service | Resolves the designated root-tenant email channel, composes reset and change messages, sends through the existing dispatch, returns the real outcome | `backend/app/services/tenancy/platform_account_mail_service.py` (new) |
| Notification dispatch (existing, extended) | Adds a direct channel send that takes a separate redacted log body; provider selection and delivery tracking unchanged | `backend/app/services/notifications/notification_service.py` |
| Public password routes | Capability probe, reset request and reset redemption under the public `/auth` surface | `backend/app/api/v1/auth_password.py` (new) |
| Authenticated change route | Current-password verification, federated refusal, re-mint of the acting session token | `backend/app/api/v1/auth_password.py` (new) |
| Platform setting designation | Operator-selected root-tenant account-lifecycle email channel, validated on write | `backend/app/api/v1/platform/settings.py` |
| Token validation tiers (existing, extended) | Platform tier gains a generation comparison; the hub's platform-token path delegates to Control Center | `backend/app/middleware/auth.py` |
| Audit (existing, extended) | Four new event types written through the existing audit service, attributed to the root tenant | `backend/app/db/models/tenant_audit_event.py` |
| Frontend reset surfaces | Forgot-password and reset-password pages, including degraded and link-state panels | `frontend/src/pages/auth/ForgotPasswordPage.tsx`, `frontend/src/pages/auth/ResetPasswordPage.tsx` (new) |
| Frontend change surface | Signed-in change-password page with account-wide notice and inline refusal | `frontend/src/pages/settings/ChangePasswordPage.tsx` (new) |
| Shared auth UI | Password-rules checklist and federated-identity notice reused by both flows | `frontend/src/components/auth/PasswordRulesChecklist.tsx`, `frontend/src/components/auth/FederatedPasswordNotice.tsx` (new) |
| Frontend API client | Typed calls for capability, request, redeem and change | `frontend/src/api/passwordResetApi.ts` (new) |

### Reuse of the notification email subsystem (binding)

Email is **not** new work. The change adds a path onto what already exists:

- Provider implementations are used unchanged: SMTP, SendGrid and Resend providers already exist and already receive decrypted channel properties.
- The channel model, encrypted properties and `ChannelType` enum are unchanged; SMTP, SendGrid and Resend remain the only email types.
- Delivery tracking is unchanged: one immutable delivery record per attempt, with status `pending` → `delivered`/`failed` plus the provider error, written by the existing repository and tracker.
- Recipient groups are **not** used for this mail. Password reset arrives before any tenant context exists and an account can span workspaces, so mail is sent to a designated **root-tenant channel** resolved from a platform setting, never from a tenant-scoped group or the caller's tenant. The delivery record is attributed to the root tenant.
- The genuinely new operator-facing fact is configuration health: whether an account-lifecycle channel is designated and usable. That is a configuration/health read, not a new delivery entity.

### How the reset token avoids the delivery log

The existing delivery record has a non-null body column, so a naive reuse would persist the rendered reset mail — a second copy of the credential. The direct channel send therefore takes **two** bodies: the real body handed to the provider, and the redacted body handed to the delivery record. For password lifecycle mail the recorded body is a fixed, account-neutral description of the attempt (no link, no token, no digest, no recipient-specific secret). The reset request row's digest field remains the only stored pointer to an issued token, and the raw token exists only in memory between issuance and provider dispatch. The same rule applies to the password-changed notice, which contains no link at all.

## API Changes

All routes live under the existing `/api/v1/auth` prefix. None of them touches tenant resolution for the sender: the reset flow is account-scoped, and the platform channel decision never depends on a resolved tenant.

### `GET /auth/password-reset/capability`

- **Auth**: public.
- **Response**: whether account-lifecycle email is currently available, plus the reset-link lifetime in minutes.
- **Purpose**: lets the forgot-password page render the honest unavailable state before submission. Carries no account-derived data, so it is not an enumeration vector.

### `POST /auth/password-reset/request`

- **Auth**: public; per-IP limited.
- **Input**: email address.
- **Response**: one neutral acknowledgement shape — same status, same wording, same next step for an unknown address and a platform account. Includes the email availability/send outcome and the retry hint when the source is throttled.
- **Distinct response**: an address that belongs to an account with no password credential (federated-only) receives an explicit "continue with your identity provider" code instead of the neutral acknowledgement. This is the single, deliberate disclosure documented in the data model; no reset row is created.
- **Failure modes**: 429 for per-source throttling; 422 for a syntactically invalid address; account-level throttling produces the neutral response with no mail and no new row.

### `POST /auth/password-reset/redeem`

- **Auth**: public.
- **Input**: the raw token and the new password.
- **Response**: success with no session and no token — the account is signed out everywhere, so the caller must sign in again. Carries the password-changed delivery outcome.
- **Failure modes**: `expired`, `consumed`, `unusable` reason codes so the UI can offer a new link; password-rule rejection returned before consumption, leaving the token usable; 429 for per-source throttling.

### `POST /auth/password/change`

- **Auth**: authenticated platform-issued session.
- **Input**: current password and new password.
- **Response**: a freshly minted platform token at the new credential generation (the acting session stays signed in), the account-wide note, and the change-notice delivery outcome.
- **Failure modes**: wrong current password returns a client-error code that is deliberately **not** 401 (the frontend interceptor treats 401 as session expiry and would sign the user out); federated accounts return a dedicated "managed by your identity provider" code; password-rule rejection; 401 only for a genuinely invalid session.

### Modified internal and platform surfaces

- **`POST /internal/auth/...`** — a new internal validation route for platform-issued tokens, used by Communication Hub so the generation check happens in Control Center without giving the hub database access.
- **`PUT /platform/settings/{key}`** — the account-lifecycle channel key gains write validation: existing channel, root tenant, active, email type.
- **JWT validation semantics** — the platform tier now rejects a token whose generation claim is older than the account's current generation. Tokens without the claim read as generation zero.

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
- **Delivery reads are root-tenant scoped.** The designated channel is fetched through the repository with the root tenant id, so a tenant-scoped channel can never be selected; the delivery record is attributed to the root tenant.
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
| `ChannelType` | enum | Email and webhook channel types; SMTP/SendGrid/Resend are the email set | `backend/app/db/models/notifications.py` |
| `SourceType` | enum | Notification source, extended with `password_reset` and `password_changed` | `backend/app/db/models/notifications.py` |
| `DeliveryStatus` | enum | `pending` / `delivered` / `failed` for each delivery attempt | `backend/app/db/models/notifications.py` |
| `NotificationChannel` | class | Configured outbound channel; the designated account-lifecycle channel is a root-tenant email channel | `backend/app/db/models/notifications.py` |
| `ChannelProperty` | class | Encrypted per-channel configuration, decrypted at send time | `backend/app/db/models/notifications.py` |
| `NotificationLog` | class | Immutable per-attempt delivery record; body kept redacted for password mail | `backend/app/db/models/notifications.py` |
| `TenantAuditEvent` | class | Existing audit entity used for the four password lifecycle events | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditEventType` | enum | Extended with reset requested/completed/failed and password changed | `backend/app/db/models/tenant_audit_event.py` |
| `TenantAuditActorType` | enum | Actor classification; account holder or system for password events | `backend/app/db/models/tenant_audit_event.py` |
| `PlatformSetting` | class | Tenant-agnostic key/value store holding the designated channel key | `backend/app/db/models/platform_setting.py` |
| `PlatformSettingCategory` | enum | Setting scope; the channel key is platform scope | `backend/app/db/models/platform_setting.py` |
| `normalize_email` | function | Canonical email form used to resolve the account | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `is_valid_email` | function | Address syntax check reused by the request endpoint | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_password_rules` | function | The only password rule set; reused at reset and change | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `hash_password` | function | bcrypt hashing; the only credential hashing scheme | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `verify_password` | function | Constant-time credential verification for the change flow | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_platform_account_token` | function | Mints the tenant-bound platform JWT; now stamps the credential generation | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_platform_account_token` | function | Signature/claim validation of a platform JWT; generation-free and DB-free | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_platform_token_with_generation` | function | New DB-aware validation comparing claim generation to the stored generation | `backend/app/services/tenancy/platform_account_auth_service.py` **(new)** |
| `authenticate_platform_account` | function | Existing email+password sign-in; unchanged | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PLATFORM_ACCOUNT_TOKEN_EXPIRY_SECONDS` | constant | Existing platform token lifetime | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PlatformPasswordLifecycleService` | class | Orchestrates reset request, redemption and change, including throttling and audit | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.request_reset` | method | Supersedes prior requests, stores the digest, returns the raw token for the mail | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.redeem_reset` | method | Resolves the token, applies rules, consumes it and advances the generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.change_password` | method | Verifies the current password, replaces the credential, returns the new generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformPasswordLifecycleService.describe_capability` | method | Reports email availability and link lifetime for the probe | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `hash_reset_token` | function | Keyed digest of the raw token; the only stored pointer form | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `reset_request_throttle_check` | function | Per-source sliding-window check returning the retry hint | `backend/app/services/tenancy/platform_password_lifecycle_service.py` **(new)** |
| `PlatformAccountMailService` | class | Composes and sends password lifecycle mail over the existing dispatch | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PlatformAccountMailService.send_reset_link` | method | Sends the reset mail with the single-use link and a redacted log body | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `PlatformAccountMailService.send_change_notice` | method | Sends the password-changed notice with no link | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `resolve_account_lifecycle_channel` | function | Resolves the designated channel from the platform setting and validates it is usable | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `ACCOUNT_LIFECYCLE_EMAIL_CHANNEL_KEY` | constant | Platform setting key naming the designated root-tenant email channel | `backend/app/services/tenancy/platform_account_mail_service.py` **(new)** |
| `NotificationService` | class | Existing notification orchestrator | `backend/app/services/notifications/notification_service.py` |
| `NotificationService.send_to_group` | method | Existing group-based send used by other features; not used for password mail | `backend/app/services/notifications/notification_service.py` |
| `NotificationService.send_to_channel` | method | New direct channel send taking the real body and a separate redacted log body | `backend/app/services/notifications/notification_service.py` **(new)** |
| `NotificationRepository` | class | Existing async repository for channels, groups and delivery records | `backend/app/services/notifications/repository.py` |
| `NotificationRepository.get_channel` | method | Tenant-scoped channel fetch used to resolve the designated channel | `backend/app/services/notifications/repository.py` |
| `NotificationRepository.get_channel_properties` | method | Loads encrypted channel properties for decryption at send time | `backend/app/services/notifications/repository.py` |
| `NotificationRepository.create_notification_log` | method | Creates the pending delivery record; receives the redacted body for password mail | `backend/app/services/notifications/repository.py` |
| `NotificationRepository.update_log_status` | method | Records the terminal delivery status and provider error | `backend/app/services/notifications/repository.py` |
| `DeliveryTracker` | class | Existing delivery outcome recorder and telemetry emitter | `backend/app/services/notifications/delivery_tracker.py` |
| `DeliveryTracker.record` | method | Persists status, error and metadata and emits the delivery metric | `backend/app/services/notifications/delivery_tracker.py` |
| `SMTPChannelProvider` | class | Existing SMTP email provider used unchanged | `backend/app/services/notifications/providers/smtp.py` |
| `SendGridChannelProvider` | class | Existing SendGrid email provider used unchanged | `backend/app/services/notifications/providers/sendgrid.py` |
| `ResendChannelProvider` | class | Existing Resend email provider used unchanged | `backend/app/services/notifications/providers/resend.py` |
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
| `get_root_tenant_id` | function | Resolves the root tenant for delivery-record attribution | `backend/app/services/tenancy/root_tenant.py` |
| `PlatformSettingsService` | class | Cached platform-setting reads/writes with auditing | `backend/app/services/tenancy/platform_settings_service.py` |
| `PlatformSettingsService.get_setting` | method | Reads the designated channel key | `backend/app/services/tenancy/platform_settings_service.py` |
| `PlatformSettingsService.set_setting` | method | Writes the designated channel key and audits the change | `backend/app/services/tenancy/platform_settings_service.py` |
| `PlatformSettingsService.seed_defaults` | method | Idempotent startup seeding; the channel key is seeded absent | `backend/app/services/tenancy/platform_settings_service.py` |
| `TenantRegistrationService` | class | Existing self-serve registration service, referenced for the throttle pattern | `backend/app/services/tenancy/tenant_registration_service.py` |
| `TenantRegistrationService.register` | method | Existing registration entry point; unchanged | `backend/app/services/tenancy/tenant_registration_service.py` |
| `_throttle_check` | function | Existing in-process per-IP sliding window used as the throttle pattern | `backend/app/services/tenancy/tenant_registration_service.py` |
| `AuthPasswordRouter` | router | New `/auth` router carrying capability, request, redeem and change | `backend/app/api/v1/auth_password.py` **(new)** |
| `LoginPage` | component | Sign-in page; gains the forgot-password entry point | `frontend/src/pages/auth/LoginPage.tsx` |
| `SignUpPage` | component | Existing registration page, referenced for form conventions | `frontend/src/pages/auth/SignUpPage.tsx` |
| `ForgotPasswordPage` | component | Request form, neutral confirmation, unavailable and throttled states | `frontend/src/pages/auth/ForgotPasswordPage.tsx` **(new)** |
| `ResetPasswordPage` | component | Token redemption form with valid/expired/used/unusable and success states | `frontend/src/pages/auth/ResetPasswordPage.tsx` **(new)** |
| `ChangePasswordPage` | component | Signed-in change form with account-wide notice and inline refusal | `frontend/src/pages/settings/ChangePasswordPage.tsx` **(new)** |
| `PasswordRulesChecklist` | component | Live length/letter/digit indicators shared by both password forms | `frontend/src/components/auth/PasswordRulesChecklist.tsx` **(new)** |
| `FederatedPasswordNotice` | component | Explains provider-owned credentials and routes the user to the provider | `frontend/src/components/auth/FederatedPasswordNotice.tsx` **(new)** |
| `AuthProvider` | component | Existing auth provider holding session claims and token state | `frontend/src/stores/AuthContext.tsx` |
| `useAuthStore` | hook | Existing consumer hook exposing claims, token setter and logout | `frontend/src/stores/authStore.ts` |
| `apiClient` | module | Shared axios instance with auth and tenant-header injection | `frontend/src/api/apiClient.ts` |
| `loginPassword` | function | Existing platform-password sign-in call | `frontend/src/api/tenantAuthApi.ts` |
| `discoverTenant` | function | Existing public tenant discovery call | `frontend/src/api/tenantAuthApi.ts` |
| `requestPasswordReset` | function | Public capability/request call returning the neutral acknowledgement | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `redeemPasswordReset` | function | Public redemption call returning the success or reason code | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `changePassword` | function | Authenticated change call returning the re-minted token | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `getPasswordResetCapability` | function | Public capability probe used to render the unavailable state | `frontend/src/api/passwordResetApi.ts` **(new)** |
| `AppRouter` | component | Route tree; gains the two public routes and the protected change route | `frontend/src/app/AppRouter.tsx` |
| `AppShell` | component | Application chrome; avatar becomes an account menu with the change entry | `frontend/src/app/AppShell.tsx` |
| `ProtectedRoute` | component | Existing authenticated-route guard used for the change page | `frontend/src/app/ProtectedRoute.tsx` |
