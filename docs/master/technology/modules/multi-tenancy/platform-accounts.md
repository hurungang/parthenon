# Multi-Tenancy — Platform Accounts & Lifecycle

> Part of the [multi-tenancy hub](tech-spec.md) · [technology documentation](../../README.md).

## Overview

Platform-issued accounts are the identity tier that does not depend on an OIDC provider: an email + password credential held by Control Center. This page covers their whole lifecycle — self-serve registration, the email-verification admission gate, password reset and change with account-wide session invalidation, password sign-in with workspace selection, and the resulting frontend surfaces. Licensing, quotas and membership roles live in [licensing and quotas](licensing-and-quotas.md).

**Registration is account-first and issues no session.** `POST /api/v1/auth/register` commits account, workspace and root membership together, then opens a verification request and attempts delivery. The response carries no token, so the browser cannot enter an authenticated state before verification.

**Verification is a hard gate.** `email_status` on the platform account is the sign-in admission gate. An unverified account is refused at sign-in with the distinct `email_not_verified` outcome (wrong passwords still return the generic failure), and confirmation admits the account without ever minting a session. Self-serve registration itself is refused before any write when platform email cannot send — see the deployment-level availability rules in [notifications](../notifications/tech-spec.md).

**Password lifecycle.** Reset is a public, non-enumerable request/redeem pair over random single-use 30-minute tokens (only a keyed digest is stored); change is authenticated. Both advance a monotonic **credential generation** on the account that is stamped into platform tokens and compared on validation, so a reset invalidates every session and a change invalidates the others while the acting session is re-minted.

**Sign-in and workspace selection.** One session is still one workspace. When an account holds several active memberships, `login-password` returns a short-lived, single-purpose **selection credential** (subject + allowed workspace ids) instead of a session; `select-workspace` re-checks the membership and tenant status and returns the tenant-bound session. The selection credential is explicitly not a bearer token and is rejected by the API auth path.

Account mail is a consumer of the [platform email integration](../notifications/tech-spec.md) (`PlatformMailDispatcher`, `PlatformEmailDelivery`); no tenant channel, recipient group or `NotificationLog` is involved, and delivery records carry no body, link or token.

---

## Key components

| Component | Description |
|-----------|-------------|
| Platform account state | `PlatformUser` credential, `email_status` / `email_verified_at`, `credential_version` plus change/invalidation timestamps — the single admission and invalidation point |
| Registration | `TenantRegistrationService` gate-then-commit-then-send; no token, no partial write, no rollback on a post-commit send failure |
| Verification | `EmailVerificationService` issue / supersede / throttle / consume / status; digest-only requests; public resend and confirm |
| Password lifecycle | `PlatformPasswordLifecycleService` request / redeem / change / capability probe with derived throttles and audit |
| Account mail | `PlatformAccountMailService` composes reset and change notices and sends them through the platform dispatcher, reporting the true outcome |
| Admission checks | Password verification plus `check_platform_account_admitted`; credential-generation validation for platform tokens |
| Workspace selection | Active-membership listing, signed selection credential, selection exchange |
| Mail availability | Consumed from `resolve_platform_email_availability` (registration admission and the reset capability probe read the same fact) |
| Frontend | Check-email, verify-email, forgot/reset/change password, account settings, verification resend hook, shared password UI |

---

## Flows and invariants

| Flow | Invariant |
|------|-----------|
| Registration | Gate evaluated before any write; account/workspace/membership commit together; no session; a failed send leaves the account unverified and reported honestly |
| Resend | Public (an unverified user has no session), throttled from request history, neutral for unknown addresses, supersedes older pending requests |
| Confirmation | `pending → used`, `email_status = verified` and the verified timestamp commit in one transaction; a re-opened used link reports already verified with no write |
| Reset request | Same acknowledgement for unknown and known addresses; federated-only accounts get the single deliberate "use your identity provider" code; account throttling sends no mail |
| Reset redemption | Conditional write of status + credential + generation; weak candidates rejected before consumption, leaving the token usable |
| Change password | Wrong current password is a client error, deliberately not 401 (the frontend treats 401 as session expiry) |
| Token validation | A platform token older than the account's current generation is rejected; a token without the claim reads as generation zero |
| Sign-in | One membership (or a matching explicit workspace) → session; several → selection required (not an error); none → the existing no-access refusal |
| Selection exchange | Membership and tenant status re-read at exchange time; an expired/invalid credential is a 401 that returns the user to sign-in |
| Verification workspace | The request stores an optional workspace; older token-only links keep working by deriving the workspace from the account |

---

## API Endpoints

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `POST` | `/api/v1/auth/register` | public | Account-first registration behind the email gate; returns a verification-required result with no token |
| `GET` | `/api/v1/auth/registration/availability` | public | Deployment-level readiness of self-serve registration (identical for every visitor) |
| `POST` | `/api/v1/auth/login-password` | public | Credential sign-in with an optional `workspace`; session, selection-required result, or the no-access / `email_not_verified` refusal |
| `POST` | `/api/v1/auth/select-workspace` | public | Exchanges the selection credential plus a workspace for the tenant-bound session |
| `GET` | `/api/v1/auth/tenant-memberships` | JWT | The caller's active memberships (chooser fallback) |
| `GET` | `/api/v1/auth/verification/status` | JWT | Account verification status, live-request flag, resend retry hint |
| `POST` | `/api/v1/auth/verification/resend` | public | Throttled, neutral resend that targets an optional workspace |
| `POST` | `/api/v1/auth/verification/confirm` | public | Redeems a token; issues no session; returns the workspace when known |
| `GET` | `/api/v1/auth/password-reset/capability` | public | Whether account mail is available plus the reset-link lifetime |
| `POST` | `/api/v1/auth/password-reset/request` | public | Non-enumerable reset request over the platform integration |
| `POST` | `/api/v1/auth/password-reset/redeem` | public | Consumes the token, replaces the credential and advances the generation; no session |
| `POST` | `/api/v1/auth/password/change` | JWT | Current-password verified change; returns a token minted at the new generation |
| `POST` | `/api/v1/internal/auth/validate-platform-token` | service cert | Platform-token validation (signature + generation) for Communication Hub; never touches the database from CH |

---

## Data Access Patterns

- **Control Center only.** Accounts, verification/reset requests, delivery records and audit rows are read and written by CC services. CH validates platform tokens by calling CC; AR never participates.
- **Account resolution is unscoped.** Registration, verification and reset resolve the account by normalised email, subject or digest without a tenant context; membership is resolved only after a successful sign-in.
- **Non-enumerable by construction.** Response shape is chosen before and independently of whether an account or row exists.
- **Throttles are derived.** Per-account limits read existing request timestamps; per-source limits use the in-process sliding window already used by registration. No counter table.
- **Consumption is a conditional write.** Status transition, credential replacement and generation bump join one transaction; exactly-once, never half applied.
- **No token cache.** Generation is compared on every validation so invalidation is effective on the next request.
- **Audit never breaks the flow.** Lifecycle events use the safe-write variant on rejection paths and the transactional variant where the event belongs to the action's unit of work, attributed to the root tenant.
- **The raw token is never persisted.** Only the keyed digest is stored; the raw token exists in memory and the outbound link only.

---

## Code Reference Map

### Models and account state

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformUser` / `PlatformUser.email_status` / `.email_verified_at` | model / fields | Platform account; email-status admission gate, grandfathered verified for pre-existing rows | `backend/app/db/models/platform_user.py` |
| `PlatformUser.credential_version` / `.password_changed_at` / `.credential_invalidated_at` | fields | Monotonic generation (account-wide session invalidation) and lifecycle timestamps | `backend/app/db/models/platform_user.py` |
| `EmailStatus` | enum | `unverified` / `verified` | `backend/app/db/models/platform_user.py` |
| `EmailVerificationRequest` | model | Single-use expiring request bound to the account, the registered address and an optional workspace | `backend/app/db/models/email_verification_request.py` |
| `EmailVerificationRequestStatus` / `EmailVerificationRequestSource` | enums | `pending` / `used` / `expired` / `superseded` / `revoked`; `registration` / `resend` / `operator_assisted` | `backend/app/db/models/email_verification_request.py` |
| `PasswordResetRequest` | model | Reset request with digest-only token reference, status, source, supersede flag and expiry | `backend/app/db/models/password_reset_request.py` |
| `PasswordResetStatus` / `PasswordResetSource` | enums | `pending` / `consumed` / `expired` / `revoked`; `sign_in_self_service` / `resend_link` / `operator_assisted` | `backend/app/db/models/password_reset_request.py` |
| `TenantAuditEventType` additions | enum values | Verification, platform-email, password lifecycle and `workspace_sign_in` events | `backend/app/db/models/tenant_audit_event.py` |
| `platform_email_integration_and_verification` | migration | Creates the platform email tables, verification requests and account email status; seven audit members | `backend/alembic/versions/8f3940ed743a_platform_email_integration_and_.py` |
| `platform_user_password_reset` | migration | Creates `password_reset_requests`, adds the credential generation and lifecycle timestamps; backfills zero | `backend/alembic/versions/2fa75d5b298e_platform_user_password_reset.py` |
| `email_verification_workspace` | migration | Nullable workspace FK on verification requests; adds the `workspace_sign_in` audit member | `backend/alembic/versions/08cb23325fe1_email_verification_workspace.py` |

### Registration, verification and account mail

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `TenantRegistrationService` / `.register` | class / method | Gate before any write; commits account + workspace + root membership; issues no session | `backend/app/services/tenancy/tenant_registration_service.py` |
| `RegistrationResult` | dataclass | Verification-required outcome: workspace identity, starting email status, attempt outcome; no token field | `backend/app/services/tenancy/tenant_registration_service.py` |
| `EmailVerificationService` | class | Issue, supersede, throttle, consume and publicly resend verification requests | `backend/app/services/tenancy/email_verification_service.py` |
| `EmailVerificationService.issue_verification` / `.resend_verification` | methods | Supersede pending requests and attempt delivery; resend is public, neutral and throttled | `backend/app/services/tenancy/email_verification_service.py` |
| `EmailVerificationService.consume_verification` / `.get_status` | methods | One-transaction redemption with verified stamping (no session); account status and retry hint | `backend/app/services/tenancy/email_verification_service.py` |
| `generate_verification_token` / `hash_verification_token` | functions | High-entropy raw token (link only) and its keyed, purpose-separated digest | `backend/app/services/tenancy/email_verification_service.py` |
| `build_verification_link` / `compose_verification_message` | functions | Link (with optional workspace parameter) and plain-text message naming the workspace | `backend/app/services/tenancy/email_verification_service.py` |
| `resolve_workspace_tenant` | function | Stored workspace when known, otherwise the account's default-first active workspace | `backend/app/services/tenancy/email_verification_service.py` |
| `VerificationIssueStatus` / `VerificationResendStatus` / `VerificationTokenState` | enums | Issue, resend and confirmation vocabulary | `backend/app/services/tenancy/email_verification_service.py` |
| `VerificationIssueOutcome` / `VerificationResendOutcome` / `VerificationConsumeOutcome` / `VerificationStatus` | dataclasses | Typed verification results including the workspace where known | `backend/app/services/tenancy/email_verification_service.py` |
| `VERIFICATION_TOKEN_TTL_HOURS` / `VERIFICATION_LINK_PATH` / `VERIFICATION_LINK_WORKSPACE_PARAM` / `VERIFICATION_RESEND_INTERVAL_SECONDS` / `VERIFICATION_RESEND_WINDOW_MAX` | constants | 24-hour lifetime, public route, workspace parameter and resend throttle | `backend/app/services/tenancy/email_verification_service.py` |
| `PlatformAccountMailService` | class | Composes reset and change messages and sends them through `PlatformMailDispatcher`; no channel, no `NotificationLog` | `backend/app/services/tenancy/platform_account_mail_service.py` |
| `PlatformAccountMailService.send_reset_link` / `.send_change_notice` | methods | Single-use reset link (`password_reset`) and the no-link change notice (`password_changed`) | `backend/app/services/tenancy/platform_account_mail_service.py` |
| `build_reset_link` / `PasswordMailOutcome` / `PasswordMailResult` | function / enum / dataclass | Absolute reset link from the configured frontend base URL; true delivery outcome vocabulary and result | `backend/app/services/tenancy/platform_account_mail_service.py` |

### Password lifecycle

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformPasswordLifecycleService` | class | Orchestrates reset request/redemption/change with throttling, rules and audit | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `PlatformPasswordLifecycleService.request_reset` / `.redeem_reset` / `.change_password` | methods | Supersede + issue; resolve + validate + consume + advance the generation; verify current password and return the new generation | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `PlatformPasswordLifecycleService.describe_capability` | method | Reports mail availability (from the platform availability resolver) and reset-link lifetime | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `ResetRequestOutcome` / `ResetRedemptionOutcome` / `ChangePasswordOutcome` / `PasswordLifecycleCapability` | dataclasses | Typed lifecycle results and the capability projection | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `ResetTokenState` / `ResetRequestStatus` / `ResetRedemptionStatus` / `ChangePasswordStatus` | enums | Lifecycle state and refusal vocabulary | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `generate_reset_token` / `hash_reset_token` / `reset_request_throttle_check` | functions | Raw token, keyed digest, per-source sliding-window throttle returning a retry hint | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |
| `RESET_TOKEN_TTL_MINUTES` / `SOURCE_THROTTLE_*` / `ACCOUNT_THROTTLE_*` | constants | 30-minute link; per-source and derived per-account limits | `backend/app/services/tenancy/platform_password_lifecycle_service.py` |

### Admission, credentials and token validation

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `authenticate_platform_account` | function | Verifies credentials and resolves all active memberships (or a workspace-filtered one) | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `check_platform_account_admitted` / `PlatformAccountEmailNotVerifiedError` / `EMAIL_NOT_VERIFIED_CODE` | function / exception / constant | Sign-in admission after password verification; distinct `email_not_verified` refusal with a resend affordance | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `normalize_email` / `is_valid_email` / `normalize_workspace` | functions | Canonical address and workspace forms reused across flows | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_password_rules` / `hash_password` / `verify_password` | functions | The only password rule set and bcrypt hashing/verification | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_platform_account_token` | function | Mints the tenant-bound platform JWT and stamps the credential generation | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `PLATFORM_CREDENTIAL_VERSION_CLAIM` / `platform_token_credential_generation` | constant / function | Generation claim (absent reads as 0; malformed rejected) and its reader | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_platform_account_token` / `validate_platform_token_with_generation` | functions | Signature/claim validation (DB-free) and the DB-aware generation comparison | `backend/app/services/tenancy/platform_account_auth_service.py` |

### Workspace selection

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `list_active_memberships` / `WorkspaceMembership` | function / dataclass | Active memberships (active membership + active tenant, ordered default-first) | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `select_workspace_membership` | function | Matches a normalized workspace address against the active memberships | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_workspace_selection_token` / `validate_workspace_selection_token` / `WorkspaceSelectionClaims` | functions / dataclass | Short-lived single-purpose selection credential carrying the subject and allowed workspace ids | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `WORKSPACE_SELECTION_CLAIM` / `WORKSPACE_SELECTION_PURPOSE` / `WORKSPACE_SELECTION_ALLOWED_TENANTS_CLAIM` / `WORKSPACE_SELECTION_TTL_SECONDS` | constants | Selection-credential shape and minutes-scale TTL (code constant, no new env var) | `backend/app/services/tenancy/platform_account_auth_service.py` |

### API and middleware

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `register_account` / `RegistrationAvailabilityResponse` / `RegisterAccountResponse` | endpoint / schemas | Registration behind the gate; verification-required response with no token | `backend/app/api/v1/auth_tenant.py` |
| `login_password` | endpoint | Password sign-in with optional workspace; session or selection result | `backend/app/api/v1/auth_tenant.py` |
| `select_workspace` / `WorkspaceChoice` | endpoint / schema | Selection exchange and the chooser entry (id, slug, name, your role, default flag) | `backend/app/api/v1/auth_tenant.py` |
| `list_my_tenant_memberships` | endpoint | Existing membership listing used by the chooser fallback | `backend/app/api/v1/auth_tenant.py` |
| `AuthVerificationRouter` / `verification_status` / `resend_verification` / `confirm_verification` | router / endpoints | `/auth/verification` status (authenticated), public resend and public confirm (workspace returned when known) | `backend/app/api/v1/auth_verification.py` |
| `VerificationStatusResponse` / `VerificationResendResponse` / `VerificationConfirmResponse` | schemas | Verification response contracts; confirmation carries no session | `backend/app/api/v1/auth_verification.py` |
| `AuthPasswordRouter` / `password_reset_capability` / `request_password_reset` / `redeem_password_reset` / `change_platform_password` | router / endpoints | Public capability/request/redeem and the authenticated change | `backend/app/api/v1/auth_password.py` |
| `InternalPlatformTokenRouter` / `validate_platform_token_internal` | router / endpoint | Service-certificate-guarded platform-token validation for Communication Hub | `backend/app/api/v1/internal/platform_token.py` |
| `PUBLIC_PATHS` / `BYPASS_PATHS` | constants | JWT allowlist and tenant-resolution bypass for the public verification and registration-availability routes | `backend/app/middleware/auth.py`, `backend/app/middleware/tenant_resolution.py` |
| `validate_raw_token` / `_try_platform_account_token` | functions | Tiered validation; the platform tier now rejects stale credential generations | `backend/app/middleware/auth.py` |
| `validate_platform_token_via_control_center` / `has_platform_account_marker` / `_validate_token` | functions | CH platform-token path: locally-marked tokens validated by CC, fail-closed when CC is unreachable | `backend/app/communication_hub/mcp/cc_client.py`, `backend/app/communication_hub/middleware/oauth_bearer_auth.py` |

### Frontend

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `tenantAuthApi` (`registerAccount`, `loginPassword`, `selectWorkspace`, `getEmailNotVerifiedOutcome`) | module | Registration (no token result), sign-in with selection, exchange, and typed refusal extraction | `frontend/src/api/tenantAuthApi.ts` |
| `verificationApi` | module | Public registration availability, account status, resend and confirmation clients with typed extraction helpers | `frontend/src/api/verificationApi.ts` |
| `passwordResetApi` | module | Capability, request, redeem and change clients, shared query key and refusal/link-state mapping | `frontend/src/api/passwordResetApi.ts` |
| `useVerificationResend` | hook | Shared in-flight dedupe, throttle hint and last honest outcome for check-email and the sign-in refusal | `frontend/src/hooks/useVerificationResend.ts` |
| `evaluatePasswordRules` / `isPasswordValid` | functions | Client mirror of the backend rule set | `frontend/src/utils/passwordRules.ts` |
| `CheckEmailPage` | component | Post-registration screen: address, honest outcome, throttled resend, expiry note; never onboarding | `frontend/src/pages/auth/CheckEmailPage.tsx` |
| `VerifyEmailPage` | component | Public success/expired/already-used result naming the workspace; directs the user to sign in | `frontend/src/pages/auth/VerifyEmailPage.tsx` |
| `ForgotPasswordPage` / `ResetPasswordPage` | components | Neutral reset request, degraded/unavailable states, and token redemption with link-state panels | `frontend/src/pages/auth/ForgotPasswordPage.tsx`, `ResetPasswordPage.tsx` |
| `ChangePasswordPage` | component | Signed-in change form with account-wide notice and inline refusal | `frontend/src/pages/settings/ChangePasswordPage.tsx` |
| `AccountSettingsPage` | component | Verified-only account view linked to the security change surface | `frontend/src/pages/account/AccountSettingsPage.tsx` |
| `SignUpPage` / `LoginPage` | components | Registration routing to check-email (never signed in); workspace sign-in, chooser, forgot-password entry and the `email_not_verified` refusal | `frontend/src/pages/auth/SignUpPage.tsx`, `LoginPage.tsx` |
| `PasswordRulesChecklist` / `FederatedPasswordNotice` / `PasswordMailDeliveryNotice` / `PlatformEmailAvailabilityNotice` | components | Shared rule checklist, provider-owned credential notice, honest mail outcome and deployment-level availability message | `frontend/src/components/auth/`, `frontend/src/components/email/PlatformEmailAvailabilityNotice.tsx` |
| `AuthProvider.clearSession` | method | Clears stored tokens and claims after a reset without redirecting (workspace binding untouched) | `frontend/src/stores/AuthContext.tsx` |
| `AppRouter` | component | Adds `/check-email`, public `/verify-email`, `/forgot-password`, `/reset-password`, `/:slug/login`, plus protected `/account` and `/settings/security` | `frontend/src/app/AppRouter.tsx` |
| `AppShell` | component | Account menu entry for the account/security surfaces (no verification banner) | `frontend/src/app/AppShell.tsx` |

### Tests

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `test_platform_email_integration_api` / `test_platform_email_schema` | tests | Integration settings surface, singleton semantics and real-schema invariants | `backend/tests/api/v1/test_platform_email_integration_api.py`, `backend/tests/db/test_platform_email_schema.py` |
| `test_platform_email_secrets` / `test_platform_email_permissions` | tests | Platform-scope property protection and `platform::settings` gating | `backend/tests/core/test_platform_email_secrets.py`, `backend/tests/security/test_platform_email_permissions.py` |
| `test_email_verification_api` / `test_email_verification_workspace_schema` | tests | Verification issue/resend/confirm, admission refusal and workspace persistence | `backend/tests/api/v1/test_email_verification_api.py`, `backend/tests/db/test_email_verification_workspace_schema.py` |
| `test_password_reset_api` / `test_password_change_api` | tests | Non-enumerable reset, token states, generation invalidation and change re-mint | `backend/tests/api/v1/test_password_reset_api.py`, `backend/tests/api/v1/test_password_change_api.py` |
| `test_workspace_selection_api` / `test_platform_account_auth` | tests | Selection credential/exchange and account auth tiers | `backend/tests/api/v1/test_workspace_selection_api.py`, `backend/tests/unit/test_platform_account_auth.py` |
| `platform-email*` / `password-reset*` / `password-change` / `workspace-signin` specs | E2E tests | Operator email settings, registration/verification, reset/change and multi-workspace sign-in (mocked + real backend) | `e2e/tests/` |
| `CheckEmailPage` / `VerifyEmailPage` / `ForgotPasswordPage` / `ResetPasswordPage` / `ChangePasswordPage` / `LoginPage.emailNotVerified` / `SignUpPage.verification-gate` suites | frontend tests | Lifecycle surfaces, honest outcomes and the gate | `frontend/src/__tests__/` |
