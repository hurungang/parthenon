# Identity — RBAC & Role Assignments

[← Identity tech spec hub](tech-spec.md) · [Permissions & resource types](permissions.md) · [Identity providers & OIDC](identity-provider-oidc.md)

Roles, role assignments, identity records, user groups, platform users, and
access requests. The authorization machinery these records feed — policy
statements, the Permission Engine, and the namespaced resource-type manifest —
is documented in [permissions.md](permissions.md); identity-provider bootstrap
and OIDC live in [identity providers & OIDC](identity-provider-oidc.md).

## Components

### Backend — RBAC layer

> Identity-provider bootstrap components (`SetupRouter`, `IdentityBootstrapService`, `KeycloakAdminClient`, the provider config models and setup schemas) are documented in [identity providers & OIDC](identity-provider-oidc.md).

| Component | Description |
|-----------|-------------|
| `RoleRouter` | FastAPI router exposing full CRUD operations for Role records; supports assigning and revoking Permission associations on a role |
| `PermissionRouter` | FastAPI router for creating and listing Permission records; permissions represent individual grantable actions across the platform |
| `IdentityRouter` | FastAPI router for registering new identities (users or agents) and listing all registered identities |
| `Identity` | SQLAlchemy declarative model representing a platform identity; records the OIDC subject identifier (`idp_subject`), role type (`user`, `agent`, or `both`) |
| `Role` | SQLAlchemy declarative model for a named permission set with role type classification; extended with `is_system` boolean flag (immutable system roles) and a relationship to `PolicyStatement` records |
| `Permission` | SQLAlchemy declarative model for a grantable platform action |
| `RolePermission` | SQLAlchemy join model linking roles to permissions (many-to-many) |

### Backend — users, groups & access requests

| Component | Description |
|-----------|-------------|
| `UserCacheService` | Upserts a `PlatformUser` record on every successful JWT validation; creates on first encounter, updates `last_seen_at` on subsequent calls |
| `GroupClaimMapper` | Processes JWT group claims after User Cache write; creates missing `UserGroup` membership records for groups whose `idp_claim_value` appears in JWT claims; idempotent |
| `AccessRequestService` | Manages the full lifecycle of group join requests; handles `submit_batch_request`, approval (creates `UserGroup` record), and rejection; enforces one-pending-per-user/group constraint; delegates notification triggers to `NotificationHook` |
| `NotificationHook` | Sends permission-domain alerts via the existing notification service: owner notification on new join request, requester notification on approve/reject |
| Auth middleware | Extended to call `UserCacheService.upsert_user()` and `GroupClaimMapper.map_claims()` after every successful JWT validation; failures are logged without failing the request |

### Frontend — roles, users, groups & access requests

| Component | Description |
|-----------|-------------|
| `PermissionsPage` | Layout container with tab navigation for the five permission sub-pages; admin-gated via router guard |
| `RolesPage` | Roles table with "Manage Policies" icon button per row that opens `RolePolicyDialog`; adds "View JSON" (`JSONViewModal`) and "Clone" (`CloneRoleDialog`) icon buttons per row; system roles have all controls disabled |
| `JSONViewModal` | Read-only dialog rendering a role's effective policy as canonical JSON in a dark monospace block with clipboard copy action; data derived from `useRole()` |
| `CloneRoleDialog` | Dialog for cloning a role; pre-populates name and description from the source; owns `useCloneRole()` mutation and inline error display |
| `GroupsPage` | Groups table with member/role management, IdP claim binding, and "Manage Roles" action that opens `ManageGroupRolesModal` |
| `UsersPage` | Paginated platform users table with role/group assignment |
| `AccessRequestsPage` | Pending requests view for owners/admins; own-requests view for users |
| `ManageAccessModal` | Tabbed modal for assigning/removing roles and groups for a given user |
| `ManageGroupRolesModal` | Modal for viewing, adding, and removing role assignments on an existing group; opened via a "Manage Roles" icon button in the groups table; displays current roles as removable chips with a dropdown to add any unassigned platform role |
| `permissionsApi` | Typed async functions for all permission management endpoints |
| `useCloneRole` | React Query `useMutation` hook; posts to `POST /api/v1/user-roles/{id}/clone`; invalidates `permissionKeys.roles` on success |

---

## API Endpoints

### RBAC (`/api/v1/roles`, `/api/v1/permissions`, `/api/v1/identities`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/roles` | JWT | List all roles |
| `POST` | `/api/v1/roles` | JWT | Create a role |
| `GET` | `/api/v1/roles/{role_id}` | JWT | Get a role by ID |
| `PUT` | `/api/v1/roles/{role_id}` | JWT | Update a role |
| `DELETE` | `/api/v1/roles/{role_id}` | JWT | Delete a role |
| `POST` | `/api/v1/roles/{role_id}/permissions` | JWT | Assign a permission to a role |
| `DELETE` | `/api/v1/roles/{role_id}/permissions/{permission_id}` | JWT | Remove a permission from a role |
| `GET` | `/api/v1/permissions` | JWT | List all permissions |
| `POST` | `/api/v1/permissions` | JWT | Create a permission |
| `GET` | `/api/v1/identities` | JWT | List all registered identities |
| `POST` | `/api/v1/identities` | JWT | Register an identity |

> Identity-provider setup endpoints (`/api/v1/setup/*`) are listed in [identity providers & OIDC](identity-provider-oidc.md).

### User Roles (`/api/v1/user-roles`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/user-roles` | JWT (admin) | List roles with policy count and assignment counts |
| `POST` | `/api/v1/user-roles` | JWT (admin) | Create a role |
| `GET` | `/api/v1/user-roles/{id}` | JWT (admin) | Get role with full `PolicyStatement` list |
| `PATCH` | `/api/v1/user-roles/{id}` | JWT (admin) | Update name/description |
| `DELETE` | `/api/v1/user-roles/{id}` | JWT (admin) | Delete role; 409 if active assignments (override with `force=true`) |
| `POST` | `/api/v1/user-roles/{id}/clone` | JWT (admin) | Deep-copy role and all nested policy statements under a new name; 409 on duplicate name, 404 if source not found |

> Policy-statement endpoints for a role (`/policies`, `/policies/batch`) are listed in [permissions.md](permissions.md).

### User Groups (`/api/v1/user-groups`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/user-groups` | JWT | List groups (used by self-service join flow) |
| `POST` | `/api/v1/user-groups` | JWT (admin) | Create group with name, owner, optional idp_claim_value, and initial role IDs |
| `GET` | `/api/v1/user-groups/{id}` | JWT | Get group detail |
| `PATCH` | `/api/v1/user-groups/{id}` | JWT (admin or owner) | Update name, description, idp_claim_value |
| `DELETE` | `/api/v1/user-groups/{id}` | JWT (admin) | Delete group |
| `GET` | `/api/v1/user-groups/{id}/members` | JWT (admin or owner) | List members with joined_at |
| `POST` | `/api/v1/user-groups/{id}/members` | JWT (admin) | Direct member add (bypasses request workflow) |
| `DELETE` | `/api/v1/user-groups/{id}/members/{user_id}` | JWT (admin) | Remove member |
| `GET` | `/api/v1/user-groups/{id}/roles` | JWT (admin or owner) | List assigned roles |
| `POST` | `/api/v1/user-groups/{id}/roles` | JWT (admin) | Assign role; 409 if already assigned |
| `DELETE` | `/api/v1/user-groups/{id}/roles/{role_id}` | JWT (admin) | Remove role from group |

### Platform Users (`/api/v1/platform-users`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/platform-users` | JWT (admin) | Paginated user list with direct role count, group count, first/last seen |
| `GET` | `/api/v1/platform-users/{id}` | JWT (admin) | Full user detail with direct roles and group memberships |
| `POST` | `/api/v1/platform-users/{id}/roles` | JWT (admin) | Assign role; 409 if already assigned |
| `DELETE` | `/api/v1/platform-users/{id}/roles/{role_id}` | JWT (admin) | Remove direct role |
| `POST` | `/api/v1/platform-users/{id}/groups` | JWT (admin) | Add user to group |
| `DELETE` | `/api/v1/platform-users/{id}/groups/{group_id}` | JWT (admin) | Remove user from group |

### User Access Requests (`/api/v1/user-access-requests`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `POST` | `/api/v1/user-access-requests` | JWT | Submit batch join request; 409 if pending request already exists for any group |
| `GET` | `/api/v1/user-access-requests/my` | JWT | List caller's own request batches with per-group statuses |
| `GET` | `/api/v1/user-access-requests/pending` | JWT (admin or owner) | List pending requests for owned groups |
| `PATCH` | `/api/v1/user-access-requests/{id}/approve` | JWT (admin or owner) | Approve request; creates `UserGroup` record; triggers notification |
| `PATCH` | `/api/v1/user-access-requests/{id}/reject` | JWT (admin or owner) | Reject request; requires non-empty `rejection_reason`; triggers notification |

---

## Code Reference Map

### RBAC — API & models

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RoleRouter` | router | CRUD endpoints for Role management including permission assignment/revocation | `backend/app/api/v1/identity.py` |
| `PermissionRouter` | router | CRUD endpoints for Permission management | `backend/app/api/v1/identity.py` |
| `IdentityRouter` | router | Registration and listing endpoints for platform Identities | `backend/app/api/v1/identity.py` |
| `Identity` | model | SQLAlchemy model for a platform identity with `idp_subject` (nullable, indexed), role type | `backend/app/db/models/identity.py` |
| `Role` | model | SQLAlchemy model for a named permission set; extended with `is_system` boolean flag (immutable system roles) and `policy_statements` relationship | `backend/app/db/models/identity.py` |
| `Permission` | model | SQLAlchemy model for a grantable platform action | `backend/app/db/models/identity.py` |
| `RolePermission` | model | SQLAlchemy join model linking roles to permissions (many-to-many) | `backend/app/db/models/identity.py` |
| `is_system` | column | Boolean column on `Role` (default `False`); `True` marks immutable system roles | `backend/app/db/models/identity.py` |
| `PermRoleRead` | schema | Response schema for a role; includes `role_type` computed field | `backend/app/schemas/perm_roles.py` |
| `PermRoleRead.role_type` | computed field | Returns `'system'` when `is_system=True`, `'user_defined'` otherwise | `backend/app/schemas/perm_roles.py` |
| `Role.role_type` | TS field | `'system' \| 'user_defined'` — drives badge display and button disabling in RolesPage | `frontend/src/types/permissions.ts` |

### Roles, identities, groups & access requests — services

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `UserCacheService` | class | Upserts `PlatformUser` records from OIDC token claims | `backend/app/services/permissions/user_cache_service.py` |
| `GroupClaimMapper` | class | Maps JWT group claims to `UserGroup` memberships idempotently | `backend/app/services/permissions/group_claim_mapper.py` |
| `AccessRequestService` | class | Handles submit, approve, and reject of group join requests | `backend/app/services/permissions/access_request_service.py` |
| `submit_batch_request` | method | Creates an `AccessRequestBatch` + one `AccessRequest` per group (or one group-less request when `group_ids` is empty) | `backend/app/services/permissions/access_request_service.py` |
| `approve_request` | method | Approves a request, optionally assigning a group at approval time, then creates the `UserGroup` membership record | `backend/app/services/permissions/access_request_service.py` |
| `NotificationHook` | class | Sends permission-domain notifications via existing notification service | `backend/app/services/permissions/notification_hook.py` |
| Auth middleware | middleware | Extended to call `UserCacheService` and `GroupClaimMapper` on every validated request | `backend/app/middleware/auth.py` |

### Roles, identities, groups & access requests — database models

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `PlatformUser` | model | SQLAlchemy model for a cached OIDC-authenticated user record | `backend/app/db/models/platform_user.py` |
| `UserRole` | model | SQLAlchemy junction model for direct role assignment to a platform user | `backend/app/db/models/user_role.py` |
| `Group` | model | SQLAlchemy model for a named group with owner, roles, and optional IdP claim binding | `backend/app/db/models/group.py` |
| `GroupRole` | model | SQLAlchemy junction model for a role assigned to a group | `backend/app/db/models/group_role.py` |
| `UserGroup` | model | SQLAlchemy junction model for user membership in a group | `backend/app/db/models/user_group.py` |
| `AccessRequest` | model | SQLAlchemy model for a group join request with lifecycle status | `backend/app/db/models/access_request.py` |
| `AccessRequestBatch` | model | SQLAlchemy model grouping multiple group join requests under a single justification | `backend/app/db/models/access_request_batch.py` |

### Roles, identities, groups & access requests — schemas

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RoleCreate` | Pydantic model | Request schema for creating a role | `backend/app/schemas/roles.py` |
| `RoleRead` | Pydantic model | Response schema for a role with policy statement list | `backend/app/schemas/roles.py` |
| `GroupCreate` | Pydantic model | Request schema for creating a group | `backend/app/schemas/groups.py` |
| `GroupRead` | Pydantic model | Response schema for a group with member and role counts | `backend/app/schemas/groups.py` |
| `PlatformUserRead` | Pydantic model | Response schema for a platform user with role and group lists | `backend/app/schemas/platform_users.py` |
| `AccessRequestStatus` | Python Enum | `pending` / `approved` / `rejected` | `backend/app/schemas/access_requests.py` |
| `AccessRequestBatchCreate` | Pydantic model | Request schema for submitting a request batch; `group_ids` defaults to `[]` (empty list creates a group-less request) | `backend/app/schemas/access_requests.py` |
| `AccessRequestRead` | Pydantic model | Response schema for a single access request; `group_id` is nullable — consumers must handle `null` | `backend/app/schemas/access_requests.py` |
| `AccessRequestBatchRead` | Pydantic model | Response schema for a batch with its enriched request list | `backend/app/schemas/access_requests.py` |
| `ApproveRequestBody` | Pydantic model | Request schema for the approve PATCH payload; optional `group_id` — required by the service when the stored request has no assigned group | `backend/app/schemas/access_requests.py` |

### Roles, identities, groups & access requests — API routes

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `clone_role` | endpoint | `POST /api/v1/user-roles/{role_id}/clone` — deep-copies a role and all nested `PolicyStatement` / `PolicyAction` / `PolicyResource` / `PolicyTagCondition` rows in a single async transaction; validates name uniqueness (409) and source existence (404); requires `role:manage` | `backend/app/api/v1/user_roles.py` |
| User Groups API router | FastAPI router | CRUD and membership endpoints for user groups under `/api/v1/user-groups` | `backend/app/api/v1/user_groups.py` |
| Platform Users API router | FastAPI router | User list and assignment endpoints under `/api/v1/platform-users` | `backend/app/api/v1/platform_users.py` |
| `AccessRequestsRouter` | FastAPI router | Submit, list, approve, and reject endpoints under `/api/v1/user-access-requests`; admin endpoints (`pending`, `approve`, `reject`) guarded by `require_permission(RT_ACCESS_REQUEST, action)` | `backend/app/api/v1/user_access_requests.py` |
| `_enrich_request` | helper | Populates `group_name` and `requester_display_name` on `AccessRequestRead`; guards against `group_id` being `None` | `backend/app/api/v1/user_access_requests.py` |
| `submit_access_request` | endpoint | `POST /user-access-requests` — creates a request batch; accepts empty `group_ids` for a group-less request | `backend/app/api/v1/user_access_requests.py` |
| `approve_request` | endpoint | `PATCH /user-access-requests/{id}/approve` — approves a request; accepts optional `group_id` in body, required when the stored request has no group | `backend/app/api/v1/user_access_requests.py` |
| `RolesRouter` | router | `APIRouter` hosting `POST/GET/PATCH/DELETE` for user roles and their nested policies at `/api/v1/user-roles` | `backend/app/api/v1/user_roles.py` |

### Roles, users, groups & access requests — frontend

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `permissionsApi` | TypeScript module | Typed async functions for all permission management endpoints | `frontend/src/api/permissionsApi.ts` |
| `submitAccessRequest` | function | API call — `POST /user-access-requests`; accepts optional `groupIds` (empty array allowed) | `frontend/src/api/permissionsApi.ts` |
| `listGroupRoles` | function | API call — `GET /user-groups/{id}/roles`; returns roles currently assigned to the group | `frontend/src/api/permissionsApi.ts` |
| `assignGroupRole` | function | API call — `POST /user-groups/{id}/roles`; assigns a role to a group; 409 if already assigned | `frontend/src/api/permissionsApi.ts` |
| `removeGroupRole` | function | API call — `DELETE /user-groups/{id}/roles/{role_id}`; removes a role assignment from a group | `frontend/src/api/permissionsApi.ts` |
| `useGroupRoles` | hook | React Query `useQuery` hook; fetches roles assigned to a group; enabled only when `groupId` is non-null | `frontend/src/hooks/usePermissions.ts` |
| `useAssignGroupRole` | hook | React Query `useMutation` hook; calls `assignGroupRole`; invalidates the group roles query on success | `frontend/src/hooks/usePermissions.ts` |
| `useRemoveGroupRole` | hook | React Query `useMutation` hook; calls `removeGroupRole`; invalidates the group roles query on success | `frontend/src/hooks/usePermissions.ts` |
| `ManageGroupRolesModal` | component | Modal rendered within `GroupsPage`; displays current role assignments as removable chips; dropdown to add any unassigned platform role; all strings via `t()` | `frontend/src/components/permissions/ManageGroupRolesModal.tsx` |
| `GroupsPage` | component | Groups management page — group table with member/role management, IdP claim binding, and "Manage Roles" icon button that opens `ManageGroupRolesModal` | `frontend/src/pages/permissions/GroupsPage.tsx` |
| `approveAccessRequest` | function | API call — `PATCH /user-access-requests/{id}/approve`; includes optional `group_id` in body | `frontend/src/api/permissionsApi.ts` |
| `Role` (TS) | TypeScript interface | Client-side type for a role with policy statements | `frontend/src/types/permissions.ts` |
| `Group` (TS) | TypeScript interface | Client-side type for a group | `frontend/src/types/permissions.ts` |
| `PlatformUser` (TS) | TypeScript interface | Client-side type for a platform user | `frontend/src/types/permissions.ts` |
| `AccessRequest` (TS) | TypeScript interface | Client-side type for a join request; `group_id` is optional | `frontend/src/types/permissions.ts` |
| `AccessRequestBatch` (TS) | TypeScript interface | Client-side type for a batch grouping multiple join requests | `frontend/src/types/permissions.ts` |
| `AccessRequestStatus` (TS) | TypeScript enum | `pending` / `approved` / `rejected` | `frontend/src/types/permissions.ts` |
| `RoleCloneCreate` | TypeScript interface | Request body for cloning a role: `{ name: string; description?: string }` | `frontend/src/types/permissions.ts` |
| `cloneRole` | function | API call — `POST /api/v1/user-roles/{id}/clone`; posts `RoleCloneCreate`; returns cloned `Role` | `frontend/src/api/permissionsApi.ts` |
| `useCloneRole` | hook | React Query `useMutation` hook; calls `cloneRole()`; invalidates `permissionKeys.roles` on success | `frontend/src/hooks/usePermissions.ts` |
| `PermissionsPage` | React component | Layout with tab navigation for the five permission sub-pages; admin-gated | `frontend/src/pages/permissions/PermissionsPage.tsx` |
| `RolesPage` | React component | Roles table with "Manage Policies" icon button per row that opens `RolePolicyDialog`; adds View JSON and Clone icon buttons per row | `frontend/src/pages/permissions/RolesPage.tsx` |
| `JSONViewModal` | React component | Read-only dialog rendering a role's effective policy as canonical JSON in a dark monospace block with clipboard copy action; derives data from `useRole(roleId)` | `frontend/src/components/permissions/JSONViewModal.tsx` |
| `CloneRoleDialog` | React component | Dialog for cloning a role; pre-populates name/description from source; owns `useCloneRole()` mutation and inline error display via `PermissionDeniedAlert` | `frontend/src/components/permissions/CloneRoleDialog.tsx` |
| `UsersPage` | React component | Paginated platform users table with role/group assignment | `frontend/src/pages/permissions/UsersPage.tsx` |
| `AccessRequestsPage` | React component | Top-level page containing the user and admin access request tabs | `frontend/src/pages/permissions/AccessRequestsPage.tsx` |
| `MyRequestsTab` | React component | User-facing request form (adaptive: hides group selection when user sees no groups) and request history list | `frontend/src/pages/permissions/AccessRequestsPage.tsx` |
| `PendingRequestsTab` | React component | Admin review table with approve/reject dialogs; renders "Unassigned" for group-less requests and provides a mandatory group-selection dropdown on approval | `frontend/src/pages/permissions/AccessRequestsPage.tsx` |
| `ManageAccessModal` | React component | Tabbed modal for assigning/removing roles and groups for a given user | `frontend/src/components/permissions/ManageAccessModal.tsx` |
| `en.json` (permissions.accessRequests) | i18n | Default locale file; contains translation keys under `permissions.accessRequests` for group-optional access request UI strings | `frontend/src/i18n/locales/en.json` |
| `useSubmitAccessRequest` | React hook | React Query mutation for submitting an access request; `groupIds` parameter is optional | `frontend/src/hooks/usePermissions.ts` |
| `useApproveAccessRequest` | React hook | React Query mutation for approving an access request; threads optional `groupId` to `approveAccessRequest` | `frontend/src/hooks/usePermissions.ts` |
