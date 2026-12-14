# Technical Specification: Built-in Agent Identities

## Technical Overview

Built-in agent identities are a **second kind of the existing agent principal**, not a parallel identity system. `AgentIdentity` gains an `identity_kind` discriminator whose only new value is `built_in`; everything downstream (roles through `AgentRoleIdentity`, `AgentType.identity_id` bindings, permission resolution, execution logging, audit) is reused unchanged. The four behavioural consequences are implemented as narrow additions:

- **Creation** is provider-free and quota-checked in Control Center, the only database gateway.
- **Token health** classifies a non-token-bearing identity as not applicable and skips it before any target, count or audit row is produced.
- **Execution preflight** therefore receives an empty target list for a built-in identity and returns `proceed` — the Communication Hub gate is not modified.
- **Credential compatibility** is declared once on MCP sessions and tools, then enforced when an agent type is saved, so a built-in identity is refused before a run rather than during one.

No new deployable, no new service class, no new trust path, and no new datastore. Agent Runtime and Communication Hub remain verify-and-forward and never see identity credentials.

### Migration and backfill constraints

- **Additive enum value (quota dimension).** The built-in identity dimension is a new value on the already-deployed quota-type native enum. Adding a value to a deployed native enum is not the same as adding a nullable column: it must be introduced explicitly in a dedicated migration, be additive only (no reordering, no removals), and is forward-only in practice because PostgreSQL cannot cleanly remove an enum value on rollback. The value is introduced before any code writes it.
- **New discriminator backfill.** `identity_kind` on the already-populated `agent_identities` table needs an unambiguous default/backfill for pre-existing rows — every one of them is `provider_backed` — so no identity is ever left without a kind. A missing value is also treated as `provider_backed` on read.
- **Credential requirement backfill.** Existing MCP sessions are backfilled from their auth type at migration time (only `passthrough` becomes `per_identity`; `none` becomes `none`; OAuth2 and every other stored-credential type become `platform_held`), so no session is left without a declaration and no existing configuration becomes newly invalid. OAuth2 tokens are stored and refreshed by the platform, so a built-in identity can use such a session.
- **License column.** The new license limit is nullable and has no default; absence means the license does not override the dimension and resolves to the free-tier default. An explicit `0` means "this license grants no built-in identities".
- **Schema-file edits.** On `AgentIdentity` in `backend/app/db/models/agents.py`, add the `identity_kind` attribute backed by a two-value enum, annotate the token attributes as provider-backed-only, and note the delete-while-referenced restriction; `AgentIdentityStatus`, `AgentIdentityType` and `AgentType.identity_id` keep their shape. Add the new limit to `TenantLicense`, extend the free-tier defaults owned by the licensing service, and add the new value to the quota-type enum.

## Component Breakdown

### 1. Identity principal and discriminator

`AgentIdentity` carries `identity_kind` (`provider_backed` | `built_in`) alongside the unchanged `identity_type`, which continues to describe the principal flavour of a provider-backed identity and is never overloaded as the discriminator. Because `identity_type` stays NOT NULL, a built-in record stores its existing default value only to satisfy the column; no product surface reads it for a built-in identity. `status` already covers the built-in lifecycle (`active` → `suspended` → `deprovisioned`), so no extra status value is added. For a built-in identity every token, realm and refresh attribute stays empty and is never written.

### 2. Identity lifecycle service and API

`AgentIdentityService` keeps one lifecycle for both kinds. `create_builtin_identity` writes a token-free, provider-free principal scoped to the resolved tenant and enforces per-tenant name uniqueness; `create_identity` (provider-backed) is untouched. `list_identities`, `get_identity` and `update_identity` project the kind and refuse realm-field writes on a built-in identity rather than dropping them. `retire_identity` moves the identity to `deprovisioned` while keeping role assignments, agent-type references and history intact. `delete_identity` keeps its single referential guard, and because the quota count is derived live, a successful delete releases the slot and frees the name. Token operations (`refresh_token`, `get_reauth_url`) refuse built-in identities at the service boundary so no route can imply a credential exists.

Router handlers (`create_agent_identity`, `list_agent_identities`, `get_agent_identity`, `update_agent_identity`, `delete_agent_identity`, `retire_agent_identity`, `refresh_identity_token`, `get_reauth_url`) keep the existing `agent::agents` read/create/update/delete permission dependencies and the existing 404/409 mappings.

### 3. Quota dimension

`TenantLicensingService` resolves the new limit through `EffectiveLimits`: an active license contributes its own value when set, and a null value falls back to that tier's plan default from `license_tier_defaults` (free 5, team 25, enterprise 100); an unlicensed tenant resolves to the free tier's plan default; an explicit `0` grants none. `assign_license` persists and audits the resolved value.

`TenantQuotaService` adds `count_builtin_identities` (a live count of the tenant's `built_in` identities across all statuses — retirement retains the slot, deletion releases it), `check_builtin_agent_identities` returning the shared `QuotaCheckResult`, and `ensure_builtin_agent_identities` raising `QuotaExceededError` with the structured `QuotaBlockedPayload`. `get_usage` gains the limit and the current count so the UI can warn before submission. The dimension is consulted only at built-in identity creation; `TenantQuotaUsage` keeps its counter rows reserved for monthly executions.

### 4. Token health and preflight

`is_token_bearing_identity` is the single predicate that decides whether an identity has credentials. `classify_identity_health` short-circuits for a non-token-bearing identity and returns no state (never `unknown`); `compute_identity_state` propagates that. `TokenHealthService.list_identity_states` skips such identities so the dashboard summary (`get_token_health`) counts and itemises only provider-backed identities. `resolve_execution_targets` skips a built-in identity before appending a `PreflightTarget`, so `run_preflight` neither auto-refreshes it nor writes a `TokenHealthCheck` row, and the empty target list yields a `PreflightResult` with a `proceed` verdict. `enforce_execution_preflight` consumes the verdict and needs no change.

### 5. Credential requirement boundary

`McpSession.credential_requirement` is the authoritative declaration (`platform_held` | `per_identity` | `none`), defaulted from `McpSessionAuthType` when a client omits it so existing payloads keep working. Only `passthrough` is `per_identity`; stored-credential sessions (API key, bearer token, basic auth, **OAuth2**) are `platform_held` because the platform holds and refreshes their token. `McpTool` carries a nullable `requires_per_identity_credentials` override; when null, the tool inherits from the session the **role actually uses** for that server (not from an unrelated session on the same server). `create_mcp_session` / `update_mcp_session` accept and validate the declaration and expose the effective value on `McpSessionRead`.

`resolve_credential_requirement_violations` (in the existing binding-validation module, next to `validate_bindings`) resolves the servers reached through the role's sessions and the bound skills, returning the existing `BindingError` shape with a dedicated rule value. `create_agent_type` and `update_agent_type` call it before the write and return 422 with `CredentialRequirementFailureDetail`, which names the violating server and the provider route; the same guard applies on the assistant/management write path so parity holds. `BindingValidationFailureDetail` remains the shape for role-access/duplicate failures.

### 6. Frontend identity surfaces

`AgentIdentityListPage` gains a kind column, a quota strip driven by `getTenantUsage`, and kind-aware actions (built-in: assign roles, retire, delete; provider-backed: the unchanged refresh/re-auth actions and `getIdentityTokenStatus` chip). `AgentIdentityDialog` becomes a two-mode create dialog: the existing OAuth popup flow for provider-backed, and a built-in branch with a single limitations information bar whose help affordance opens one factual comparison dialog (no evaluation/production labelling), inline name validation, and the pre-emptive quota panel. `AgentIdentityViewDialog` renders a kind-aware detail and never exposes a token-health surface for a built-in identity. `AssignRolesToIdentityDialog` is reused unchanged because role assignment is identical for both kinds.

`AgentTypeForm` shows the identity kind in the selector, shows which bound servers require per-identity credentials, and clears a previous refusal when the identity changes; the save-time refusal returned by `create_agent_type` / `update_agent_type` is rendered by `AgentTypeSaveErrorAlert` in the agent-type form's host panels. `QuotaBlockedAlert` (with `extractQuotaBlocked`) renders the structured 403 inside the create dialog; `useTokenHealth` and `getTokenHealth` are untouched and continue to serve only token-bearing entities.

## API Changes

| Method | Route | Change |
|---|---|---|
| GET | `/api/v1/agents/identities` | Unchanged contract; response items gain `identity_kind` |
| POST | `/api/v1/agents/identities` | Accepts `identity_kind: built_in` with `name` only; quota-checked before write; 403 with structured payload when exhausted |
| GET | `/api/v1/agents/identities/{identity_id}` | Response gains `identity_kind`; built-in token fields are null |
| PUT | `/api/v1/agents/identities/{identity_id}` | Kind-aware: name/status updates allowed, realm fields refused for built-in |
| POST | `/api/v1/agents/identities/{identity_id}/retire` | **New** — moves the identity to `deprovisioned`, idempotent, returns the updated record |
| DELETE | `/api/v1/agents/identities/{identity_id}` | Unchanged route; 409 still blocks while an agent type references it; success releases the quota slot |
| POST | `/api/v1/agents/identities/{identity_id}/refresh-token` | Refuses built-in identities with a kind-specific error |
| GET | `/api/v1/agents/identities/{identity_id}/reauth-url` | Refuses built-in identities with a kind-specific error |
| POST | `/api/v1/agents/types` | **New save-time refusal** — 422 credential-requirement detail when a built-in identity is bound to a per-identity-credential server; retired identities refused |
| PUT | `/api/v1/agents/types/{type_id}` | Same save-time refusal as create |
| POST | `/api/v1/mcp/servers/{server_id}/sessions` | Accepts `credential_requirement`; derived from auth type when omitted |
| PUT | `/api/v1/mcp/servers/{server_id}/sessions/{session_id}` | Same declaration; read model returns the effective value |
| GET | `/api/v1/dashboard/token-health` | Counts and items exclude non-token-bearing identities |
| POST | `/api/v1/internal/token-health/preflight` | Unchanged contract; returns an empty target list and `proceed` for built-in identities |
| GET | `/api/v1/tenant/usage` | Response gains the built-in identity limit and current usage |

## State Management (frontend)

No global store is introduced. Identity list state stays in React Query under the `['agents', 'identities', ...]` key family, and every create/update/retire/delete invalidates it so the list and its count refresh without a page reload. Quota state comes from the existing tenant-usage read (`getTenantUsage`) and is invalidated alongside the identity queries; the create dialog holds only local form state (selected kind, name, dialog error) and derives the pre-emptive limit panel from the fetched usage. The detail dialog keeps its per-identity query keyed by identity id.

Dialog error handling follows the project standard: an unknown-typed dialog error state, cleared on open and close, with the structured quota alert (or the permission-denied fallback) rendered first in the content. Token health remains a read-only dashboard concern fetched by `useTokenHealth`; nothing about it is cached per identity on the client.

## Data Access Patterns

All reads and writes go through Control Center HTTP APIs from the frontend; the frontend never touches the database and never receives token material. Tenant scoping is implicit for every query — the identity, quota, and token-health services operate on the request-scoped tenant session or on an explicitly resolved tenant id, and the preflight audit rows take their tenant from the agent type.

- **Identity reads** are tenant-scoped selects on `AgentIdentity`; the list is unpaginated by default beyond the existing limit/offset.
- **Quota counting** is derived live from records (never a counter row) so deletion releases the slot immediately and no reconciliation job exists.
- **Retire** is a status write only; no relational rows are removed, so execution and audit history keep a resolvable reference.
- **Delete** performs a referencing-agent-type check before the row delete, preserving the "identity cannot be deleted while referenced" rule.
- **Token-health reads** compute state at read time from timestamps and skip non-token-bearing identities; the preflight path writes one immutable audit row per *evaluated* target, which for a built-in identity is zero rows.
- **Credential compatibility** is resolved from configuration (role sessions, bound skills, tool overrides) at save time only — no run-time inference, no per-call lookup.

## Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `AgentIdentity` | model | Agent principal; gains `identity_kind` and read-time `provider_backed` fallback | `backend/app/db/models/agents.py` |
| `AgentIdentityKind` | enum (new) | Two-value discriminator: `provider_backed`, `built_in` | `backend/app/db/models/agents.py` |
| `AgentIdentityStatus` | enum | Unchanged lifecycle: `active`, `suspended`, `deprovisioned` | `backend/app/db/models/agents.py` |
| `AgentIdentityType` | enum | Unchanged principal flavour; not the kind discriminator | `backend/app/db/models/agents.py` |
| `AgentType` | model | `identity_id` may reference either identity kind | `backend/app/db/models/agents.py` |
| `AgentRoleIdentity` | model | Role assignment join; identical for both kinds | `backend/app/db/models/agents.py` |
| `McpSession` | model | Gains `credential_requirement` | `backend/app/db/models/mcp_hub.py` |
| `McpTool` | model | Gains nullable `requires_per_identity_credentials` override | `backend/app/db/models/mcp_hub.py` |
| `McpSessionAuthType` | enum | Source of the default credential requirement | `backend/app/db/models/mcp_hub.py` |
| `CredentialRequirement` | enum (new) | `platform_held`, `per_identity`, `none` | `backend/app/db/models/mcp_hub.py` |
| `TenantLicense` | model | Gains nullable `max_builtin_agent_identities` | `backend/app/db/models/tenant_license.py` |
| `LicenseTier` | enum | `free`, `team`, `enterprise` | `backend/app/db/models/tenant_license.py` |
| `QuotaType` | enum | Gains `builtin_agent_identities` | `backend/app/db/models/tenant_quota_usage.py` |
| `TenantQuotaUsage` | model | Counter rows, still only for monthly executions | `backend/app/db/models/tenant_quota_usage.py` |
| `TokenHealthState` | enum | `healthy`, `expiring`, `expired`, `unknown` — no new value added | `backend/app/db/models/token_health.py` |
| `TokenHealthCheck` | model | Immutable preflight audit row; never written for built-in identities | `backend/app/db/models/token_health.py` |
| `TokenHealthTargetKind` | enum | `agent_identity`, `mcp_session` | `backend/app/db/models/token_health.py` |
| `AgentIdentityService` | class | Single lifecycle for both identity kinds | `backend/app/services/agents/identity_service.py` |
| `create_builtin_identity` | method (new) | Provider-free, token-free, tenant-scoped creation with name uniqueness | `backend/app/services/agents/identity_service.py` |
| `create_identity` | method | Unchanged provider-backed creation | `backend/app/services/agents/identity_service.py` |
| `list_identities` | method | Lists both kinds, projecting the kind | `backend/app/services/agents/identity_service.py` |
| `get_identity` | method | Single identity read, kind-aware | `backend/app/services/agents/identity_service.py` |
| `update_identity` | method | Name/status updates; realm fields refused for built-in | `backend/app/services/agents/identity_service.py` |
| `retire_identity` | method (new) | Idempotent transition to `deprovisioned`, references preserved | `backend/app/services/agents/identity_service.py` |
| `delete_identity` | method | Unchanged referential guard; success frees the quota slot | `backend/app/services/agents/identity_service.py` |
| `refresh_token` | method | Refuses non-token-bearing identities | `backend/app/services/agents/identity_service.py` |
| `get_reauth_url` | method | Refuses non-token-bearing identities | `backend/app/services/agents/identity_service.py` |
| `AgentIdentityConflictError` | exception | Delete blocked by a referencing agent type | `backend/app/services/agents/identity_service.py` |
| `AgentIdentityKindError` | exception (new) | Kind-specific refusal (realm writes on built-in, token ops) → 400 | `backend/app/services/agents/identity_service.py` |
| `AgentIdentityNotFoundError` | exception | Unknown identity id | `backend/app/services/agents/identity_service.py` |
| `AgentOAuthError` | exception | Provider-side OAuth failure; never raised for built-in identities | `backend/app/services/agents/identity_service.py` |
| `classify_identity_health` | function | Returns no state for a non-token-bearing identity; provider rules unchanged | `backend/app/services/token_health.py` |
| `compute_identity_state` | function | Read-time health state, propagating the not-applicable result | `backend/app/services/token_health.py` |
| `is_token_bearing_identity` | function (new) | Single predicate: does this identity carry credentials | `backend/app/services/token_health.py` |
| `TokenHealthService` | class | Tenant-scoped token-health evaluation and persistence | `backend/app/services/token_health.py` |
| `list_identity_states` | method | Skips non-token-bearing identities | `backend/app/services/token_health.py` |
| `resolve_execution_targets` | method | Skips built-in identities before appending a target | `backend/app/services/token_health.py` |
| `run_preflight` | method | Evaluates targets, writes audit rows, returns the verdict | `backend/app/services/token_health.py` |
| `PreflightTarget` | named tuple | One token-bearing target resolved for preflight | `backend/app/services/token_health.py` |
| `PreflightResult` | schema | Verdict plus per-target reports, warnings and blocked messages | `backend/app/schemas/token_health.py` |
| `enforce_execution_preflight` | function | Communication Hub gate; consumes the verdict, unchanged | `backend/app/services/gateway/preflight_gate.py` |
| `TenantQuotaService` | class | Effective-limit checks and enforcement gates | `backend/app/services/tenancy/quota_service.py` |
| `count_builtin_identities` | method (new) | Live count of the tenant's built-in identities (all statuses) | `backend/app/services/tenancy/quota_service.py` |
| `check_builtin_agent_identities` | method (new) | Non-raising check returning `QuotaCheckResult` | `backend/app/services/tenancy/quota_service.py` |
| `ensure_builtin_agent_identities` | method (new) | Raising gate used at creation | `backend/app/services/tenancy/quota_service.py` |
| `get_usage` | method | Tier, limits and usage including the new dimension | `backend/app/services/tenancy/quota_service.py` |
| `QuotaExceededError` | exception | Carries the structured payload mapped to 403 | `backend/app/services/tenancy/quota_service.py` |
| `QuotaCheckResult` | dataclass | Structured check outcome (never raises) | `backend/app/services/tenancy/quota_service.py` |
| `QuotaTypeLiteralAlias` | type alias (new) | Quota-type union widened with `builtin_agent_identities` | `backend/app/services/tenancy/quota_service.py` |
| `TenantLicensingService` | class | License lifecycle and effective-limit resolution | `backend/app/services/tenancy/licensing_service.py` |
| `EffectiveLimits` | dataclass | Resolved limits incl. `max_builtin_agent_identities` | `backend/app/services/tenancy/licensing_service.py` |
| `get_effective_limits` | method | Active-license limits or free-tier defaults | `backend/app/services/tenancy/licensing_service.py` |
| `assign_license` | method | Persists the new limit with supersede semantics and audit | `backend/app/services/tenancy/licensing_service.py` |
| `FREE_TIER_MAX_BUILTIN_AGENT_IDENTITIES` | constant (new) | Free-tier default of 5 | `backend/app/services/tenancy/licensing_service.py` |
| `BUILTIN_IDENTITY_UPGRADE_PATH` | constant (new) | Built-in-specific refusal upgrade path (raise plan or connect provider) | `backend/app/services/tenancy/quota_service.py` |
| `QuotaBlockedPayload` | schema | Structured refusal: code, quota type, tier, limit, used, upgrade path | `backend/app/schemas/tenant_quota.py` |
| `TenantUsageRead` | schema | Tenant tier, limits and usage incl. the new dimension | `backend/app/schemas/tenant_quota.py` |
| `AgentIdentityCreate` | schema | Accepts `identity_kind`; built-in requires only `name` | `backend/app/schemas/agents.py` |
| `AgentIdentityUpdate` | schema | Kind-aware update payload | `backend/app/schemas/agents.py` |
| `AgentIdentityRead` | schema | Projects `identity_kind`; token fields null for built-in | `backend/app/schemas/agents.py` |
| `McpSessionCreate` | schema | Accepts `credential_requirement` with auth-type default | `backend/app/schemas/mcp_hub.py` |
| `McpSessionUpdate` | schema | Same declaration on update | `backend/app/schemas/mcp_hub.py` |
| `McpSessionRead` | schema | Returns the effective credential requirement | `backend/app/schemas/mcp_hub.py` |
| `McpToolRead` | schema | Exposes the nullable per-identity credential override | `backend/app/schemas/mcp_hub.py` |
| `AgentTypeRead` | schema | Surfaces identity kind/status and per-identity credential servers | `backend/app/schemas/agents.py` |
| `BindingError` | schema | Structured binding failure (resource, rule, message) | `backend/app/schemas/agent_type_bindings.py` |
| `BindingValidationFailureDetail` | schema | 422 detail for role-access and duplicate failures | `backend/app/schemas/agent_type_bindings.py` |
| `CredentialRequirementFailureDetail` | schema (new) | 422 detail naming per-identity-credential servers | `backend/app/schemas/agent_type_bindings.py` |
| `CredentialRequirementBindingError` | schema (new) | `BindingError` subtype carrying server, requirement and tools | `backend/app/schemas/agent_type_bindings.py` |
| `CredentialRequirementServer` | schema (new) | Bound server summary surfaced on the agent-type read model | `backend/app/schemas/agent_type_bindings.py` |
| `DeprovisionedIdentityFailureDetail` | schema (new) | 422 detail when a retired identity is selected | `backend/app/schemas/agent_type_bindings.py` |
| `PROVIDER_CONFIG_ROUTE` | constant (new) | UI remedy route named by the credential refusal | `backend/app/schemas/agent_type_bindings.py` |
| `validate_bindings` | function | Existing role-access/duplicate validation, unchanged | `backend/app/services/agents/binding_validation.py` |
| `resolve_credential_requirement_violations` | function (new) | Resolves per-identity credential conflicts for a candidate binding | `backend/app/services/agents/binding_validation.py` |
| `resolve_per_identity_servers` | function (new) | Bound servers whose effective requirement is `per_identity` | `backend/app/services/agents/binding_validation.py` |
| `resolve_agent_type_credential_views` | function (new) | Bulk (no N+1) resolution of identity kind/status + per-identity servers | `backend/app/services/agents/binding_validation.py` |
| `AgentTypeBindingSpec` / `AgentTypeCredentialView` | named tuples (new) | Candidate binding spec and resolved read view | `backend/app/services/agents/binding_validation.py` |
| `build_credential_requirement_failure` | function (new) | Builds `CredentialRequirementFailureDetail` from violations | `backend/app/services/agents/binding_validation.py` |
| `resolve_deprovisioned_identity` | function (new) | Refusal detail when the selected identity is retired | `backend/app/services/agents/binding_validation.py` |
| `enforce_agent_type_binding_guard` | function (new) | Shared create/update guard (REST + management path) | `backend/app/services/agents/binding_validation.py` |
| `populate_agent_type_credential_views` | function (new) | Fills the agent-type read model's kind/status/per-identity servers | `backend/app/services/agents/binding_validation.py` |
| `derive_credential_requirement` | function (new) | Derives the default requirement from an MCP session auth type | `backend/app/schemas/mcp_hub.py` |
| `create_agent_identity` | endpoint | Dispatches built-in vs provider-backed create; quota gate | `backend/app/api/v1/agents.py` |
| `list_agent_identities` | endpoint | Lists both kinds | `backend/app/api/v1/agents.py` |
| `get_agent_identity` | endpoint | Single identity read | `backend/app/api/v1/agents.py` |
| `update_agent_identity` | endpoint | Kind-aware update | `backend/app/api/v1/agents.py` |
| `delete_agent_identity` | endpoint | Delete with 409 conflict mapping | `backend/app/api/v1/agents.py` |
| `retire_agent_identity` | endpoint (new) | Retire/deprovision transition | `backend/app/api/v1/agents.py` |
| `refresh_identity_token` | endpoint | Refuses built-in identities | `backend/app/api/v1/agents.py` |
| `get_reauth_url` | endpoint | Re-auth URL route; refuses built-in identities | `backend/app/api/v1/agents.py` |
| `create_agent_type` | endpoint | Save-time credential guard and retired-identity refusal | `backend/app/api/v1/agents.py` |
| `update_agent_type` | endpoint | Same guard on update | `backend/app/api/v1/agents.py` |
| `create_mcp_session` | endpoint | Accepts and defaults the credential requirement | `backend/app/api/v1/mcp_hub.py` |
| `update_mcp_session` | endpoint | Same declaration on update | `backend/app/api/v1/mcp_hub.py` |
| `get_token_health` | endpoint | Dashboard summary excluding non-token-bearing identities | `backend/app/api/v1/dashboard.py` |
| `execution_token_preflight` | endpoint | Internal preflight; empty target list for built-in identities | `backend/app/api/v1/internal/token_health.py` |
| `get_tenant_usage` | endpoint | Returns tier, limits and usage incl. the new dimension | `backend/app/api/v1/tenant.py` |
| `AgentIdentityListPage` | component | Identity list with kind column, quota strip and kind-aware actions | `frontend/src/pages/agents/AgentIdentityListPage.tsx` |
| `getIdentityTokenStatus` | function | Provider-backed token chip; not rendered for built-in identities | `frontend/src/pages/agents/AgentIdentityListPage.tsx` |
| `AgentIdentityDialog` | component | Two-mode create dialog: OAuth or built-in with an on-demand limitations dialog and the pre-emptive quota panel | `frontend/src/components/agents/AgentIdentityDialog.tsx` |
| `AgentIdentityViewDialog` | component | Kind-aware identity detail; no token surface for built-in | `frontend/src/components/agents/AgentIdentityViewDialog.tsx` |
| `AgentIdentityRetireDialog` | component (new) | Retire confirmation: lifecycle, history retention, re-point requirement | `frontend/src/components/agents/AgentIdentityRetireDialog.tsx` |
| `AgentIdentityDeleteDialog` | component (new) | Delete confirmation; blocked-while-referenced vs unreferenced; parses the 409 detail | `frontend/src/components/agents/AgentIdentityDeleteDialog.tsx` |
| `AgentTypeSaveErrorAlert` | component (new) | Renders the 422 credential-requirement / deprovisioned refusal, else delegates to the quota/permission alert | `frontend/src/components/agents/AgentTypeSaveErrorAlert.tsx` |
| `AssignRolesToIdentityDialog` | component | Role assignment, shared by both kinds | `frontend/src/pages/agents/AssignRolesToIdentityDialog.tsx` |
| `AgentTypeForm` | component | Identity-kind labels, retired options, credential requirement hints, save-error clearing | `frontend/src/pages/agents/AgentTypeForm.tsx` |
| `QuotaBlockedAlert` | component | Renders the structured quota refusal payload incl. the built-in identity dimension | `frontend/src/components/tenant/QuotaBlockedAlert.tsx` |
| `extractQuotaBlocked` | function | Extracts a `QuotaBlockedPayload` from an error | `frontend/src/utils/quotaErrorUtils.ts` |
| `extractCredentialRequirementFailure` | function (new) | Reads the 422 `credential_requirement_failed` detail | `frontend/src/utils/errorUtils.ts` |
| `extractDeprovisionedIdentityFailure` | function (new) | Reads the 422 `identity_deprovisioned` detail | `frontend/src/utils/errorUtils.ts` |
| `CredentialRequirementBindingErrorDetail` | interface (new) | One violating server/tool in the 422 detail | `frontend/src/utils/errorUtils.ts` |
| `CredentialRequirementFailureDetail` | interface (new) | Frontend mirror of the credential-requirement 422 detail | `frontend/src/utils/errorUtils.ts` |
| `DeprovisionedIdentityFailureDetail` | interface (new) | Frontend mirror of the retired-identity 422 detail | `frontend/src/utils/errorUtils.ts` |
| `createBuiltInIdentity` | function (new) | POSTs a built-in identity create payload | `frontend/src/api/agentIdentityApi.ts` |
| `listAgentIdentities` | function (new) | Identity list call in the new API module (previously inline) | `frontend/src/api/agentIdentityApi.ts` |
| `listIdentityRoles` | function (new) | Fetches the roles assigned to one identity | `frontend/src/api/agentIdentityApi.ts` |
| `retireAgentIdentity` | function (new) | Calls the retire (deprovision) endpoint | `frontend/src/api/agentIdentityApi.ts` |
| `deleteAgentIdentity` | function (new) | Calls the delete endpoint (409 propagated to the dialog) | `frontend/src/api/agentIdentityApi.ts` |
| `listAgentTypesForIdentity` | function (new) | Linked agent types for one identity (client-side filter, no new endpoint) | `frontend/src/api/agentIdentityApi.ts` |
| `parseAgentIdentityConflict` | function (new) | Parses the identity-delete 409 detail (agent type id, name, message) | `frontend/src/api/agentIdentityApi.ts` |
| `BuiltInIdentityCreateInput` | interface (new) | Built-in create payload (name plus the built-in kind) | `frontend/src/api/agentIdentityApi.ts` |
| `AgentIdentityConflictDetail` | interface (new) | Parsed identity-delete 409 detail | `frontend/src/api/agentIdentityApi.ts` |
| `AGENT_IDENTITIES_QUERY_KEY` / `TENANT_USAGE_QUERY_KEY` | constants (new) | React Query key families shared by the identity surfaces | `frontend/src/api/agentIdentityApi.ts` |
| `identityKindOf` | function (new) | Client kind fallback: missing reads as `provider_backed` | `frontend/src/utils/agentIdentityUtils.ts` |
| `isBuiltInIdentity` | function (new) | Kind predicate used by the list, detail and pickers | `frontend/src/utils/agentIdentityUtils.ts` |
| `isRetiredIdentity` | function (new) | Status predicate used to disable retired picker options | `frontend/src/utils/agentIdentityUtils.ts` |
| `invalidateIdentityAndUsage` | function (new) | Invalidates identity + tenant-usage queries after every mutation | `frontend/src/utils/identityQueries.ts` |
| `resolvePerIdentityCredentialServers` | function (new) | Client-side per-identity server resolution from role sessions and skill tools | `frontend/src/utils/credentialRequirementUtils.ts` |
| `RoleMcpSessionInfo` | interface (new) | Role/session shape the credential resolution reads | `frontend/src/utils/credentialRequirementUtils.ts` |
| `getTenantUsage` | function | Fetches tier, limits and usage for the quota strip | `frontend/src/api/tenantApi.ts` |
| `useTokenHealth` | hook | Dashboard token-health query; token-bearing entities only | `frontend/src/hooks/useTokenHealth.ts` |
| `getTokenHealth` | function | HTTP call behind `useTokenHealth` | `frontend/src/api/tokenHealthApi.ts` |
| `AgentIdentity` | interface | Frontend identity type; gains the identity kind | `frontend/src/types/index.ts` |
| `AgentIdentityKind` | type (new) | Frontend union of `provider_backed` and `built_in` | `frontend/src/types/index.ts` |
| `CredentialRequirement` | type (new) | Frontend union of `platform_held`, `per_identity`, `none` | `frontend/src/types/index.ts` |
| `CredentialRequirementServer` | interface (new) | Bound per-identity-credential server on the agent-type read model | `frontend/src/types/index.ts` |
| `QuotaBlockedPayload` | interface | Frontend mirror of the structured refusal | `frontend/src/types/index.ts` |
| `QuotaType` | type | Frontend quota-dimension union, widened with `builtin_agent_identities` | `frontend/src/types/index.ts` |
| `TenantUsageRead` | interface | Frontend mirror of the tenant usage read | `frontend/src/types/index.ts` |
| `en` | i18n catalog | All new identity, quota and guard strings | `frontend/src/i18n/locales/en.json` |
