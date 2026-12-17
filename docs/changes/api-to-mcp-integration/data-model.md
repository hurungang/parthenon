# Data Model: API-to-MCP Integration

## Model Approach

Aligned with the approved architecture (**API-to-MCP projection on the shared tool registry**), now simplified to a **version-based API integration model**:

- **One shared tool-server / tool / session model.** The existing MCP tool-server entity (`McpServer`) becomes the single tool registry for two tool sources, distinguished by a **source-kind discriminator** (`kind`: `mcp | api`). An **API Integration Profile** is attached one-to-one to the same tool-server identity; tool-server identity, slug namespace, lifecycle status, tenant ownership, sessions, tools, grants, and bindings are all shared.
- **Versioned snapshots, not change sets.** Each integration owns ordered **versions**. A version is a numbered snapshot of the imported OpenAPI specification together with its version-scoped operation catalogue; its curation (exposure and tool descriptions) may be edited in place within that version, but the specification snapshot itself is only replaced by creating a new version. At most one version is active; any version can be activated later (rollback). There is no separate import-review entity, no per-operation change set, and no per-change approval.
- **Full operation catalogue per version.** Every operation of a version's specification is persisted, exposed or unexposed. Curation edits update that version in place and never create a version; a new version is created only when an upgraded specification is saved and something actually changed.
- **Stable shared tool rows across versions.** `McpTool.server_id` remains mandatory and always references the shared tool server; the source kind is derived from the owning tool server's `kind`. Tool rows are keyed per integration + stable operation identity (never duplicated per version); activation repoints `api_operation_id` to the active version's operation and enables only exposed operations, so grants and skill bindings survive version switches and rollback.
- **Sessions are reused, not versioned.** Named API-integration sessions are rows of the existing session entity (`McpSession`) on the shared tool server, shared by all versions, with the existing default-session rule, credential requirement declaration, configured indicators, omission-preserves-update rule, and the **existing** envelope-protected secret location. No second session model and no new secret location are introduced. Supported auth methods for `kind = api` are API key, bearer token, basic auth, and none; OAuth2 and passthrough remain MCP-only.
- **Secrets.** Session credentials live only in the existing protected, tenant- and record-bound envelope on `McpSession`. No spec document, version, configuration blob, base URL, or response ever holds a readable or ciphertext credential.

---

## 1. New Entities

The new entities are the API-integration profile, its version snapshots, and the version-scoped operation catalogue. They hang off the shared tool-server identity.

```mermaid
erDiagram
    Tenant {
        uuid id
        string name
        boolean is_root_tenant
    }
    McpServer {
        uuid id
        uuid tenant_id "mandatory; slug unique per tenant across both kinds"
        string name
        string description
        string slug "tool namespace; reserved prefixes blocked"
        enum kind "mcp | api"
        string base_url "display mirror of active version base_url; not a call target; no embedded credentials"
        enum status "draft | active | inactive | error"
        datetime last_synced_at "MCP live sync only; optional"
        datetime created_at
        datetime updated_at
    }
    ApiIntegrationProfile {
        uuid id
        uuid tool_server_id "one-to-one with a kind=api tool server"
        uuid active_version_id "optional; at most one active version"
        datetime activated_at "null until first activation"
        datetime created_at
        datetime updated_at
    }
    ApiIntegrationVersion {
        uuid id
        uuid api_integration_profile_id
        int version_number "monotonic; unique per integration profile"
        enum status "draft | active | inactive"
        enum source_format "json | yaml"
        string spec_title
        string spec_version "OpenAPI 3.x version"
        json source_document "parsed snapshot; no embedded credentials"
        string content_hash
        string base_url "AUTHORITATIVE call target snapshot; no embedded credentials"
        enum parse_status "valid | valid_with_warnings | invalid (validator-level only; never persisted)"
        json parse_errors "empty for stored versions"
        json warnings "structured non-blocking warnings"
        uuid base_version_id "optional; version compared against when created"
        json change_summary "changed operation keys + added/removed/modified counts; display only"
        uuid created_by_id
        datetime created_at
        uuid activated_by_id "who activated this version"
        datetime activated_at
    }
    ApiOperation {
        uuid id
        uuid api_integration_version_id "version scope"
        string operation_key "unique per version; stable operation identity"
        string operation_id "OpenAPI operationId; optional"
        enum method "get | post | put | patch | delete | head | options"
        string path
        string summary
        string api_description "spec-provided description"
        string curated_description "author override; wins when present"
        json input_schema "derived from parameters and request body"
        json response_schema "selected success response view"
        string tool_name "derived from stable identity; immutable for that identity; unique per tenant"
        boolean is_selected "exposure flag"
        enum sync_status "pending | active | inactive"
        datetime created_at
        datetime updated_at
    }
    McpSession {
        uuid id
        uuid server_id "shared tool server; session model reused"
        string name "unique per server"
        enum auth_type "API subset: api_key | bearer_token | basic_auth | none"
        boolean is_active
        boolean is_default "at most one default per server"
    }

    Tenant ||--o{ McpServer : "owns (kind mcp or api)"
    McpServer ||--o| ApiIntegrationProfile : "has profile (kind=api)"
    ApiIntegrationProfile ||--o{ ApiIntegrationVersion : "has versions"
    ApiIntegrationProfile |o--o| ApiIntegrationVersion : "points to active version"
    ApiIntegrationVersion |o--o{ ApiIntegrationVersion : "is compared against base"
    ApiIntegrationVersion ||--o{ ApiOperation : "snapshots full catalogue"
    McpServer ||--o{ McpSession : "configures (shared session model)"
```

**Sources**: `backend/app/db/models/api_integration.py` (new), `backend/app/db/models/mcp_hub.py` (generalised shared tool server)

### ApiIntegrationProfile

The API-integration profile attached one-to-one to a shared tool server whose `kind` is `api`.

Business rules:
- Exactly one profile per `kind = api` tool server, and none for `kind = mcp`. The **business identity, slug, name, description, lifecycle status, and tenant ownership come from the owning tool server**. The tool server's `base_url` is a **display/derived mirror** only: activation updates it to the newly active version's `base_url`, and rollback updates it back to the older version's value. The **authoritative outbound call target is always the active version's `base_url` snapshot**, never the tool-server column.
- Creates no separate tenant column: tenant scope is inherited through the tool server, exactly as sessions and tools inherit it.
- **No denormalized spec metadata on the profile:** the active specification's title and version are read from the active version (metadata is not copied onto the profile). `active_version_id` is the authoritative pointer to the single active version and is null until the first activation; `Version.status = active` must agree with it.
- Lifecycle is the shared tool server's `status` (`draft` → `active`, with `inactive`/`error` transitions); a draft integration exposes nothing, activation projects the active version's exposed operations' tools as active, deactivation hides them, and reactivation restores them. `activated_at` records the first activation.
- **Wizard stage is derived from aggregate state**, never stored: no version → import stage; no exposed operation → curation stage; no usable session → session stage; otherwise ready to activate. Persisting versions, version-scoped operations, and shared sessions preserves work across navigation and reopening.
- Versions and their operations are retained for rollback and traceability until the integration is deleted. Deletion removes the profile, all versions and their operations, the shared tool server's projected tools (with grants/bindings), and its sessions/credentials, freeing the slug for immediate reuse. Deactivation is the non-destructive alternative.
- Sessions belong to the integration (shared tool server) and are shared across all versions; switching versions never changes sessions or credentials.

### ApiIntegrationVersion

One saved snapshot of the API definition (OpenAPI specification) together with the operation catalogue and curation that belong to that version.

Business rules:
- Belongs to exactly one integration profile and inherits tenant scope through the tool-server/profile chain (no own tenant column).
- `version_number` is monotonic and unique per profile; **initial setup produces version 1**. `status` is `draft` (never activated, or saved awaiting activation), `active` (the single active version), or `inactive` (previously active, superseded by another activation). At most one version per profile is active, consistent with `profile.active_version_id`.
- **Creation rule:** a new version is created **only** when an upgraded OpenAPI 3.x specification is saved and something actually changed relative to the currently active version. `base_version_id` records that compared version. `change_summary` lists the changed operation keys and added/removed/modified counts for display only — there are no per-change decisions or approval rows. If nothing changed, no version is created and the user is told "No changes".
- **Invalid specifications are rejected before any version exists:** malformed content or an unsupported version returns structured, actionable `parse_errors` and creates no version, leaving the active version untouched. Stored versions therefore carry `parse_status` `valid` or `valid_with_warnings`; `invalid` is a validator-level value only and is never persisted as a version.
- **Operations copied on upgrade:** operations are matched by stable operation identity (`operation_key`) against the active version. Matching operations carry forward `is_selected` and `curated_description` while adopting the new specification's facts; added operations default unexposed; modified operations keep the administrator's `curated_description` unless edited in the new version; removed operations are simply absent from the new version (the old version retains its own rows).
- **Authoritative call target:** `base_url` is this version's snapshot used by the REST executor for every call made under this version. Activation sets the shared tool server's display mirror to this snapshot; rollback to an older version changes both the executor's call target and the display mirror to that older version's `base_url`. The tool-server column is never read as a call target.
- **Activation and rollback:** saving an upgrade asks the administrator to confirm activation. Declining leaves the new version saved as `draft` with the current active version unchanged. Any version (including an earlier one) can be activated later; activation demotes the previously active version to `inactive` and makes the chosen version `active`. Nothing is activated automatically or in the background.
- **Audit:** each version records `created_by_id` / `created_at` and `activated_by_id` / `activated_at`, so upgrades and rollbacks are traceable. Versions are retained until integration deletion.
- `source_document` and `base_url` hold no credentials; credential-bearing server URLs are rejected/stripped. `warnings` carries non-blocking findings (e.g. operations without an operation identifier).
- Sessions are not versioned; all versions share the integration's sessions and credentials.

### ApiOperation

One catalogue operation belonging to a single version. Every operation of that version is persisted, exposed or unexposed; it is the unit an administrator toggles and describes and the source of a projected stable tool row.

Business rules:
- Belongs to exactly one version (not directly to the profile). `operation_key` is the **stable operation identity** within the version, unique per version and derived from the API operation identifier when present, otherwise from normalized method + path. The same `operation_key` in different versions represents the same operation across upgrades/rollback.
- **Full catalogue per version:** all operations from the version's specification are persisted even when unexposed; unexposed operations remain stored and visible in the catalogue, clearly distinguishable from exposed ones. Old versions keep their own rows, so an operation absent from a newer version is not "removed" from the old version; it is simply not in the newer version's catalogue.
- `tool_name` follows the existing tool naming convention (`<slug>____<operation>`, four underscores), is unique per tenant across all tools, and is **derived from the same stable operation identity** (operation identifier when present, otherwise normalized method + path). It is **immutable for a stable identity** across versions; a different identity gets a different derived name. A tenant-wide tool-name collision — including with a retained tool row of an older/different operation identity — is a validation error that blocks save/activation. Remediation is to reject the upgrade (or the conflicting operation) or adjust the specification's operation identifier so the derived name is unique; no overwrite occurs.
- **Effective description** = `curated_description` when non-empty, otherwise `api_description`. That effective description is what agents and the tool picker see. `curated_description` is carried into new versions on upgrade unless the administrator edits it.
- `input_schema` is the agent-facing input schema derived from path/query/header/cookie parameters and the request body; `response_schema` is an optional read-only view of the selected success response for the curation UI. Routing metadata (method, path template, parameter locations) is held with the operation and used by the Control Center REST executor, which resolves the outbound target from the **active version's `base_url` snapshot** (never from the tool-server mirror). Neither holds credentials.
- **Curation in place:** enabling/disabling (`is_selected`) and editing descriptions update the version's operations in place and **never create a new version**. On the active version, exposure toggling immediately projects/unprojects the stable tool row (see `McpTool`); on a draft or inactive version it only updates that version's catalogue and has no agent-facing effect until that version is activated.
- `sync_status` tracks projection: `active` (the version is active and the operation is selected; its stable tool row is projected active — the shared tool server's status independently gates whether agents can see it), `pending` (the version is not active and the operation is selected, awaiting that version's activation), `inactive` (not projected — unselected in its version). There is no `removed` status: absence from a version is represented by the absence of a row in that version.
- An operation identity change (for example a renamed operation identifier, or a method/path change without an operation identifier) is a different operation identity in the new version — a new `operation_key`/`tool_name` row — never an in-place rename of the existing tool.

---

## 2. Modified Entities

### Shared Tool Registry Projection

```mermaid
erDiagram
    McpServer {
        uuid id
        uuid tenant_id "mandatory; slug unique per tenant across both kinds"
        string slug "shared tool namespace"
        enum kind "mcp | api — source-kind discriminator"
        enum status "draft | active | inactive | error"
    }
    McpSession {
        uuid id
        uuid server_id "mandatory; shared tool server"
        string name "unique per server"
        enum auth_type "api subset: api_key | bearer_token | basic_auth | none; MCP adds oauth2 | passthrough"
        enum credential_requirement "platform_held | none for API"
        json credential_config "non-secret shape only"
        string encrypted_credentials "existing protected location; write-only"
        json identity_binding "optional role/identity binding"
        boolean is_active
        boolean is_default "at most one default per server"
        datetime created_at
        datetime updated_at
    }
    ApiIntegrationProfile {
        uuid id
        uuid tool_server_id
        uuid active_version_id "at most one active version"
    }
    ApiIntegrationVersion {
        uuid id
        uuid api_integration_profile_id
        int version_number
        enum status "draft | active | inactive"
        json change_summary "changed operations summary; display only"
    }
    ApiOperation {
        uuid id
        uuid api_integration_version_id
        string operation_key "stable identity"
        string tool_name "derived from identity; immutable for identity"
        boolean is_selected "exposure flag"
        enum sync_status "pending | active | inactive"
    }
    McpTool {
        uuid id
        uuid server_id "mandatory; shared tool server (kind determines source)"
        uuid tenant_id "mandatory denormalized tenant stamp"
        uuid api_operation_id "optional; points to active version's operation; cleared when absent"
        string name "namespaced; stable per integration + operation identity; unique per tenant"
        string original_name
        string description "active version operation's effective description"
        json input_schema
        boolean requires_per_identity_credentials "MCP tool override only"
        boolean is_active "visible only when server active and operation exposed in active version"
        datetime created_at
        datetime updated_at
    }
    ToolPermission {
        uuid id
        uuid tool_id
        uuid role_id
        datetime created_at
    }
    Role {
        uuid id
        uuid tenant_id
        string name
    }
    Skill {
        uuid id
        uuid tenant_id
        string name
        boolean is_active
    }
    SkillToolBinding {
        uuid id
        uuid skill_id
        uuid tool_id
        int order
        datetime created_at
    }
    AgentRoleMcpSession {
        uuid role_id
        uuid mcp_session_id
        uuid server_id "shared tool server; either kind"
        datetime assigned_at
        uuid assigned_by
    }

    McpServer ||--o{ McpTool : "provides tools"
    McpServer ||--o{ McpSession : "has sessions"
    McpServer ||--o| ApiIntegrationProfile : "has profile (kind=api)"
    ApiIntegrationProfile ||--o{ ApiIntegrationVersion : "has versions"
    ApiIntegrationVersion ||--o{ ApiOperation : "snapshots catalogue"
    McpTool |o--o| ApiOperation : "active projection (api_operation_id)"
    McpTool ||--o{ ToolPermission : "governed by"
    Role ||--o{ ToolPermission : "granted"
    Skill ||--o{ SkillToolBinding : "invokes via"
    SkillToolBinding }o--|| McpTool : "calls"
    Role ||--o{ AgentRoleMcpSession : "assigned"
    AgentRoleMcpSession }o--|| McpSession : "selects"
    AgentRoleMcpSession }o--|| McpServer : "scoped to"
```

**Sources**: `backend/app/db/models/mcp_hub.py`, `backend/app/db/models/api_integration.py`

### McpTool (shared tool registry)

Changes:
- **Added optional `api_operation_id`** — points to the operation row in the **active version** of the owning integration; re-pointed on every activation. Cleared when the operation identity is absent from the newly activated version. Unset for MCP tools.
- **`server_id` remains mandatory** and references the shared tool server (which may be `kind = mcp` or `kind = api`). There is **no** owner discriminator or optional server reference on the tool; **source kind is derived from the owning tool server's `kind`**.
- Tenant stamp (`tenant_id`) remains mandatory and denormalized; for projected tools it always equals the owning tool server's tenant. `name` stays unique per tenant.
- **One stable tool row per integration + operation identity, across versions.** A tool row is never duplicated per version. Its `name` is the operation's namespaced tool name derived from the stable identity (immutable for that identity), `original_name` is the operation key/identifier, `description` is the active operation's effective description, and `input_schema` is its derived input schema.
- **Activation of version V:** for each operation in V, find (by `tool_name`) or create the stable tool row, update its `original_name` / `description` / `input_schema`, set `api_operation_id` to V's operation, and set `is_active` true iff the operation is selected. Any existing tool of the integration whose tool name is absent from V, or whose V operation is unselected, is deactivated (`is_active = false`) with `api_operation_id` cleared when absent. Deactivated tools keep their row, permission grants, and skill bindings, so a later activation or rollback restores them. Activation also updates the shared tool server's `base_url` display mirror to V's `base_url` snapshot; the REST executor always uses the active version's snapshot as the call target.
- **Curation on the active version:** toggling exposure immediately creates/reactivates the stable tool row (first exposure) or deactivates it while preserving the row, grants, and bindings; description/schema edits update the active row in place. Toggling a draft or inactive version has no tool effect until that version is activated.
- **Rollback/version switch:** activating any version runs the same projection, re-enables that version's selected operations, hides operations absent or unselected in it, changes both the executor's call target and the tool server's display mirror to that version's `base_url`, and never changes sessions, credentials, grants, or bindings. A tool name collision during save/activation blocks with a validation error rather than overwriting a retained tool row; resolve by rejecting the upgrade/conflicting operation or adjusting the specification's operation identifier.
- `requires_per_identity_credentials` applies to MCP tools only; API-integration tools leave it unset (API auth is platform-held via the integration's sessions; no per-identity credential mode). Deleting the integration removes its projected tools and their grants/bindings.

### ApiOperation (moves to version scope)

- The operation entity now belongs to `ApiIntegrationVersion` (`api_integration_version_id`) instead of the profile/import; `spec_import_id` is gone. Each version owns its own snapshot of operation rows, and the full catalogue is retained per version.
- `sync_status` is simplified to `pending | active | inactive`; the previous `removed` state is removed (absence from a version is the absence of a row). `is_selected` and `curated_description` are copied from the active version into a new version on upgrade and then edited in place on that version.
- Tool naming/identity rules are unchanged except they are explicitly scoped per version while the derived `tool_name` stays stable across versions for a stable identity.

### ApiIntegrationProfile and McpServer

- **Added `active_version_id`** to `ApiIntegrationProfile` (nullable; at most one active version), with `activated_at`. Spec title/version metadata are not duplicated on the profile; they are read from the active version, whose `base_url` snapshot is the authoritative call target.
- **`McpServer`** is unchanged from the shared-tool-server model: `kind` discriminator (`mcp | api`), `status` extended with `draft` (API-only), shared slug namespace across both kinds with reserved-prefix blocking (`system`, `decision`, `cc`), and a one-to-one profile relationship for `kind = api`. For `kind = api`, the tool server's `base_url` is a display/derived mirror updated on activation and rollback to the active version's snapshot; the REST executor never reads it as a call target. Existing MCP rows and behaviour are untouched.

### McpSession (shared session entity — reused, not versioned)

- **Structurally unchanged**; no new session entity and no new secret location. API-integration sessions are rows of `McpSession` under the shared tool server (`kind = api`) and are shared across all versions and version switches.
- For `kind = api`, the allowed `auth_type` subset is `api_key`, `bearer_token`, `basic_auth`, `none`; OAuth2 and passthrough remain MCP-only. Existing rules reused verbatim: session `name` unique per server; at most one `is_default` per server; a sole session is automatically the default; omission on update preserves the stored secret; `is_active` hides a session without deleting its credentials.
- `credential_config` holds **non-secret** metadata only; all credential values live only in `encrypted_credentials`, the existing protected envelope location (tenant- and record-bound through the shared tool server). Only a *configured / not-configured* indicator is ever surfaced; omitting the secret preserves it; rotating updates the same session. Removing a session deletes its protected credentials.
- Session resolution reuses the existing rules: the default session or a role/identity-bound session (via `AgentRoleMcpSession`), resolved and decrypted only in Control Center at call time.

### ToolPermission, SkillToolBinding, AgentRoleMcpSession, Tenant

- **ToolPermission** — no change; grants reference the shared tool row and role and survive deactivation, version switches, and rollback because the stable tool row is retained.
- **SkillToolBinding** — no change; `tool_id` references the shared stable tool row, so bindings survive deactivation, version switches, and rollback. A changed operation identity is a different tool row and does not inherit the old bindings.
- **AgentRoleMcpSession** — structurally unchanged; because sessions live on the shared tool server/session model it naturally supports role-bound sessions for API integrations and is unaffected by version switches.
- **Tenant** — relationship only; owns shared tool servers and wraps protected session credentials under the existing envelope location.

---

## 3. Removed Entities/Fields

These are **proposal-design changes**, not removals of shipped production entities or fields:

- `ApiSpecImport` and `ApiOperationChange` (introduced earlier in this proposal's design) are removed, replaced by `ApiIntegrationVersion` and version-scoped `ApiOperation`.
- `ApiOperation.spec_import_id` is replaced by `api_integration_version_id`.
- `ApiOperation.sync_status` no longer includes `removed`; absence from a version is represented by absence of the operation row in that version.
- No production entity or field is removed; existing MCP Hub, session, tool, permission, skill, and role-session entities keep their current shape and behaviour.

---

## 4. Schema File References

| Path | Change |
|------|--------|
| `backend/app/db/models/api_integration.py` | **Create.** `ApiIntegrationProfile`, `ApiIntegrationVersion`, `ApiOperation` with enums: version status (`draft | active | inactive`), spec source format (`json | yaml`), spec parse status (`valid | valid_with_warnings | invalid` — `invalid` is validator-level only and never persisted), HTTP method, operation sync status (`pending | active | inactive`). `ApiIntegrationVersion.base_url` is the authoritative call-target snapshot. No `ApiSpecImport` / `ApiOperationChange` models. |
| `backend/app/db/models/mcp_hub.py` | **Update.** `McpServer` (shared tool server): add `kind` discriminator enum (`mcp | api`), extend `status` enum with `draft` (API-only), add one-to-one relationship to `ApiIntegrationProfile`; for `kind = api`, `base_url` serves only as the display mirror updated on activation/rollback (no new column). `McpTool`: add optional `api_operation_id` link to `ApiOperation` and its relationship; `server_id` stays mandatory. `McpSession`: structurally unchanged (reused and shared across versions; auth-type subset enforced at the service layer). Resolve forward references cleanly. |
| `backend/app/db/models/__init__.py` | **Update.** Import `ApiIntegrationProfile`, `ApiIntegrationVersion`, `ApiOperation` and their enums so Alembic autogenerate detects them. |
| `backend/app/db/models/skills.py` | **No field change required.** `SkillToolBinding.tool_id` resolves to projected stable `McpTool` rows without change; bindings survive deactivation, version switches, and rollback by tool id. |
| `backend/app/db/models/agents.py` | **No change.** `AgentRoleMcpSession` remains as-is; its `server_id` now naturally covers `kind = api` tool servers. |
| `backend/app/core/secret_registry.py` | **No new secret location added.** Verified: the existing `mcp_session_credentials` entry (`mcp_sessions.encrypted_credentials`, envelope protection, `scope_owner = via_parent`) already covers API-integration session rows because sessions remain in the shared `mcp_sessions` table under the shared tool server. No code change required; documentation/audit inventories should describe the existing location as shared. |
| `backend/alembic/versions/` | **Migration directory.** Generate the migration from the updated SQLAlchemy models with `alembic revision --autogenerate`; do not hand-write DDL. Existing MCP servers default to `kind = mcp` and keep their non-draft status; existing tool rows keep `api_operation_id` unset. |

---

## 5. Master Data Model Update Instructions

Run these during the master-update stage:

- **`docs/master/data-model/overview.md`**
  - Add an `ApiIntegrations` domain node to the Cross-Domain Relationship Map and relationships `Tenancy ||--o{ ApiIntegrations : "owns integrations/sessions"` and `ApiIntegrations ||--o{ McpHub : "projects tools into shared registry"`.
  - Add a **Domain Modules** table row: *API Integrations* — API-integration profiles on the shared tool server, ordered versions (at most one active, activation/rollback), per-version operation catalogue and in-place curation, stable projected tools, changed-operations summaries, and shared named sessions with protected credentials — linking to `modules/api-integrations/entities.md`; update the **MCP Hub** row wording to say the tool server/session/tool registry is shared with API integrations via source kind.
  - Add a concise **Domain Diagrams** section (exact existing overview heading) with the two diagrams from this document (profile/version/operation aggregate and shared tool registry projection), the `**Source**` lines, and the key invariants: tenant ownership, shared tool-server namespace across both kinds, source kind derived on the tool server, versioned snapshots with at most one active version, active version `base_url` snapshot authoritative for calls with the tool-server `base_url` a display mirror, stable tool rows preserved across version switches/rollback, a stable operation identity's tool name never changes, at most one default session per tool server, one session model and one protected secret location, and protected credentials never disclosed.
- **Create `docs/master/data-model/modules/api-integrations/entities.md`**
  - Mirror the structure of `modules/mcp-hub/entities.md`: ER diagrams (aggregate ≤15 nodes, projection diagram ≤15 nodes), `**Source**` lines naming `backend/app/db/models/api_integration.py` and `backend/app/db/models/mcp_hub.py`, business rules, and the entity description table (`ApiIntegrationProfile`, `ApiIntegrationVersion`, `ApiOperation`) plus how they attach to the shared `McpServer` (kind `api`), reuse `McpSession` across versions, and project into stable `McpTool` rows.
  - Include the initial version-1 rule, new-version-only-when-spec-changed rule, changed-operations summary (display only, no per-change approval), no-version-on-invalid-upload (`invalid` is validator-level only), copy-forward of exposure and curated descriptions, in-place curation without creating a version, activation confirmation and rollback, creator/activator audit, full catalogue persistence, stable tool-name/identity rule (collision handling: reject upgrade/operation or adjust operationId), activation/toggle projection and preserved grants/bindings, authoritative active-version `base_url` vs tool-server display mirror, shared sessions, and secret-protection rules (no new secret location).
- **`docs/master/data-model/modules/mcp-hub/entities.md`**
  - Generalise the tool-server diagram and table to the shared tool server: `kind` (`mcp | api`) and `draft`-capable status (draft API-only), shared slug namespace with reserved-prefix rules. Note the profile/version relationship and `active_version_id` pointer are documented on the API Integrations page.
  - Note `McpSession` is the shared session entity reused for API integrations (auth subset API key, bearer token, basic auth, none; OAuth2/passthrough MCP-only), shared across versions, with one protected credential location.
  - Update `McpTool` to show optional `api_operation_id` pointing to the active version's operation and re-pointed on activation; tool rows are stable per integration + operation identity across versions, deactivated tools keep rows/grants/bindings, and source kind is derived from the owning tool server. Note that for `kind = api` the tool-server `base_url` is a display mirror updated on activation/rollback, while the active version's `base_url` snapshot is authoritative for outbound calls. `ToolPermission` unchanged.
- **`docs/master/data-model/modules/skills/entities.md`**
  - Add one note that `SkillToolBinding.tool_id` may reference stable tools projected from API integrations as well as MCP tools, with no schema change; bindings survive deactivation, version switches, and rollback because they reference the tool id.
- **`docs/master/data-model/modules/security/entities.md`**
  - Update the reversibly protected list / protected secret surfaces to state that API-integration session credentials use the **existing** `McpSession.encrypted_credentials` location (tenant- and record-bound through the shared tool server); no new secret location is added. Configured indicators only, omission preserves stored value, rotation coverage unchanged, Control Center sole decryptor; sessions are shared across versions.
  - Note that spec documents, versions, base URLs, and session `credential_config` carry no credential material; the OAuth client secret location remains MCP-specific.
- **`docs/master/data-model/modules/agents/entities.md`** (if role session selection is described there)
  - Note `AgentRoleMcpSession` is structurally unchanged and now naturally covers API-integration sessions because sessions live on the shared tool server/session model; session selection is unaffected by version switches.
