# Identity & Auth Test Plan

## What to Test
- OIDC login (Keycloak, Azure EntraID)
- JWT validation and expiry
- Role assignment and permission enforcement
- User permission system: tag management, policy authoring, resource type manifest
- Permission Engine policy evaluation with wildcard resource matching
- User group management and IdP claim-based auto-assignment
- Access request submission, approval, and rejection workflows
- Structured permission error messages with required_permission details
- Bootstrap service system admin role initialization

## Critical Scenarios

### OIDC Authentication & User Caching
- OIDC authentication grants role-appropriate access
- New user login creates PlatformUser record with correct profile data
- Returning user login updates last_seen_at timestamp
- JWT group claims trigger automatic group assignment via Group Claim Mapper

### Permission Engine & Policy Evaluation
- Permission Engine grants access when matching allow policy exists
- Permission Engine denies access by default when no policy matches
- Wildcard resource ID patterns (e.g., "support_*") match correctly
- Tag conditions are correctly enforced in policy evaluation
- Resource type manifest validates resource types and actions
- Invalid resource type or action combinations are rejected

### Tag System
- Tag definitions created with add-button value entry
- Tag values stored individually and available in policy condition dropdowns
- Duplicate tag values prevented

### Role Management & Policy Editing
- Single-dialog policy management displays all role policies in one view
- Policy creation uses resource type and action dropdowns from `GET /api/v1/policy/resource-types` manifest
- Resource type dropdown contains all eight platform types: `user`, `role`, `group`, `tag`, `agent`, `mcp_server`, `skill`, `sop`
- Actions multi-select is scoped to the selected resource type; clears automatically when resource type changes
- Tag key dropdown populated from tag definitions; tag value dropdown auto-populates with allowed values when a key is selected
- Tag value dropdown clears and repopulates when the tag key changes; does not retain stale values from the previous key
- All policy statements for a role are rendered in the PolicyEditor with effect, actions, resource IDs, and tag conditions visible
- Remove statement triggers immediate list refresh without page reload
- Adding a statement via the Add Statement dialog causes the statement list to refresh automatically without page reload
- View JSON button opens the JSONViewModal showing all policy statements as formatted, read-only JSON
- Copy button in JSONViewModal copies full JSON string to clipboard and shows a confirmation indicator
- Clone Role dialog pre-fills source role name and description; name field is editable before submission
- Cloning a role deep-copies all policy statements; cloned role appears in the roles list automatically without page reload
- Duplicate clone name returns 409; error is displayed inside the Clone Role dialog; dialog stays open for correction
- 403 response on add-statement or clone shows `PermissionDeniedAlert` inside the dialog (not a silent failure or page-level error)
- Removing the last statement from a role shows an empty state in PolicyEditor; the role itself remains in the roles list
- System roles cannot be edited or deleted

### User Group Management
- Groups created with owner, roles, and IdP claim value
- Users automatically assigned to groups based on JWT claims at login
- Group owner can manage their own group membership
- Admin can manage all group memberships

### Access Request Flow
- Multi-group batch submission creates one AccessRequestBatch and one AccessRequest per group
- Justification required for submission
- Group owner sees requester justification when reviewing
- Approval with optional note creates UserGroup membership
- Rejection requires reason (422 validation error if missing)
- Each AccessRequest independently reviewed and approved/rejected

### Group-Optional Access Request Flow
- User with no group visibility sees informational alert instead of group selector in the request dialog
- Request submitted with empty group_ids creates one AccessRequest row with group_id = NULL
- Second group-less request while one is pending returns 409 Conflict; duplicate is not created
- Admin pending table displays "Unassigned" chip in the Group column for group-less requests
- Admin approve dialog for a group-less request shows a mandatory group-selection dropdown
- Frontend inline validation blocks approval without a group selection; API is not called
- Approving a group-less request with a selected group_id creates UserGroup membership and updates status to Approved
- Approving a request that already has a stored group_id ignores any group_id in the approval body
- Pending requests table refreshes automatically (no page reload) after admin approve or reject actions

### Structured Permission Error Messages
- 403 responses include required_permission field (resource_type, action, resource_id)
- Frontend displays clear permission error messages
- Users can see exactly which permission they need

### Group-Role Management (ManageGroupRolesDialog)
- Admin opens Manage Roles dialog for a group; currently assigned roles are listed
- Admin assigns a role to a group; confirmation shown; role appears in dialog list
- Admin removes a role from a group; confirmation shown; role absent from dialog list
- After assign or remove, parent groups table reflects updated role data automatically — no page reload required
- Re-opening Manage Roles after removal confirms role is truly gone (proves true removal, not hiding)
- Re-assigning the same role after removal succeeds
- Non-admin attempting to open Manage Roles receives permission error with actual error context (not generic fallback)
- Any API error from assign/remove shows the actual backend `detail` field — not a generic string

### Error Message Detail
- When a 403 response includes resource type, action, and ID, the UI renders all three fields in the snackbar — not just "Access Denied"
- When the backend returns `{"detail": "..."}` on any error, the UI renders that exact message — not a generic fallback
- 422 validation errors propagate field-level messages to the relevant form inputs
- 500 server errors show the most specific available message rather than only a generic fallback
- No existing error path regresses to showing a generic string when it previously showed contextual detail

## Critical Scenarios (WHEN/THEN)

Compact pass/fail statements for the inventory above.

| WHEN | THEN |
|---|---|
| A user signs in through the configured provider with valid credentials | They are admitted with the permissions of their roles and their last-seen time is updated |
| A returning user's group claim changes | Their group membership follows the claim on the next sign-in, with no manual step |
| A user requests a resource their policies do not allow | The action is refused with a structured error naming the missing resource type, action and resource |
| A policy grants a wildcard resource pattern | Only resource identifiers matching that pattern are allowed; unrelated resources stay denied |
| An admin adds a policy statement to a role | The statement list and the parent role view update without a page reload |
| An admin clones a role | The clone carries a deep copy of all statements and appears in the list immediately |
| An admin assigns and then removes a role on a group | The group's role list reflects both changes immediately, and reopening the dialog proves the removal is real |
| A user with no visible groups submits an access request | One group-less request is recorded; a second pending group-less request is refused as a duplicate |
| An admin approves a group-less request | A group must be chosen before approval, and the user gains that group's membership |
| An identity provider is unavailable during login | The login surfaces an actionable error instead of granting access or hanging |

## Edge Cases
- Token expiry mid-session
- Clock skew between client and provider
- Identity provider downtime
- Non-trailing wildcards in resource ID patterns
- Multi-group batch with mixed approval/rejection outcomes
- Rejection reason length validation
- Tag value deduplication
- Stale group claim assignments when idp_claim_value changes
- Race conditions in access request approval/rejection
- Auth middleware failures (User Cache or Group Claim Mapper)
- Unauthorized self-assignment attempts
- Null propagation through _enrich_request when group_id is None (must not throw)
- approveGroupId state not reset between consecutive approve dialogs (wrong group assigned)
- Mixed pending list rendering: table contains both group-assigned and group-less requests
- Alembic migration for nullable group_id applied on database with existing non-null rows
- User granted group visibility after submitting a group-less request; pending request remains group-less, admin still assigns group on approval
- ManageGroupRolesDialog opened for different groups in sequence; role list correctly refreshes for each group
- Parent groups table role count chip stale after assign/remove (must update without page reload)
- Adding a policy statement with a duplicate resource type + action combination → validation error shown; duplicate not saved
- Removing the last policy statement from a role → empty state displayed in PolicyEditor; role still visible in roles list
- Cloning a role with the same name as the source (easy to trigger accidentally) → 409 surfaced inside dialog; dialog remains open
- Cloning a role whose source was deleted between list load and submit → 404 surfaced inside dialog
- Tag value dropdown when no tag definitions exist in the system → empty state or graceful fallback; no crash
- `useResourceTypes` fetch failure (API unreachable during Add Statement) → error state shown inside dialog; form submission blocked
- JSON view with a statement that has no actions (corrupted data) → rendered without crash; empty actions array shown
- Rapid double-click on "Add Statement" → only one dialog instance opens; no duplicate API submissions

## Test File References

### Backend Unit Tests
- `backend/tests/unit/test_oidc_client.py`
- `backend/tests/unit/test_health.py`
- `backend/tests/unit/test_resource_type_manifest.py`
- `backend/tests/unit/test_permission_engine.py`
- `backend/tests/unit/test_group_claim_mapper.py`
- `backend/tests/unit/test_user_cache_service.py`

### Backend API Tests
- `backend/tests/api/v1/test_tags_api.py`
- `backend/tests/api/v1/test_roles_api.py`
- `backend/tests/api/v1/test_access_requests_api.py`
- `backend/tests/api/v1/test_permissions_api.py`
- `backend/tests/api/v1/test_policy_endpoints.py`

### Backend Service Tests
- `backend/tests/services/permissions/test_access_request_service.py`
- `backend/tests/services/identity/test_bootstrap_service.py`

### Backend Integration Tests
- `backend/tests/api/v1/test_setup_identity.py`

### Frontend Component Tests
- `frontend/src/__tests__/RolesPage.test.tsx`
- `frontend/src/__tests__/GroupsPage.test.tsx`
- `frontend/src/__tests__/UsersPage.test.tsx`
- `frontend/src/__tests__/TagsPage.test.tsx`
- `frontend/src/__tests__/AccessRequestsPage.test.tsx`
- `frontend/src/__tests__/ManageGroupRolesModal.test.tsx`
- `frontend/src/__tests__/PolicyEditor.test.tsx`
- `frontend/src/__tests__/AddStatementDialog.test.tsx`
- `frontend/src/__tests__/CloneRoleDialog.test.tsx`
- `frontend/src/__tests__/JSONViewModal.test.tsx`
- `frontend/src/__tests__/permissionsApi.test.ts`
- `frontend/src/__tests__/AppShell.test.tsx`

### E2E Tests
- `e2e/tests/auth-required/auth.spec.ts`
- `e2e/tests/permissions.spec.ts`
- `e2e/tests/tag-management.spec.ts`
- `e2e/tests/role-policy-management.spec.ts`
- `e2e/tests/auth-required/access-control.spec.ts` — permission-denied scenarios, group-role assignment (assign/remove/permission-error), error message detail
- `e2e/tests/permission-errors.spec.ts` — structured 403 rendering across all pages and dialog contexts

---

## strict-tenant-isolation Update (2026-10)

Strict identity plane: every tenant uses ONLY its own identity provider — no shared (NULL-tenant) provider config and no candidate/fallback chain. Migration `c9d0e1f2a3b4` adds unique `(tenant_id, provider_scope)` on `identity_provider_configs`; with multi-tenancy disabled only the root tenant's providers are used.

Test files added (verified present):

- `backend/tests/integration/test_multitenant_auth_chain.py` — per-tenant OIDC provider isolation (token validates against own tenant's provider only, rejected in another tenant's context), `provider_scope` uniqueness enforced at DB level, NULL-tenant rows inert, tenancy-off resolves the root slot only, tenant discovery serves sign-in-ready providers with own user provider only

E2E: N/A — backend-only change.

---

## control-center-chatbot Update (2026-11)

Permission-model delta relevant to identity/auth: one new resource type and its enforcement path.

**Behaviour deltas:**
- `integration::control_center` (actions: read, manage) is registered in both the backend
  `ResourceTypeManifest` and the frontend `RESOURCE_TYPE_MANIFEST`, and added to the integration
  module group (so `integration::*` covers it). Manifest-count and group-membership fixtures were
  refreshed in both layers.
- The new type gates the Control Center MCP entity's visibility and mutations (see
  `mcp-hub-test-plan.md`); unknown-type authorization still fails closed.
- Management MCP tools reuse the existing `agent::*` / `integration::mcp_hub` resource types —
  no new agent-scoped types were introduced, and the tool→`(resource_type, action)` map must
  equal the REST `require_permission` pairs exactly.
- Every management/MCP action is attributed to the OAuth-authenticated user (never a service or
  agent-realm identity), which is the attribution guarantee the identity layer must preserve.

**Test files added/updated (verified present):**
- `backend/tests/unit/test_cc_integration_permission.py` — manifest registration, module-group
  membership, and enforcement parity for the new type.
- `backend/tests/unit/test_resource_type_manifest.py` — totals and integration-group membership.
- `backend/tests/integration/test_namespace_permission_evaluation.py` — refreshed manifest fixtures.
- `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` — mirror parity for the mirrored set and 3 integration submodules.
- `backend/tests/unit/test_management_tool_permission_parity.py` — parity map equals the REST pairs.

See `control-center-assistant-test-plan.md` for the assistant-wide coverage map.

---

## workspace-signin-and-config-clarity Update (2026-12)

Sign-in became workspace-aware and the configuration screens became scannable. Coverage spans
membership resolution, the short-lived selection credential, the branded `/<workspace>/login`
route, the chooser, verification carrying its workspace, dashboard session-health containment,
and the configuration help affordance.

**Behaviour deltas**

- **Workspace resolution at sign-in**: a one-membership account with email+password enters directly
  and sees the workspace name; a multi-membership account without an explicit workspace gets the
  chooser and entering a workspace completes the exchange. Signing in with a workspace the user does
  not belong to is refused without entering; no active workspace yields the existing no-access
  outcome. Workspace slug matching stays case-insensitive and normalised like discovery.
- **Selection credential**: the intermediate credential is short-lived, single-purpose and
  **rejected by every protected API** — it must never become an API token. Expired/replayed selection
  credentials return the user to sign-in.
- **Branded route**: `/<workspace>/login` shows the workspace name prominently in alias style; an
  unknown or suspended workspace renders a recovery state that offers sign-in elsewhere, and the
  forgot-workspace path still lets the user sign in without it.
- **Verification carries the workspace**: the registration verification message and landing page
  name the workspace and continue to its login; a pre-change token-only link still confirms, with the
  workspace derived from the account.
- **Dashboard session-health containment**: a workspace with no MCP servers shows zero token-health
  items even when another workspace has an expired session; one expired session is visible only to
  its own workspace.
- **Configuration clarity**: status, selector and primary action are visible on each configuration
  screen, blocking warnings stay inline, and the `?` help popover explains the controls (keyboard
  reachable, long content scrolls, never hidden behind a modal trap).

**Critical scenarios**

- **WHEN** a one-membership user signs in with email+password **THEN** they enter directly and the workspace name is visible.
- **WHEN** a multi-membership user signs in without a workspace **THEN** the chooser is shown and choosing a workspace enters it.
- **WHEN** a multi-membership user names a workspace they belong to **THEN** they enter it directly; naming one they do not belong to **THEN** the attempt is refused without entering.
- **WHEN** a selection credential is expired or replayed against a protected API **THEN** it is rejected and the user returns to sign-in.
- **WHEN** a workspace's dashboard is opened **THEN** only that workspace's token-health items are counted.
- **WHEN** a verification link is opened **THEN** the landing page names the workspace and continues to its login; a legacy token-only link still succeeds.
- **WHEN** any configuration screen opens **THEN** status/selector/action are visible, blocking warnings are inline, and `?` opens the explanation.
- **WHEN** tenancy is disabled **THEN** no chooser appears and root-only behaviour is preserved.

**Edge cases**

- Workspace removed/suspended between credential check and selection; duplicate/ambiguous
  case-insensitive slugs; selection-credential replay after membership removal; verification request
  for a workspace the user no longer belongs to at confirmation time; legacy message without a
  workspace resent with one; copy-link on a non-default port; help-popover focus and overflow;
  concurrent logins in two workspaces in one browser (last selection wins, no crossed tokens).

**Test files (verified present)**

- `backend/tests/security/test_token_health_tenant_scope.py` — dashboard session-health tenant containment
- `backend/tests/unit/test_platform_account_auth.py` — membership resolution and selection-credential signing/expiry/purpose
- `backend/tests/api/v1/test_workspace_selection_api.py` — login-password branches, select-workspace exchange (authorization + tenant-status re-check), selection credential rejected by protected APIs
- `backend/tests/test_tenant_registration.py` — login/select and verification-workspace persistence
- `backend/tests/services/test_email_verification_service.py` — verification request carrying the workspace, legacy link derivation
- `backend/tests/db/test_email_verification_workspace_schema.py` — nullable `email_verification_requests.tenant_id` on the real chain
- `frontend/src/__tests__/LoginPage.workspace.test.tsx` — branded route, unknown-workspace recovery, chooser (single/multi/none), forgot-workspace path
- `frontend/src/__tests__/VerifyEmailPage.workspace.test.tsx` — workspace naming on the landing page and legacy link
- `frontend/src/__tests__/HelpPopover.test.tsx` — `?` popover content, keyboard/focus, overflow
- `frontend/src/__tests__/SystemConfigPage.assistant-model.test.tsx`, `SystemConfigPage.authoring-model.test.tsx`, `SystemConfigPage.optimizer-model.test.tsx`, `frontend/src/__tests__/IdentityProvidersConfigPage.test.tsx`, `frontend/src/__tests__/SystemOneProviderConfigPage.test.tsx`, `frontend/src/__tests__/PlatformSettingsPage.test.tsx`, `frontend/src/__tests__/TenantWorkspacePages.test.tsx` — concise status/selector/action layout and inline warnings
- `e2e/tests/workspace-signin.spec.ts` — branded login, plain-login direct entry + workspace finder, multi-workspace chooser, unknown-workspace recovery

**Gap:** the change test plan listed `e2e/tests/system-config-help.spec.ts` as new, but no such spec
exists in `e2e/tests/`; the help popover is covered by the Vitest suite only.
