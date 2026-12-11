# Identity — Permissions & Resource Types

[← Identity tech spec hub](tech-spec.md) · [RBAC & role assignments](rbac.md) · [Identity providers & OIDC](identity-provider-oidc.md)

Policy statements, tag conditions, the Permission Engine and its authorization
boundary, and the namespaced `module::submodule` resource-type manifest that
every guarded route is validated against.

Principals, roles and role assignments are documented in
[RBAC & role assignments](rbac.md); this page starts from an already-resolved
role and covers what that role is allowed to do.

## Authorization boundary

- **Deny by default.** An `allow` policy statement must match the resource type, action, resource id and tag conditions; no match means denial. Only `allow` statements are consulted — a `deny` statement never grants and does not veto a matching allow.
- **Manifest first.** `PermissionEngine.authorize()` rejects an unknown resource type against `ResourceTypeManifest` before loading any policy, so an unregistered resource type fails for every principal, wildcard holders (`*::*`) included. Actions are matched during policy lookup instead, which is why an action wildcard can grant any action in an allowed module. The frontend mirror must stay in step or the type is unreachable from the UI.
- **Wildcards are manifest-aware.** `*::*`, `module::*` and free-form prefixes such as `agent::mana*` are matched against the manifest, never against arbitrary strings.
- **Tenant containment.** Every grant, wildcards included, applies only inside the session's resolved tenant; nothing widens across tenants.
- **Structured denial.** A denial returns 403 with `PermissionDeniedDetail` — `detail` plus the `required_permission` (resource type, action, resource id) — which is the contract the frontend surfaces through `PermissionDeniedAlert` and `PermissionErrorSnackbar`.

---

## Components

### Backend — permission engine, policy & tags

| Component | Description |
|-----------|-------------|
| `PolicyRouter` | FastAPI router at `/api/v1/policy`; exposes `GET /resource-types` returning the full `ResourceTypeManifest` as a list of `{ resource_type, actions }` objects; no database access — manifest is a static in-memory dict; requires `system::permissions:read` permission |
| `BootstrapService` | Seeds a root-scoped `system_admin` role with a full-access policy on first startup; idempotent; runs as a FastAPI startup event handler |
| `PermissionEngine` | Evaluates authorization requests against the user's effective policy set; deny-by-default; supports wildcard resource ID patterns; returns `AuthorizationResult` with decision and audit reason; emits one structured audit log record and sets `permission.*` OTEL span attributes per call |
| `TagRegistry` | Manages `TagDefinition` and `TagValue` records; enforces key uniqueness per scope; validates proposed tag key/value pairs against allowed values list |

### Frontend — policy editing & resource-type selection

| Component | Description |
|-----------|-------------|
| `TagsPage` | Tag definitions table with add/edit/delete |
| `RolePolicyDialog` | Dialog wrapper for role policy editing; displays all policies for a role in a single view; toggle between Form view (FreeSolo autocomplete selectors) and JSON Source Code view (Monaco-style editor with syntax highlighting); bidirectional sync between views; batch save on submit; unsaved changes guard on Cancel/Escape/backdrop; dialog error surface using `PermissionDeniedAlert` |
| `PolicyEditor` | Policy statement card component rendered inside `RolePolicyDialog`; displays module chip, action chips, resource definitions, and tag conditions per policy; supports remove and edit actions |
| `AddStatementDialog` | Self-contained dialog with structured form for creating a policy statement; uses FreeSolo autocomplete for resource type and action selection; owns `useCreatePolicyStatement` mutation |
| `FreeSoloResourceTypeSelect` | MUI `Autocomplete` with `freeSolo` mode for resource type selection; dropdown lists all manifest entries grouped by module; accepts free-text wildcard input (`agent::*`, `agent::mana*`, `*::*`, `*`) |
| `FreeSoloActionSelect` | MUI `Autocomplete` with `freeSolo` mode for action selection; dropdown lists 10 standard actions; accepts `*` wildcard and custom action strings |
| `PermissionDeniedAlert` | Alert component displaying structured 403 error with resource type, action, and reason; used as the primary error surface in dialogs with API calls |
| `PermissionErrorSnackbar` | Global snackbar component for 403 permission denied events; interpolates `resource_type` via i18n |
| `useUnsavedChangesDialog` | Composable hook for tracking dirty state; shows confirmation dialog on Cancel/Escape/backdrop dismiss |
| `useTagValueOptions` | React hook returning the allowed-values array for a given tag key from the tag definition store |
| `useResourceTypes` | React Query `useQuery` hook; fetches resource types from `GET /api/v1/policy/resource-types`; cached indefinitely (static data) |

#### Frontend manifest mirror

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RESOURCE_TYPE_MANIFEST` | TypeScript const | Frontend mirror of backend `ResourceTypeManifest`; grouped dropdown source for `AddStatementDialog` and `RolePolicyDialog`. Must list the same types and actions as the backend — including `integration::control_center` — or every user sees 403 on those types | `frontend/src/constants/resourceTypes.ts` |
| `MODULE_GROUPS` (TS) | TypeScript const | Module-to-submodule grouping for dropdown rendering (`agent`, `integration`, `system`, `platform`, `tenant`); `integration::control_center` sits in the `integrations` submodule list | `frontend/src/constants/resourceTypes.ts` |
| `ResourceTypeManifestMirror.test.ts` | test | Pins backend/frontend manifest + module-group parity | `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` |

#### Frontend manifest helpers

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `getActionsForResourceType` | function | Returns allowed actions for a namespaced resource type from the manifest | `frontend/src/constants/resourceTypes.ts` |
| `getModuleForResourceType` | function | Extracts module prefix from a namespaced identifier (e.g. `agent::management` → `agent`) | `frontend/src/constants/resourceTypes.ts` |
| `useBatchSaveRolePolicies` | hook | React Query `useMutation` hook; calls `PUT /user-roles/{id}/policies/batch`; invalidates role and roles queries on success | `frontend/src/hooks/usePermissions.ts` |
| `BatchPolicySaveRequest` (TS) | TypeScript interface | Request body type for batch save: `{ policies: PolicyStatementCreate[] }` | `frontend/src/types/permissions.ts` |

---

## API Endpoints

### User Tags (`/api/v1/user-tags`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/user-tags/definitions` | JWT | List all tag definitions; supports `scope` and `resource_type` filters |
| `POST` | `/api/v1/user-tags/definitions` | JWT (admin) | Create a tag definition; 409 on duplicate key+scope |
| `PATCH` | `/api/v1/user-tags/definitions/{id}` | JWT (admin) | Update description and allowed values (key and scope are immutable) |
| `DELETE` | `/api/v1/user-tags/definitions/{id}` | JWT (admin) | Delete tag definition; 409 if referenced by active `PolicyTagCondition` |

### Policy statements on a role (`/api/v1/user-roles/{id}/policies`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/user-roles/{id}/policies` | JWT (admin) | List policy statements for role |
| `POST` | `/api/v1/user-roles/{id}/policies` | JWT (admin) | Create policy statement (effect, module, actions, resource scopes, tag conditions); `module` accepts namespaced identifiers (`agent::management`) validated against `ResourceTypeManifest` |
| `PATCH` | `/api/v1/user-roles/{id}/policies/{policy_id}` | JWT (admin) | Update an existing policy statement |
| `DELETE` | `/api/v1/user-roles/{id}/policies/{policy_id}` | JWT (admin) | Delete policy statement |
| `PUT` | `/api/v1/user-roles/{id}/policies/batch` | JWT (admin, `system::permissions:manage`) | Replace all policy statements for a role atomically in a single transaction; accepts `{ policies: PolicyStatementCreate[] }`; validates each module against `ResourceTypeManifest` (wildcards accepted); empty array clears all policies; idempotent |

> Role CRUD, cloning and assignment endpoints are listed in [rbac.md](rbac.md).

### Policy (`/api/v1/policy`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| `GET` | `/api/v1/policy/resource-types` | JWT (`system::permissions:read`) | Returns all namespaced resource types with `module_group` metadata and their allowed actions from `ResourceTypeManifest`; response is an array of `{ resource_type, actions, module_group }` objects; no database access |

---

## Namespaced Resource Types

The resource-type system uses `module::submodule` identifiers (e.g.
`agent::roles`, `integration::mcp_hub`, `system::permissions`). Wildcards are
manifest-aware (`agent::*`, `*::*`) and every grant stays inside the session's
tenant. The authoritative registry lives in
`backend/app/core/resource_types.py` with a mirrored frontend manifest.

Registering a new resource type is always a two-sided change — backend manifest
plus `MODULE_GROUPS`, and the frontend `RESOURCE_TYPE_MANIFEST` plus its module
group list. A one-sided registration yields 403 for every user, because the
manifest check runs before wildcard evaluation.

---

## Code Reference Map

### Permission engine & bootstrap

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `BootstrapService` | class | Seeds system admin role on first startup; idempotent; runs as FastAPI startup event | `backend/app/services/permissions/bootstrap_service.py` |
| `BootstrapService._ensure_system_admin_role` | method | The bootstrap `system_admin` role is created ROOT-scoped (pre-Phase-11 NULL rows re-homed by migration `b8e4f2a6c9d1`) — no global tenant-less roles on fresh deployments | `backend/app/services/permissions/bootstrap_service.py` |
| `BootstrapService.initialize` | method | Ensures `system_admin` role + full-access policy + assigns initial admin by `BOOTSTRAP_ADMIN_EMAIL` env var | `backend/app/services/permissions/bootstrap_service.py` |
| `PermissionEngine` | class | Evaluates user permission policies; deny-by-default; returns allow/deny with audit reason; emits structured audit log and OTEL span attributes per call | `backend/app/services/permissions/permission_engine.py` |
| `PermissionEngine.authorize` | method | Evaluates allow/deny for user + module + action + resource_id; validates against `ResourceTypeManifest`; loads effective role IDs (direct `UserRole` + group-inherited `GroupRole`); emits one structured log record and sets `permission.*` OTEL span attributes per call; returns `AuthorizationResult` | `backend/app/services/permissions/permission_engine.py` |
| `AuthorizationResult` | dataclass | Return type of `PermissionEngine.authorize()` — decision + reason | `backend/app/services/permissions/permission_engine.py` |
| `_match_resource_id` | private method | Evaluates wildcard patterns against resource IDs in `PermissionEngine` | `backend/app/services/permissions/permission_engine.py` |
| `get_permission_engine` | function | FastAPI dependency that provides a `PermissionEngine` instance | `backend/app/services/permissions/permission_engine.py` |
| `TagRegistry` | class | Manages tag definitions and validates tag key/value assignments | `backend/app/services/permissions/tag_registry.py` |
| `require_admin` | function | Legacy JWT-claim-based admin check; kept for non-permission-managed endpoints | `backend/app/api/deps.py` |

### Policy & tag database models

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `TagDefinition` | model | SQLAlchemy model for a tag key with scope and allowed values | `backend/app/db/models/tag_definition.py` |
| `TagValue` | model | SQLAlchemy model for an allowed value entry for a `TagDefinition` | `backend/app/db/models/tag_value.py` |
| `PolicyStatement` | model | SQLAlchemy model for a permission statement scoped to module, actions, resources, and tag conditions | `backend/app/db/models/policy_statement.py` |
| `PolicyAction` | model | SQLAlchemy model for an action string within a `PolicyStatement` | `backend/app/db/models/policy_action.py` |
| `PolicyResource` | model | SQLAlchemy model for a resource scope entry within a `PolicyStatement` | `backend/app/db/models/policy_resource.py` |
| `PolicyTagCondition` | model | SQLAlchemy model for a tag key/value condition on a `PolicyStatement` | `backend/app/db/models/policy_tag_condition.py` |

### Policy & tag schemas

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `TagScope` | Python Enum | `global` / `resource_type` — scope of a tag definition | `backend/app/schemas/tags.py` |
| `TagDefinitionCreate` | Pydantic model | Request schema for creating a tag definition | `backend/app/schemas/tags.py` |
| `TagDefinitionRead` | Pydantic model | Response schema for a tag definition | `backend/app/schemas/tags.py` |
| `PolicyEffect` | Python Enum | `allow` / `deny` — effect of a policy statement | `backend/app/schemas/roles.py` |
| `PolicyStatementCreate` | Pydantic model | Request schema for creating a policy statement | `backend/app/schemas/roles.py` |
| `PolicyStatementRead` | Pydantic model | Response schema for a policy statement with actions/resources/conditions | `backend/app/schemas/roles.py` |
| `PermissionDeniedDetail` | Pydantic model | 403 response body schema; contains `detail` string and nested `required_permission` object | `backend/app/schemas/errors.py` |
| `RequiredPermission` | Pydantic model | Nested model within `PermissionDeniedDetail`; contains `resource_type`, `action`, and `resource_id` fields | `backend/app/schemas/errors.py` |

### Policy API routes

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| User Tags API router | FastAPI router | CRUD endpoints for user tag definitions under `/api/v1/user-tags` | `backend/app/api/v1/user_tags.py` |
| `PolicyRouter` | FastAPI router | Read-only policy endpoint at `/api/v1/policy`; exposes `list_resource_types` returning the static `ResourceTypeManifest` as `ResourceTypeRead` list with `module_group` fields; requires `system::permissions:read` | `backend/app/api/v1/policy.py` |
| `list_resource_types` | endpoint | `GET /api/v1/policy/resource-types` — returns all resource types and their allowed actions from the in-memory `ResourceTypeManifest`; no database query | `backend/app/api/v1/policy.py` |

### Namespaced resource types — backend constants & manifest

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RT_AGENT_MANAGEMENT` | constant | Namespaced resource type `"agent::management"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_ROLES` | constant | Namespaced resource type `"agent::roles"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_IDENTITIES` | constant | Namespaced resource type `"agent::identities"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_RUNTIME_CONTROL` | constant | Namespaced resource type `"agent::runtime_control"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_SKILLS` | constant | Namespaced resource type `"agent::skills"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_SOPS` | constant | Namespaced resource type `"agent::sops"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_MODEL_CONFIGS` | constant | Namespaced resource type `"agent::model_configs"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_SCHEDULES` | constant | Namespaced resource type `"agent::schedules"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_TRAILS` | constant | Namespaced resource type `"agent::trails"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_HUMAN_INTERVENTION` | constant | Namespaced resource type `"agent::human_intervention"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_DATA_TYPES` | constant | Namespaced resource type `"agent::data_types"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_OUTPUTS` | constant | Namespaced resource type `"agent::outputs"` | `backend/app/core/resource_types.py` |
| `RT_INTEGRATION_MCP_HUB` | constant | Namespaced resource type `"integration::mcp_hub"` | `backend/app/core/resource_types.py` |
| `RT_INTEGRATION_NOTIFICATIONS` | constant | Namespaced resource type `"integration::notifications"` | `backend/app/core/resource_types.py` |
| `RT_AGENT_CLIENTS` | constant | Namespaced resource type `"agent::clients"` (`read` / `manage`) — gates the agent-client REST surface and the assistant's client family; dual-registered in the frontend mirror and the `agent` submodule list | `backend/app/core/resource_types.py`, `frontend/src/constants/resourceTypes.ts` |
| `RT_TENANT_IDENTITY_PROVIDERS` | constant | Namespaced resource type `"tenant::identity_providers"` (`read` / `manage`) — gates authenticated tenant IdP read/write routes (including the two OIDC probe initiators); the public login-page provider list stays method-bypassed; dual-registered in the frontend mirror and the `tenant` submodule list | `backend/app/core/resource_types.py`, `frontend/src/constants/resourceTypes.ts` |
| `RT_INTEGRATION_CONTROL_CENTER` | constant | Namespaced resource type `"integration::control_center"` — entity-view permission for the platform-provisioned per-tenant Control Center MCP entity (`cc`). Actions: `read` (see the entity and its tools) and `manage` (grant/revoke its tools, configure sessions/rebinding). Deny-by-default; registered in `MODULE_GROUPS["integration"]` so `integration::*` / `*::*` cover admins. **Dual registration is mandatory** — backend manifest + `MODULE_GROUPS` AND the frontend `RESOURCE_TYPE_MANIFEST` + `integrations` submodule list; a missing side yields 403 for everyone (pinned by `ResourceTypeManifestMirror.test.ts`) | `backend/app/core/resource_types.py`, `frontend/src/constants/resourceTypes.ts` |
| `RT_SYSTEM_OBSERVABILITY` | constant | Namespaced resource type `"system::observability"` | `backend/app/core/resource_types.py` |
| `RT_SYSTEM_PERMISSIONS` | constant | Namespaced resource type `"system::permissions"` | `backend/app/core/resource_types.py` |
| `RT_SYSTEM_CONFIG` | constant | Namespaced resource type `"system::system_config"` | `backend/app/core/resource_types.py` |
| `ResourceTypeManifest` | dict | Maps every namespaced identifier to its allowed action set; single source of truth for all valid resource types (the count grows with each module; the frontend mirror must match) | `backend/app/core/resource_types.py` |
| `MODULE_GROUPS` (backend) | dict | Maps module names to their submodule lists (`agent`, `integration`, `system`, `platform`, `tenant`) | `backend/app/core/resource_types.py` |
| `get_module_from_resource_type` | function | Extracts module prefix from a namespaced identifier (e.g. `agent::trails` → `agent`) | `backend/app/core/resource_types.py` |
| `is_valid_wildcard` | function | Validates wildcard patterns (`*::*`, `module::*`) against the manifest | `backend/app/core/resource_types.py` |

### Namespaced resource types — permission engine

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `require_permission` | function | FastAPI dependency factory; passes the module string through to `PermissionEngine.authorize()` which handles `::`-delimited identifiers and wildcards | `backend/app/api/deps.py` |
| `BootstrapService._ensure_full_access_policy` | method | Creates `*::*` wildcard policy for the `system_admin` role on startup; uses explicit two-layer namespace format | `backend/app/services/permissions/bootstrap_service.py` |

### Namespaced resource types — API routes & schemas

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `batch_replace_policies` | function | `PUT /user-roles/{role_id}/policies/batch` endpoint handler; validates all policies against `ResourceTypeManifest`; atomic transaction | `backend/app/api/v1/user_roles.py` |
| `create_policy_statement` | function | `POST /user-roles/{id}/policies` endpoint handler; validates `module` against `ResourceTypeManifest` (rejects legacy flat values) | `backend/app/api/v1/user_roles.py` |
| `list_role_policies` | function | `GET /user-roles/{id}/policies` endpoint handler; returns namespaced `module` fields from migrated DB values | `backend/app/api/v1/user_roles.py` |
| `update_policy_statement` | function | `PATCH /user-roles/{id}/policies/{pid}` endpoint handler; validates `module` against `ResourceTypeManifest` | `backend/app/api/v1/user_roles.py` |
| `ResourceTypeRead` | schema | Pydantic model for `/policy/resource-types` response; includes `resource_type` (namespaced), `actions` array, and `module_group` field | `backend/app/schemas/perm_roles.py` |
| `BatchPolicySaveRequest` (backend) | schema | Pydantic model for batch save request body with `policies: list[PolicyStatementCreate]` validation | `backend/app/schemas/perm_roles.py` |

### Namespaced resource types — database migration

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `namespace_resource_types` | migration | Alembic data migration: transforms 15 legacy flat values → 17 namespaced values in `policy_statements.module` and `policy_resources.resource_type`; idempotent (only updates rows without `::`); reversible | `backend/alembic/versions/868d278f04db_namespace_resource_types.py` |

### Namespaced resource types — frontend components

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RolePolicyDialog` | component | Dialog wrapper for role policy editing; displays all policies in a single view; toggle between Form (FreeSolo selectors) and JSON Source Code views; bidirectional sync; batch save on submit; unsaved changes guard; `dialogError` surface | `frontend/src/components/permissions/RolePolicyDialog.tsx` |
| `FreeSoloResourceTypeSelect` | component | MUI `Autocomplete` with `freeSolo`; dropdown lists all manifest entries grouped by module; accepts free-text wildcard input | `frontend/src/components/permissions/FreeSoloResourceTypeSelect.tsx` |
| `FreeSoloActionSelect` | component | MUI `Autocomplete` with `freeSolo`; dropdown lists 10 standard actions; accepts `*` wildcard and custom action strings | `frontend/src/components/permissions/FreeSoloActionSelect.tsx` |
| `PermissionDeniedAlert` | component | Displays structured 403 error with resource type, action, and fallback message; used as primary error surface in dialogs | `frontend/src/components/permissions/PermissionDeniedAlert.tsx` |
| `PermissionErrorSnackbar` | component | Global snackbar for 403 permission denied events; interpolates `resource_type` via i18n | `frontend/src/components/permissions/PermissionErrorSnackbar.tsx` |
| `EditingPolicy` | type | Local state type for policies being edited in `RolePolicyDialog`; includes a `_state` flag (`"unchanged"` \| `"modified"` \| `"added"` \| `"deleted"`) for add/modify/delete tracking | `frontend/src/components/permissions/RolePolicyDialog.tsx` |
| `JsonValidationResult` | type | Union type for JSON validation outcomes: success, parse_error (with line/col), or structure_error (with messages) | `frontend/src/components/permissions/RolePolicyDialog.tsx` |

### Namespaced resource types — frontend data layer

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `RESOURCE_TYPE_MANIFEST` | constant | Frontend mirror of the backend manifest with 28 namespaced entries | `frontend/src/constants/resourceTypes.ts` |
| `MODULE_GROUPS` (frontend) | constant | Module-to-submodule grouping for dropdown rendering | `frontend/src/constants/resourceTypes.ts` |
| `getActionsForResourceType` | function | Returns allowed actions for a namespaced resource type | `frontend/src/constants/resourceTypes.ts` |
| `getModuleForResourceType` | function | Extracts module prefix from a namespaced identifier | `frontend/src/constants/resourceTypes.ts` |
| `batchSaveRolePolicies` | function | API client for `PUT /user-roles/{role_id}/policies/batch` | `frontend/src/api/permissionsApi.ts` |
| `useBatchSaveRolePolicies` | hook | React Query `useMutation` hook for batch save; invalidates role and roles queries on success | `frontend/src/hooks/usePermissions.ts` |
| `BatchPolicySaveRequest` (TS) | type | TypeScript interface for batch save request body (`{ policies: PolicyStatementCreate[] }`) | `frontend/src/types/permissions.ts` |
| `useUnsavedChangesDialog` | hook | Composable hook for tracking dirty state; shows confirmation dialog on Cancel/Escape/backdrop dismiss | `frontend/src/hooks/useUnsavedChangesDialog.tsx` |
| `extractPermissionError` | function | Parses structured 403 error body from API responses | `frontend/src/utils/errorUtils.ts` |
| `parsePermissionError` | function | Extracts `PermissionDeniedDetail` from Axios error objects | `frontend/src/utils/permissionError.ts` |

### Policy & tag frontend

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `TagDefinition` (TS) | TypeScript interface | Client-side type for a tag definition | `frontend/src/types/permissions.ts` |
| `PolicyStatement` (TS) | TypeScript interface | Client-side type for a policy statement | `frontend/src/types/permissions.ts` |
| `PolicyEffect` (TS) | TypeScript enum | `allow` / `deny` | `frontend/src/types/permissions.ts` |
| `TagScope` (TS) | TypeScript enum | `global` / `resource_type` | `frontend/src/types/permissions.ts` |
| `ResourceTypeDef` | TypeScript interface | Client-side shape for a resource type entry: `{ resource_type: string; actions: string[] }` | `frontend/src/types/permissions.ts` |
| `RESOURCE_TYPE_MANIFEST` | TypeScript const | Static frontend mirror of the backend `ResourceTypeManifest` (28 namespaced entries); with `MODULE_GROUPS` it feeds the policy editor's grouped dropdowns and `getActionsForResourceType` | `frontend/src/constants/resourceTypes.ts` |
| `listResourceTypes` | function | API call — `GET /api/v1/policy/resource-types`; returns `ResourceTypeDef[]` | `frontend/src/api/permissionsApi.ts` |
| `useResourceTypes` | hook | React Query `useQuery` hook; fetches `listResourceTypes()`; cached indefinitely (static data) | `frontend/src/hooks/usePermissions.ts` |
| `TagsPage` | React component | Tag definitions table with add/edit/delete | `frontend/src/pages/permissions/TagsPage.tsx` |
| `PolicyEditor` | React component | Policy statement card rendered inside `RolePolicyDialog`; displays module chip, action chips, resource definitions, and tag conditions per policy; owns Remove mutation | `frontend/src/components/permissions/PolicyEditor.tsx` |
| `AddStatementDialog` | React component | Self-contained dialog with structured form for creating a policy statement; uses FreeSolo autocomplete for resource type and action selection; owns `useCreatePolicyStatement` mutation; resets state on open/close | `frontend/src/components/permissions/AddStatementDialog.tsx` |
| `useTagValueOptions` | React hook | Returns allowed values array for a given tag key from the tag definition store | `frontend/src/hooks/useTagValueOptions.ts` |
