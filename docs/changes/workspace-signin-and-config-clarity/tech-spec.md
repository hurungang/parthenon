# Technical Specification: Workspace Sign-In & Config Clarity

## Technical Overview

The flow is split so nothing trusts the browser with authority. Control Center verifies the password, resolves the account's active memberships, and either issues the normal tenant-bound session (one membership, or an explicit workspace that matches) or a short-lived **selection credential** naming only the subject and the allowed workspace ids. The browser shows the chooser, then exchanges the selection credential plus a chosen workspace for a tenant-bound session; Control Center re-checks the membership and tenant status at that point. Verification requests carry a nullable workspace reference so the email, the landing page and the follow-on login can name and target the workspace, while already-issued token-only links keep working by deriving the workspace from the account. On the UI, a single shared help popover carries the explanation that is currently inline, and the dashboard session-health queries join the tenant-scoped parent server so workspace isolation holds.

## Component Breakdown

| Component | Responsibility | Boundary |
|---|---|---|
| **Platform account auth service** | Verify credentials; list active memberships; issue either a tenant-bound session or a selection credential; issue the session after workspace selection. | Control Center only. |
| **Selection credential** | Signed, short-lived, single-purpose token carrying subject + allowed workspace ids; explicitly not an API bearer token. | Control Center issues/verifies; the API auth path rejects it. |
| **Auth API** | `login-password` (optional workspace), `select-workspace` (new), membership listing (existing). | Public auth surface, tenant-resolution bypassed. |
| **Verification service** | Persist the optional workspace on the request; build the link and message with the workspace; return the workspace on confirmation. | Control Center. |
| **Dashboard token health** | Session health resolved through the tenant-scoped parent server. | Control Center. |
| **Workspace login route** | `/<workspace>/login`; resolve workspace branding through the public lookup; recovery state. | Web UI. |
| **Workspace chooser** | Post-credential picker; exchanges the selection credential; remembers the last workspace. | Web UI. |
| **Help popover** | One shared `?` control (icon button + popover/dialog) for section explanations. | Web UI, configuration surfaces. |

## API Changes

| Method | Route | Before | After |
|---|---|---|---|
| POST | `/api/v1/auth/login-password` | Body `{email, password}`; always a tenant-bound session for the owned workspace. | Body adds optional `workspace`. One membership (or matching workspace) returns the existing session; multiple return `requires_workspace_selection`, a `selection_token` and the workspace list; none returns the existing no-access refusal. |
| POST | `/api/v1/auth/select-workspace` | — | New. Body `{selection_token, workspace}`; re-checks membership and active tenant; returns the tenant-bound session + tenant info. Expired/invalid credential → 401 with a re-sign-in next step. |
| POST | `/api/v1/auth/verification/confirm` | Returns status only. | Adds `workspace_slug` / `workspace_name` when known. |
| POST | `/api/v1/auth/verification/resend` | Body `{email}`. | Accepts optional `workspace` so the resent link targets it. |
| GET | `/api/v1/dashboard/token-health` | Could include other workspaces' MCP sessions. | Only the current workspace's sessions (response shape unchanged). |
| GET | `/<workspace>/login` (web) | — | New public route; workspace branding + copy link + recovery state. `/login` and `/login?workspace=` remain. |

**Unchanged:** tenant discovery, invitation acceptance, OIDC callback, and every authenticated API route.

## Data Access Patterns

- **Membership resolution** — reads `TenantUserMembership` + `Tenant` where status is active and tenant status is active; ordered by `is_default DESC, name ASC`.
- **Selection exchange** — validates the signed credential, then re-reads the membership and tenant in the same request; a membership removed between the two steps is refused.
- **Verification workspace** — the request row stores the workspace id; confirmation reads it in the same transaction as consumption. Missing workspace falls back to the account's active membership.
- **Token health** — `McpSession` queries join `McpServer`, which is the tenant-scoped parent the scope choke point can constrain.
- All access is Control Center only; no new cross-service call.

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `FRONTEND_BASE_URL` | Base for the verification link (existing). | existing default |
| — | Selection-credential TTL is a code constant (single-purpose, minutes-scale). | No new env var |

## Error Handling & Failure Semantics

- Wrong password / unknown account → existing generic 401.
- Email not verified → existing `email_not_verified` with verify next step.
- Multiple memberships → selection required (not an error).
- Expired/invalid selection credential → 401 with a re-sign-in next step; the UI returns to login.
- Workspace removed/ suspended between steps → refused; the chooser refreshes or returns to login.
- Unknown workspace on the login route → recovery state; no existence leak beyond public discovery.
- Protection or session failures keep their existing typed error paths.

## Rollout Strategy

1. Additive migration (nullable workspace on the verification request).
2. Deploy the backend (selection endpoint + verification context + token-health scoping). Existing clients are unaffected: `login-password` without a workspace behaves as before for one-membership users.
3. Deploy the web UI (route, chooser, verification display, help popovers).
4. No data backfill; older verification emails still confirm.

## Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `authenticate_platform_account` | function | Verify credentials; now returns account + all active memberships (or a workspace-filtered membership). | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_platform_account_token` | function | Issue the tenant-bound platform JWT. | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `create_workspace_selection_token` | function (new) | Issue the short-lived single-purpose selection credential. | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `validate_workspace_selection_token` | function (new) | Verify the selection credential and its allowed workspace ids. | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `list_active_memberships` | function (new) | Active workspace memberships for an account (active membership + active tenant, ordered `is_default DESC, name ASC`). | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `WorkspaceMembership` | dataclass (new) | One enterable workspace membership (tenant id/slug/name, role, default/root/system flags). | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `select_workspace_membership` | function (new) | Match a normalized workspace address against the active memberships. | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `normalize_workspace` | function (new) | Trim/lowercase a workspace address; empty → `None`. | `backend/app/services/tenancy/platform_account_auth_service.py` |
| `resolve_workspace_tenant` | function (new) | Stored workspace when known, else the account's default-first active workspace (never fails issuance/confirmation). | `backend/app/services/tenancy/email_verification_service.py` |
| `WorkspaceChoice` | schema (new) | Chooser entry: tenant id/slug/name, your_role, is_default. | `backend/app/api/v1/auth_tenant.py` |
| `workspace_sign_in` | audit event type (new) | Value-free login/selection event on the existing `TenantAuditEvent` table. | `backend/app/db/models/tenant_audit_event.py` |
| `login_password` | endpoint | Password sign-in with optional workspace; session or selection result. | `backend/app/api/v1/auth_tenant.py` |
| `select_workspace` | endpoint (new) | Exchange the selection credential for a workspace session. | `backend/app/api/v1/auth_tenant.py` |
| `list_my_tenant_memberships` | endpoint | Existing membership listing (used by the chooser fallback). | `backend/app/api/v1/auth_tenant.py` |
| `build_verification_link` | function | Build `/verify-email?token=…&workspace=…`. | `backend/app/services/tenancy/email_verification_service.py` |
| `compose_verification_message` | function | Include the workspace name in the message. | `backend/app/services/tenancy/email_verification_service.py` |
| `issue_verification` | function | Persist the optional workspace on the request. | `backend/app/services/tenancy/email_verification_service.py` |
| `consume_verification` | function | Return the workspace with the confirmation result. | `backend/app/services/tenancy/email_verification_service.py` |
| `confirm_verification` | endpoint | Confirm and return workspace context. | `backend/app/api/v1/auth_verification.py` |
| `EmailVerificationRequest` | model | Add nullable `tenant_id`. | `backend/app/db/models/email_verification_request.py` |
| `_summarize_sessions` | function | Join the tenant-scoped parent server. | `backend/app/api/v1/dashboard.py` |
| `TokenHealthService.list_session_states` | method | Join the parent server for tenant containment. | `backend/app/services/token_health.py` |
| `TokenHealthService._add_role_sessions` | method | Join the parent server (defense in depth). | `backend/app/services/token_health.py` |
| `LoginPage` | component | Workspace route, remembered-workspace alias highlight, direct platform-user sign-in, chooser, forgot-workspace. | `frontend/src/pages/auth/LoginPage.tsx` |
| `VerifyEmailPage` | component | Show workspace, continue to its login. | `frontend/src/pages/auth/VerifyEmailPage.tsx` |
| `AppRouter` | component | Add `/:slug/login`; keep `/login`. | `frontend/src/app/AppRouter.tsx` |
| `loginPassword` / `selectWorkspace` | API client | Add optional workspace and the selection call. | `frontend/src/api/tenantAuthApi.ts` |
| `HelpPopover` | component (new) | Shared `?` help control. | `frontend/src/components/common/HelpPopover.tsx` |
| `SystemConfigPage` | page | Concise sections + help popovers. | `frontend/src/pages/system/SystemConfigPage.tsx` |
| `IdentityProvidersConfigPage` | page | Concise setup guidance behind `?`. | `frontend/src/pages/system/IdentityProvidersConfigPage.tsx` |
| `IdentityProviderConfigForm` | component | Field help behind `?`. | `frontend/src/components/system/IdentityProviderConfigForm.tsx` |
| `SuperAdminConfigSection` | component | Status inline; explanation behind `?`. | `frontend/src/components/system/SuperAdminConfigSection.tsx` |
| `SystemOneProviderConfigPage` | page | Table/actions inline; hints behind `?`. | `frontend/src/pages/system/SystemOneProviderConfigPage.tsx` |
| `PlatformSettingsPage` | page | Tenancy/email key info + help. | `frontend/src/pages/platform/PlatformSettingsPage.tsx` |
| `EmailIntegrationCard` | component | Status/actions inline; detail behind `?`. | `frontend/src/components/platform/EmailIntegrationCard.tsx` |
| `TenantSettingsPage` | page | Key fields; long hints behind `?`. | `frontend/src/pages/tenant/TenantSettingsPage.tsx` |
