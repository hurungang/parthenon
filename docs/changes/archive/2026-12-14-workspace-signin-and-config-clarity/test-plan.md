# Test Plan: Workspace Sign-In & Config Clarity

## Test Strategy

Four layers: backend unit/service tests (membership resolution, selection credential), backend API tests (login/select/verification as real ASGI requests with isolated DB), frontend component tests (route/chooser/verification/help popover), and mocked E2E (one workspace sign-in journey, one configuration help journey). Crypto and tenant scoping are never mocked. The real-PostgreSQL suite verifies the migration and the dashboard containment.

## Coverage Areas

| Area | Why critical | Layer |
|---|---|---|
| Dashboard session-health containment | Cross-tenant credential visibility is a security defect | Real-PG + service |
| Membership resolution | Drives every sign-in branch | Unit |
| Selection credential signing/expiry/purpose | Must not become an API token | Unit + API |
| login-password branches | Wrong workspace/assignment breaks every user | API |
| select-workspace exchange | Authorization + tenant status re-check | API |
| Verification workspace persistence | Must survive email, landing, continuation | Service + API |
| Legacy verification links | Already-sent emails must keep working | API |
| `/<workspace>/login` route | Branding, unknown workspace, recovery | Frontend |
| Chooser (single vs multi vs none) | Core UX + no extra step for single users | Frontend + E2E |
| Forgot-workspace path | The reported dead end | Frontend |
| Selection credential rejected by API | Security boundary | API |
| Help popover + concise config | Key controls visible, detail reachable | Frontend |

## Critical Scenarios (WHEN/THEN)

- **WHEN** a workspace with no MCP servers opens the dashboard, **THEN** it shows zero MCP session token-health items even if another workspace has an expired session.
- **WHEN** a returning user opens the plain login, **THEN** their remembered workspace name is highlighted and they can still sign in without it.
- **WHEN** a workspace has one expired session, **THEN** only that workspace sees it.
- **WHEN** a one-membership user signs in with email+password, **THEN** they enter directly and see the workspace name.
- **WHEN** a multi-membership user signs in without a workspace, **THEN** the chooser is shown and choosing a workspace enters it.
- **WHEN** a multi-membership user signs in with an explicit workspace they belong to, **THEN** they enter that workspace directly.
- **WHEN** a user signs in with a workspace they do not belong to, **THEN** the attempt is refused without entering.
- **WHEN** a user has no active workspace, **THEN** they receive the existing no-access outcome.
- **WHEN** a selection credential is expired or used against a protected API, **THEN** it is rejected and the user returns to sign-in.
- **WHEN** registration issues a verification email, **THEN** the link contains the workspace and the message names it.
- **WHEN** the user opens that link, **THEN** the landing page names the workspace and continues to its login.
- **WHEN** a pre-change token-only link is used, **THEN** confirmation still succeeds and the workspace is derived from the account.
- **WHEN** a user opens `/<workspace>/login`, **THEN** the workspace name is prominent (alias style).
- **WHEN** the workspace address is unknown or suspended, **THEN** a recovery state offers sign-in elsewhere.
- **WHEN** a user forgot the workspace, **THEN** they can sign in without it and reach the chooser.
- **WHEN** a configuration screen opens, **THEN** status/selector/action are visible, blocking warnings stay inline, and `?` opens the explanation.

## Edge Cases & Risks

- Tenancy disabled: no chooser, root-only behaviour preserved.
- Workspace removed/suspended between credential check and selection.
- Duplicate/ambiguous case-insensitive workspace slugs (normalise as existing discovery does).
- Selection credential replay after membership removal.
- Verification request with a workspace the user no longer belongs to at confirmation time.
- Email already sent without a workspace (legacy) and resent with one.
- Copy link on a non-default port / base URL (use the configured frontend base).
- Help popover keyboard/focus behaviour and long content overflow.
- Concurrent logins in two workspaces in the same browser (last selection wins; no crossed tokens).

## Pre-Test Checklist

- Migration applied: `alembic current` shows the new revision; `email_verification_requests.tenant_id` exists and is nullable.
- Test database has at least two active tenants and a user with memberships in both.
- Frontend test-mode build includes the new route (history fallback serves `/<slug>/login`).
- Selection TTL is short enough to test expiry without sleeping the suite (inject/override the clock).

## Acceptance Criteria Checklist

- [ ] Dashboard session health is tenant-contained
- [ ] `/<workspace>/login` branded route with recovery state
- [ ] Verification link/message/landing carry the workspace
- [ ] Single membership enters directly
- [ ] Multiple memberships choose
- [ ] Forgot-workspace path works
- [ ] Selection credential is short-lived/single-purpose and rejected by APIs
- [ ] Configuration screens concise, help reachable, warnings inline
- [ ] Backend and frontend tests pass

## Test File References

| Concern | Test file |
|---|---|
| Session-health containment | `backend/tests/security/test_token_health_tenant_scope.py` |
| Membership resolution / selection credential | `backend/tests/unit/test_platform_account_auth.py` (extend) |
| Login/select API | `backend/tests/test_tenant_registration.py` (extend), new `backend/tests/api/v1/test_workspace_selection_api.py` |
| Verification workspace | `backend/tests/test_tenant_registration.py`, `backend/tests/unit/test_email_verification_service.py` (new/extend) |
| Migration | `backend/tests/db/test_email_verification_workspace_schema.py` (new) |
| Login route/chooser/verification | `frontend/src/__tests__/LoginPage.workspace.test.tsx` (new), `VerifyEmailPage` test (extend) |
| Help popover | `frontend/src/__tests__/HelpPopover.test.tsx` (new) |
| Config pages | `frontend/src/__tests__/SystemConfigPage.*.test.tsx`, `IdentityProvidersConfigPage.test.tsx`, `SystemOneProviderConfigPage.test.tsx`, `PlatformSettingsPage.test.tsx`, `TenantWorkspacePages.test.tsx` |
| E2E | `e2e/tests/workspace-signin.spec.ts` (new), `e2e/tests/system-config-help.spec.ts` (new) |
