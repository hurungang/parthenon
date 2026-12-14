# Spec Change: Workspace Sign-In & Config Clarity

## Affected Spec Areas

- Product: `../../../master/product/features/` — identity/registration, workspace sign-in, workspace settings, system configuration.
- Architecture: `../../../master/architecture/modules/identity.md`, `control-center/architecture.md`, `multi-tenancy.md`.
- Data model: `../../../master/data-model/modules/tenancy/entities.md`, `identity/entities.md`.
- Technology: `../../../master/technology/modules/auth/`, `identity/`, `multi-tenancy/`, `frontend/`.
- QA: `../../../master/qa/test-plans/auth-test-plan.md`, `multi-tenancy-test-plan.md`, `frontend-test-plan.md`.
- UX: `../../../master/ux/prototype/modules/system.html`, `agents.html` (login) — configuration surfaces.

## New Capabilities

- A workspace-address sign-in route `/<workspace>/login` with workspace branding, a remembered-workspace highlight (account-alias style) and an unknown-workspace recovery state; direct platform-user sign-in never requires an address.
- A post-credential workspace chooser for accounts with more than one active membership, backed by a short-lived, single-purpose selection credential and a workspace-selection endpoint.
- Workspace context in the verification email and on the verification landing page, with the sign-in continuation pre-bound to that workspace.
- A shared `?` help popover used across configuration screens, with key status/controls kept inline.

## Modified Capabilities

| Capability | Before | After |
|---|---|---|
| Dashboard token health | MCP sessions were selected without their parent server, so the tenant scope could not constrain them and another workspace's expired session could appear. | Session health is resolved through the tenant-scoped parent server; only the current workspace's sessions appear. |
| Password sign-in | Email + password only; the workspace was inferred from the account's owned (root) membership. | Optional workspace; one membership enters directly, several produce a chooser, none is refused. |
| Verification email | Token-only link with no workspace context. | Link carries the workspace address; the email and landing page name the workspace; continuation pre-binds sign-in. |
| Workspace login URL | `/login` only, optional `?workspace=` hint. | `/<workspace>/login` is the shareable route; `/login?workspace=` remains supported. |
| System Config | Long explanatory paragraphs, alerts and bullets always visible. | Status, selector/toggle and primary action inline; explanation behind a `?` popover; blocking warnings stay inline. |

## Removed Capabilities

- Implicit "always sign into the owned workspace" behaviour for password accounts with multiple memberships.
- Always-visible explanatory prose on the configuration surfaces (relocated into help popovers, not deleted).

## Spec Update Instructions

- Add a "Workspace sign-in" sub-section to the identity/registration feature spec covering the shared link, chooser and verification context.
- Update the multi-tenancy feature spec: password sign-in can target any active membership, not only the owned workspace.
- Update the System Configuration feature spec to state the concise-by-default, `?`-for-detail pattern and that blocking warnings remain inline.
- Add the dashboard token-health isolation guarantee to the workspace isolation/security spec.
- Update the auth test plan with the chooser and selection-credential cases, and the frontend test plan with the `?` popover pattern.
