# Implementation Plan: workspace-signin-and-config-clarity

## Overview

Make the workspace explicit across sign-in: a shareable `/<workspace>/login` route, a post-credential chooser for multi-workspace accounts backed by a short-lived single-purpose selection credential, and workspace context carried through the verification email and landing page. In the same change, reduce every configuration surface to key information plus a shared `?` help popover. The dashboard MCP token-health tenant leak found during triage is already fixed and covered.

## Task Checklist

### Phase 0 — Triage fix & safety net

- [x] 0.1 — Fix dashboard MCP session token-health tenant containment
- [x] 0.2 — Add regression tests for session-health tenant containment

### Phase 1 — Verification workspace persistence

- [x] 1.1 — Add nullable workspace reference to the email verification request
- [x] 1.2 — Generate and review the additive Alembic migration

### Phase 2 — Verification context end to end

- [x] 2.1 — Thread the workspace into verification issuance from registration and resend
- [x] 2.2 — Include the workspace in the verification link and message
- [x] 2.3 — Return the workspace from confirmation
- [x] 2.4 — Keep older token-only links working by deriving the workspace
- [x] 2.5 — Test verification workspace context and backward compatibility

### Phase 3 — Multi-workspace password sign-in

- [x] 3.1 — Resolve all active memberships for an account
- [x] 3.2 — Issue and validate a short-lived single-purpose selection credential
- [x] 3.3 — Extend login-password with optional workspace and the selection response
- [x] 3.4 — Add the select-workspace endpoint with a membership re-check
- [x] 3.5 — Reject the selection credential on the product API auth path
- [x] 3.6 — Audit the selection and remember the last workspace (audit event shipped; the browser prefill lands with the Phase 4 web UI)
- [x] 3.7 — Test selection, expiry, non-membership and tenancy-off behaviour

### Phase 4 — Workspace sign-in UI

- [x] 4.1 — Add the `/<workspace>/login` route with branding and a recovery state
- [x] 4.2 — Add the post-credential workspace chooser and credential exchange
- [x] 4.3 — Add the "forgot workspace" path for users who cannot name it
- [x] 4.4 — Show the workspace on the verification landing and continue to its login
- [x] 4.5 — Highlight the remembered workspace (account-alias style) and keep direct sign-in
- [x] 4.6 — Test the route, chooser, verification and copy-link flows

### Phase 5 — Concise configuration

- [x] 5.1 — Add the shared help popover component
- [x] 5.2 — Make System Config concise with help popovers
- [x] 5.3 — Make Identity Providers concise with help popovers
- [x] 5.4 — Make Decision Model Providers concise with help popovers
- [x] 5.5 — Make Platform Settings and email integration concise
- [x] 5.6 — Make Workspace Settings and Super Admin concise
- [x] 5.7 — Update the affected component tests

### Phase 6 — Verification and documentation

- [x] 6.1 — Run backend regression for auth, verification, dashboard and tenant scoping
- [x] 6.2 — Run frontend Vitest for the affected pages
- [x] 6.3 — Add mocked E2E coverage for workspace sign-in and the help popover
- [x] 6.4 — Reflect the shipped behaviour in the change tech spec

## Phase 0 — Triage fix & safety net

### 0.1 — Fix dashboard MCP session token-health tenant containment
Join the tenant-scoped parent `McpServer` in the dashboard session summary, the token-health session listing and the role-session lookup, so the scope choke point constrains them.
**Done when:** a workspace-scoped session cannot see another workspace's MCP session health.

### 0.2 — Add regression tests for session-health tenant containment
Seed two tenants with expired OAuth sessions and assert each scoped session sees only its own, for both the service listing and the dashboard summary.
**Done when:** the regression tests pass and would fail with the un-joined query.

## Phase 1 — Verification workspace persistence

### 1.1 — Add nullable workspace reference to the email verification request
Add `tenant_id` (nullable, FK `tenants` `ON DELETE SET NULL`, indexed) to `EmailVerificationRequest`.
**Done when:** the model imports cleanly and the column is additive for existing rows.

### 1.2 — Generate and review the additive Alembic migration
Autogenerate, review for unrelated drift, keep only the new column/index, and provide a downgrade.
**Done when:** upgrade → downgrade → upgrade succeeds against the test database.

## Phase 2 — Verification context end to end

### 2.1 — Thread the workspace into verification issuance
Pass the registered workspace through `register_account`; allow resend to target an optional workspace, falling back to the account's active membership.
**Done when:** new verification requests store the workspace when known.

### 2.2 — Include the workspace in the verification link and message
Append the workspace address to the verification URL and name the workspace in the email body.
**Done when:** the link contains the workspace and the message names it.

### 2.3 — Return the workspace from confirmation
Return workspace slug and name with the confirmation result so the landing page can continue into it.
**Done when:** a workspace-bound confirmation returns the workspace.

### 2.4 — Keep older token-only links working
When the request has no workspace, derive it from the account's active membership at confirmation; never fail confirmation because of a missing workspace.
**Done when:** a pre-change request still confirms and returns a best-effort workspace.

### 2.5 — Test verification workspace context
Cover registration-bound link, resend-bound link, legacy token-only confirmation, and the response fields.
**Done when:** the verification suites pass.

## Phase 3 — Multi-workspace password sign-in

### 3.1 — Resolve all active memberships
Add a helper returning active memberships (tenant + role, ordered by default then name) and reuse it in authentication.
**Done when:** the helper is used by login and returns deterministic ordering.

### 3.2 — Issue and validate a short-lived single-purpose selection credential
Sign a token carrying subject, purpose marker and allowed workspace ids; validate signature, purpose, expiry and allowed set.
**Done when:** a valid credential resolves allowed workspaces and an expired/wrong-purpose one is rejected.

### 3.3 — Extend login-password with optional workspace
Accept an optional workspace; one membership or a matching workspace returns the existing session; several return selection required plus the credential and list; none returns the existing refusal. Keep the email-verification gate first.
**Done when:** all four outcomes are returned as specified without leaking membership data on failed credentials.

### 3.4 — Add the select-workspace endpoint
Exchange the selection credential plus workspace for a tenant-bound session, re-checking membership and tenant status.
**Done when:** a valid exchange returns a session; a stale/foreign workspace is refused and returns to sign-in.

### 3.5 — Reject the selection credential on the API auth path
Ensure the normal bearer validation refuses a selection-purpose token.
**Done when:** a selection credential gets 401 on a protected endpoint.

### 3.6 — Audit the selection and remember the last workspace
Record a login/selection audit event and remember the last workspace in browser storage for prefilling.
**Done when:** the event is recorded and the UI can prefill.

### 3.7 — Test selection behaviour
Cover single membership, multi membership, explicit workspace, non-membership, expired credential, tenancy off.
**Done when:** the auth suites pass.

## Phase 4 — Workspace sign-in UI

### 4.1 — Add the `/<workspace>/login` route
Public route resolving workspace branding through public discovery; unknown/suspended workspace shows a recovery state; keep `/login` and `?workspace=`.
**Done when:** the route renders the workspace name and handles an unknown address.

### 4.2 — Add the post-credential workspace chooser
On selection-required, show the accessible workspace list, exchange the credential, store the session and enter. Single membership bypasses it.
**Done when:** a multi-workspace user lands in the chosen workspace.

### 4.3 — Add the "forgot workspace" path
Offer sign-in without a workspace; land on the chooser after credentials; keep the workspace name visible throughout.
**Done when:** a user who does not know the address can still reach a workspace.

### 4.4 — Show the workspace on verification
Read the workspace from the link, display its name, and continue to its login; tolerate a missing workspace.
**Done when:** the landing page names the workspace and links correctly.

### 4.5 — Highlight the remembered workspace and keep direct sign-in
Show the remembered workspace name prominently (alias style) with a way to sign in without it; the `/<workspace>/login` route remains directly shareable by URL.
**Done when:** a returning user sees their workspace highlighted and can still sign in without naming one.

### 4.6 — Test the workspace sign-in UI
Component tests for the route, chooser, forgot-workspace, verification display and copy link.
**Done when:** the frontend tests pass.

## Phase 5 — Concise configuration

### 5.1 — Add the shared help popover component
A `?` icon button with a popover/dialog (title + content), accessible label, keyboard dismiss.
**Done when:** the component is reusable and tested.

### 5.2 — Make System Config concise
Keep scope/status, selector, save and blocking warnings inline; move hints, use lists and recommendation text behind `?`.
**Done when:** the page shows the key controls and the full text is reachable via `?`.

### 5.3 — Make Identity Providers concise
Move the setup checklist and field hints behind `?`; keep status, fields, Test and Save inline.
**Done when:** the setup is scannable and the help is available.

### 5.4 — Make Decision Model Providers concise
Keep table/actions inline; move field and guardrail hints behind `?`.
**Done when:** the list and actions dominate.

### 5.5 — Make Platform Settings and email integration concise
Keep availability/status and actions inline; move long explanations behind `?`; keep the tenancy confirmation warning inline.
**Done when:** both cards are scannable.

### 5.6 — Make Workspace Settings and Super Admin concise
Move long hints behind `?`; keep status, fields and save inline.
**Done when:** both surfaces are scannable.

### 5.7 — Update the affected component tests
Update tests that assert inline explanation text to assert the popover content instead.
**Done when:** the affected frontend suites pass.

## Phase 6 — Verification and documentation

### 6.1 — Run backend regression
Auth, verification, dashboard, tenant isolation and selection suites.
**Done when:** all pass.

### 6.2 — Run frontend Vitest
Affected pages and the shared help component.
**Done when:** all pass.

### 6.3 — Add mocked E2E coverage
Workspace login/chooser and a configuration help popover.
**Done when:** the new specs pass.

### 6.4 — Reflect the shipped behaviour
Update the change tech spec's code map if implementation differs.
**Done when:** the map matches the code.

## Completion Checklist

- [x] Dashboard shows only the current workspace's MCP session health
- [x] `/<workspace>/login` is shareable, branded and handles unknown workspaces
- [x] Verification email and landing page carry and show the workspace
- [x] Single-membership users enter directly; multi-membership users choose
- [x] A user who forgot the workspace can still sign in and choose
- [x] Selection credential is short-lived, single-purpose and rejected by APIs
- [x] No password is retained client-side for selection
- [x] Configuration surfaces are concise with `?` help; blocking warnings stay inline
- [x] Backend and frontend tests pass
- [x] No new cross-service boundary or key exposure
