# Technical Specification: expand-cc-assistant-tool-coverage

## Technical Overview

The change is an expansion of the registry-declared management family set, not a new capability path. The system tool registry remains the single source of truth: it grows from ten to twenty-eight families, each declaring the verbs its REST surface actually offers, an optional parent scope, and typed field declarations. Everything downstream — the parity map, the session resolve payload, the per-tenant `cc` MCP entity rows, the management skill bindings, the meta catalogue and dispatch re-authorization — is derived from that one table. Dispatch gains a non-destructive revoke verb, parent-scoped resolution, per-family field guards and four in-process side effects. Two manifest submodules are added so the adopted REST surfaces become grantable and describable, and a startup top-up extends the per-resource policy statements of already-seeded preset roles.

Delete verbs remain unregistered at every layer. No family declares a readable secret field; credential-minting families state the UI delivery path before the write and return configured indicators only. Permission parity is enforced per user, re-checked at listing time and again before any write, with unknown resource types failing closed.

## Component Breakdown

### 1. Management tool registry (`backend/app/services/agents/system_tool_registry.py`)

**Responsibility:** declare every management family and its tools; own tool names, UUIDs, endpoints and parity pairs.

**Changes:**
- `_MANAGEMENT_RESOURCES` is replaced by a tuple of `_ManagementFamilySpec` records carrying singular, plural, resource type, create action, update action, verb subset, read-only flag and an optional parent descriptor. The ten existing specs keep their current values verbatim; only the container shape changes.
- `_register_management_tools` iterates the declared verb subset instead of emitting create/update/list/get unconditionally, so read-only families register list/get only and credential/state families add `revoke_<singular>`.
- New constants: the read-only verb set, the revoke verb, the read-only resource names, and the four observation families.
- `_next_management_uuid` continues its sequence for the new tools, still skipping the reserved meta block; no deployed id changes.
- `_MANAGEMENT_DATA_FIELDS` gains eighteen entries; `_apply_typed_management_schemas` mutates the new tools in place exactly as it does the existing ones, keeping ids and parity byte-stable.
- `get_parity_map`, `get_management_tool_names`, `get_cc_mcp_hub_entries` and `SystemToolRegistry.canonical_name` are unchanged in behaviour but now cover the larger set.

### 2. Management dispatch and payload validation (`backend/app/api/v1/internal/management_tools.py`, `backend/app/services/agents/management_payload.py`)

**Responsibility:** authorize the caller for the tool's exact parity pair, route by verb, validate and resolve references, write inside the signed tenant, and commit the exactly-once applied marker with the write.

**Changes:**
- `_dispatch` gains a `revoke` branch and passes parent scope into the read and write handlers.
- New parent-resolution helper resolves a parent reference id-or-name inside the tenant before any child write; unknown parent raises the structured 404 with no partial write.
- `_MODELS`, `_SERIALIZERS`, `_SINGULAR_TO_PLURAL`, `_import_model` and `_eager_load_options` gain an entry per model-backed family, with eager loads for the counts/bindings the list and detail screens show; the three aggregate/observation families (`system_configuration`, `dashboard_metrics`, `execution_history`) are served by dedicated read handlers. The per-family allowed field sets are DERIVED from the registry's typed declarations so they cannot drift.
- `_ALLOWED_CREATE_FIELDS` / `_ALLOWED_UPDATE_FIELDS` gain per-family sets; `_list_resource` / `_get_resource` gain parent filters, read-only handling and per-child permission filtering for dashboard indicators and system configuration; `_create_resource` / `_update_resource` gain parent resolution and per-family guards.
- New revoke handler map and revoke dispatcher: idempotent state transitions for API keys, agent clients and tenant invitations, committed through `_commit_with_applied_marker`.
- `_is_write_tool` treats revoke as a write; `compute_effect_key` and `_prepare_applied_marker` are unchanged.
- `list_management_tools_meta` gains the keyword filter via a shared catalogue filter helper.
- `PayloadValidator` is extended only with reuse of existing primitives (`reject_unknown`, `resolve_fk`, `resolve_fk_list`, `coerce_enum`, `coerce_bool`) plus `is_uuid_shaped` for parent reference detection; the structured error shape (`field` / `problem` / `remedy`) is unchanged.

### 3. Assistant seeder and knowledge (`backend/app/services/agents/assistant_seeder.py`, `backend/app/services/agents/assistant_knowledge.py`)

**Responsibility:** seed the per-tenant assistant agent type, the `control-center-management` skill, the per-tenant `cc` MCP entity rows and bindings; supply the assistant's instruction text and platform knowledge corpus.

**Changes:** no structural change. `ASSISTANT_SYSTEM_INSTRUCTION` and `MANAGEMENT_SKILL_INSTRUCTIONS` are rewritten (wider remit, read-only families named as informational, credential-minting statement added); the digest compare in `AssistantSeeder._seed_skill` refreshes existing rows on restart. `_ensure_skill_bindings` and `_ensure_management_tool_rows` derive the larger set automatically. `_KNOWLEDGE_ENTRIES` gains entries for the new family groups. `ASSISTANT_GUARDRAIL_MAX_ITERATIONS` is unchanged.

### 4. Resource type manifest (backend and frontend)

**Responsibility:** declare which resource types and actions the permission engine will evaluate, and group them for the permission UI.

**Changes:** two new constants with `read` / `manage` actions are added to `ResourceTypeManifest` and to the `agent` and `tenant` entries of `MODULE_GROUPS`. No action is added to an existing type. The frontend manifest mirrors both entries and their module-group membership; the mirror test's expected counts change.

### 5. Preset role top-up (`backend/app/services/tenancy/default_tenant_roles.py`)

**Responsibility:** seed and maintain the four default tenant roles.

**Changes:** `sweep_missing_tenant_default_roles` calls the idempotent `_top_up_preset_role` (via `_ensure_preset_role`) for **every** preset on every active tenant, so the per-resource statement top-up also runs against roles that already exist; `statements_topped_up` reports what a run actually added. `_full_tenant_permissions` already derives from the manifest, so the preset *definition* needs no edit; only existing *rows* need the top-up. `validate_presets_against_manifest` stays the drift guard.

### 6. REST surfaces (agent clients, tenant identity providers)

**Responsibility:** keep existing behaviour while moving two surfaces onto manifest-declared types.

**Changes:** the agent-client router's single bare `agent` `manage` dependency becomes `agent::clients` (`read` for list/get, `manage` for writes). The tenant identity-provider routes gain `tenant::identity_providers` (`read` for the authenticated get-by-scope, `manage` for writes); the public unauthenticated provider list keeps its method-aware middleware bypass.

### 7. Agent Runtime and Communication Hub

**Responsibility:** execution and transport.

**Changes:** none to code paths. The assistant turn still carries the constant meta tool set including `human_intervene`; session resolve returns a larger permitted-tool set from the same parity map; `tools/list` still projects only granted tools.

## API Changes

### Management MCP tools (new families and verbs)

| Family | Registered verbs | Parity behaviour |
|---|---|---|
| notification channel | create · update · list · get | `integration::notifications`; create and update map to `manage` |
| notification_recipient_group | create · update · list · get | `integration::notifications` `manage`; channel assignment is an additive update, removal not exposed. The family name carries the `notification_` prefix (tool stems `*_notification_recipient_group*`) because the bare `get_recipient_group` stem already belongs to an agent-facing general system tool. |
| notification log | list · get | read-only, `integration::notifications` `read`; filters: status, channel, group, date range |
| MCP session | create · update · list · get | `integration::mcp_hub` `manage` for all four, including reads (mirrors REST); parent scope: MCP server |
| MCP tool | list · get | read-only, `integration::mcp_hub` `read`; no credential fields |
| agent client | create · update · list · get · revoke | `agent::clients`; writes and revoke map to `manage`, reads to `read`; credential rotation not registered. `revoke_agent_client` sets the PERMANENT `revoked` status (idempotent, the row is kept for audit); reversible deactivation is the update verb with `status` set to `active` or `inactive` |
| agent API key | create · list · get · revoke | `agent::api_keys` `manage` for every verb, reads included |
| user role | create · update · list · get | `system::permissions` `manage`; maps to the `roles` table (`Role`, which carries the policy statements) — not the `user_roles` user↔role assignment junction |
| permission policy | create · update · list · get | `system::permissions` `manage`; parent scope: user role |
| system configuration | list · get · update | `agent` `read` on reads, `agent` `update` on write, mirroring the three model-config child routes; the conversation-turn TTL child is read-only here and written through the tenant-setting family |
| dashboard metrics | list · get | read-only; entry parity `system::observability` `read`, then per-card domain checks inside the handler |
| execution history | list · get | read-only, `agent::trails` `read`; reads execution/session records from `AgentJob` (status, timing, agent, failure), not the per-session `ExecutionLogEntry` log lines |
| decision model provider | create · update · list · get | `system::system_one`; writes `manage`, reads `read` |
| decision model availability | update · list · get | `system::system_one` `manage`; parent scope: provider; no create |
| tenant setting | list · get · update | `tenant::settings`; reads `read`, update `manage`; single row, no create |
| tenant member | update · list · get | `tenant::members`; reads `read`, update `manage`; parent scope: tenant; no create |
| tenant invitation | create · list · get · revoke | `tenant::members`; reads map to `read`, create to `create`, revoke to `manage` (as REST does); parent scope: tenant |
| tenant identity provider | create · update · list · get | `tenant::identity_providers`; writes `manage`, reads `read` |

Existing meta tools keep their names and schemas; `list_management_tools` gains an optional keyword argument.

### REST route adoption

- **Agent clients** (`/api/v1/agent-clients`) — guard moves from bare `agent` `manage` to `agent::clients`: `read` on list/get, `manage` on create, update, status change and credential rotation (rotation stays REST-only and is not an assistant tool).
- **Tenant identity providers** (`/api/v1/system/identity-providers…`) — authenticated get-by-scope requires `tenant::identity_providers` `read`; create/update/toggle/delete require `manage`; the routes authenticate the caller first (`_require_authenticated`) so unauthenticated calls are 401 rather than a DB-backed 403. The unauthenticated `GET /system/identity-providers` list used by the login page remains public through the existing GET-only bypass (never gated). The two OIDC probe initiators (`POST /identity-providers/test`, `POST /identity-providers/test-login`) also require `manage` (they cause outbound requests to a caller-supplied issuer); the OAuth test-login callback and its status poll are browser-reached and stay as they are. Root-tenant providers on the platform route stay platform-gated.
- No REST contract, request shape or response shape changes on either surface.

## State Management

Frontend impact is limited to the resource-type manifest mirror; no chat UI, store, hook or component changes. The manifest mirror must be updated in the same change or the mirror test fails. The chat surface continues to render whatever the assistant and the preview/approval mechanism produce — the richer catalogue changes content, not state shape. Agent Runtime conversational state, turn durability and the pending-approval store are untouched.

## Data Access Patterns

- Control Center remains the only database owner; Agent Runtime and Communication Hub gain no data access.
- Every new family query is tenant-scoped through the existing request-scoped scoping choke point; platform resource types are never declared as families, so platform requests are refused in band.
- Parent-scoped reads and writes resolve the parent inside the session tenant; a foreign or missing parent id 404s identically.
- Tenant-admin families are self-addressed: tenant settings, members and invitations load the tenant from the request context and never accept a tenant argument; identity-provider rows are addressed by the resolved tenant's `(tenant_id, scope)` slot.
- Writes run inside one transaction that also commits the applied marker, preserving exactly-once application on a replayed approval.
- Side effects are in-process to Control Center: OIDC registry reload for the affected slot (an invalid discovery document fails before commit), MCP session connection test plus passthrough/stored-credential validation, decision-model availability enable/disable through the vendor catalogue with its manual/vendor-cascaded reasons, and role/policy/member/invitation invalidation plus users and agent-type quota refusals.
- Read-only families issue read queries only; no write verb exists for them, so no code path can mutate them.

## SQLAlchemy / DB Impact

**Schema: no change. Migration: not required, and none will be added.**

- No ORM model is created, altered or removed; no column, constraint, index or enum changes; no table or data backfill.
- The new capabilities are expressed entirely as registry declarations, dispatch branches and typed field metadata over existing tables (`notification_channels`, `channel_properties`, `recipient_groups`, `group_channel_mappings`, `notification_logs`, `mcp_sessions`, `mcp_tools`, `agent_clients`, `agent_api_keys`, `roles`, `policy_statements`/`policy_actions`/`policy_resources`, `system_one_provider_configs`, `decision_model_availabilities`, `tenant_settings`, `tenant_user_memberships`, `tenant_invitations`, `identity_provider_configs`, plus read-only reads of dashboard aggregates and execution logs).
- The preset-role gap is a **data-adjacent runtime write performed by application startup code**, not a migration: `sweep_missing_tenant_default_roles` invokes the existing idempotent per-resource statement top-up for EVERY preset role on every startup (existing roles included), reporting `statements_topped_up`. This is deliberately chosen over a data migration because the top-up already exists, is idempotent, is manifest-derived, and re-running it is harmless; a migration would duplicate that logic and drift from the manifest.
- Deployment therefore needs no `alembic upgrade` step; verification is limited to confirming the database is already at head.

## Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `SystemTool` | class | Descriptor for one built-in tool; holds name, schema, endpoint, hub id, parity, category | `backend/app/services/agents/system_tool_registry.py` |
| `SystemToolRegistry` | class | Single source of truth for registration, lookup and every consumer derivation | `backend/app/services/agents/system_tool_registry.py` |
| `_MANAGEMENT_RESOURCES` | constant | Family table; a tuple of `_ManagementFamilySpec` records (28 families) — the single source of truth | `backend/app/services/agents/system_tool_registry.py` |
| `_ManagementFamilySpec` | class (new) | Frozen family spec: singular, plural, resource type, create/update/read action, verb subset, read-only flag, parent descriptor; validates verbs at import | `backend/app/services/agents/system_tool_registry.py` |
| `_ParentScope` | class (new) | Parent-scope descriptor: parent family name plus the argument names a child tool accepts to identify it (empty for the self-addressed tenant scope) | `backend/app/services/agents/system_tool_registry.py` |
| `_MANAGEMENT_VERBS` | constant (new) | The complete verb vocabulary (`create`, `update`, `list`, `get`, `revoke`); never `delete` | `backend/app/services/agents/system_tool_registry.py` |
| `_VERB_REGISTRATION_ORDER` | constant (new) | Canonical per-family verb order that keeps every deployed `mcp_hub_id` byte-stable | `backend/app/services/agents/system_tool_registry.py` |
| `_MANAGEMENT_VERB_BUILDERS` | constant (new) | verb → tool-builder map; registration raises on an unknown verb | `backend/app/services/agents/system_tool_registry.py` |
| `_PARENT_SCOPED_MANAGEMENT_RESOURCES` | constant (new) | The five parent-scoped families (derived) | `backend/app/services/agents/system_tool_registry.py` |
| `_apply_read_schemas` | function (new) | Adds parent references, `filters` and `read_only_fields` to a family's list/get tools | `backend/app/services/agents/system_tool_registry.py` |
| `_register_management_tools` | function | Registers the declared verb subset per family instead of a fixed four | `backend/app/services/agents/system_tool_registry.py` |
| `_next_management_uuid` | function | Allocates the next stable management tool UUID, skipping reserved meta ids | `backend/app/services/agents/system_tool_registry.py` |
| `_RESERVED_META_UUID_INTS` | constant | Meta-tool UUID block that family allocation must never occupy | `backend/app/services/agents/system_tool_registry.py` |
| `_READ_ONLY_MANAGEMENT_RESOURCES` | constant (new) | Families that may register list/get only | `backend/app/services/agents/system_tool_registry.py` |
| `_READ_ONLY_VERBS` | constant (new) | Verb set (`list`, `get`) permitted for observation families | `backend/app/services/agents/system_tool_registry.py` |
| `_REVOKE_VERB` | constant (new) | The non-destructive state verb prefix; never a delete | `backend/app/services/agents/system_tool_registry.py` |
| `_MANAGEMENT_DATA_FIELDS` | constant | Per-family typed field declarations (28 entries): `fields` for create/update, plus optional `filters` / `read_only_fields` for list/get, `required_create` / `required_update`, `merge` / `merge_note`, `update_note`, `note` | `backend/app/services/agents/system_tool_registry.py` |
| `_apply_typed_management_schemas` | function | Mutates create/update tools in place with typed fields and rewritten descriptions | `backend/app/services/agents/system_tool_registry.py` |
| `_MANIFEST_ACTIONS` | constant (new) | Union of every action declared in `ResourceTypeManifest` — the enum source for policy-statement `actions` and the writable action set | `backend/app/services/agents/system_tool_registry.py` |
| `_META_MANAGEMENT_TOOL_NAMES` | constant | Constant always-loaded meta tool set | `backend/app/services/agents/system_tool_registry.py` |
| `get_parity_map` | method | `{bare tool name → (resource_type, action)}` for management tools | `backend/app/services/agents/system_tool_registry.py` |
| `get_management_tool_names` | method | Bare names of all registered management tools | `backend/app/services/agents/system_tool_registry.py` |
| `get_cc_mcp_hub_entries` | method | Per-tenant `cc` entity row payloads derived from the registry | `backend/app/services/agents/system_tool_registry.py` |
| `get_meta_tool_names` | method | Bare names of the constant meta tools | `backend/app/services/agents/system_tool_registry.py` |
| `canonical_name` | property | Category-aware `cc____<bare>` / `system____<bare>` name | `backend/app/services/agents/system_tool_registry.py` |
| `execute_management_tool` | endpoint | Per-tool dispatch entry point; re-authorizes parity then dispatches | `backend/app/api/v1/internal/management_tools.py` |
| `invoke_management_tool_meta` | endpoint | Meta dispatch wrapper; re-authorizes the wrapped tool's parity per call | `backend/app/api/v1/internal/management_tools.py` |
| `list_management_tools_meta` | endpoint | Cheap catalogue; gains the keyword filter | `backend/app/api/v1/internal/management_tools.py` |
| `_filter_management_catalogue` | function (new) | Keyword filter for the catalogue: every token must match the tool name, description, family or permission string | `backend/app/api/v1/internal/management_tools.py` |
| `_tool_family` | function (new) | Derives the resource family a management tool name belongs to (catalogue display/filter) | `backend/app/api/v1/internal/management_tools.py` |
| `get_management_tool_schema_meta` | endpoint | Returns one tool's full schema on demand | `backend/app/api/v1/internal/management_tools.py` |
| `resolve_management_session` | endpoint | Derives tenant from the OIDC claim and returns the permitted tool set | `backend/app/api/v1/internal/management_tools.py` |
| `_dispatch` | function | Routes by verb; gains revoke and parent-scope handling | `backend/app/api/v1/internal/management_tools.py` |
| `_is_write_tool` | function | Classifies a dispatch as write vs read; must include revoke | `backend/app/api/v1/internal/management_tools.py` |
| `_prepare_applied_marker` | function | Builds the pending applied marker for a paused-turn write | `backend/app/api/v1/internal/management_tools.py` |
| `_commit_with_applied_marker` | function | Commits the write and its applied marker in one transaction | `backend/app/api/v1/internal/management_tools.py` |
| `compute_effect_key` | function | Stable per-call dedupe key for an identical retried write | `backend/app/api/v1/internal/management_tools.py` |
| `_canonical_resource` | function | Maps a singular resource name to its plural dispatch key | `backend/app/api/v1/internal/management_tools.py` |
| `_SINGULAR_TO_PLURAL` | constant | Singular → plural dispatch key map; gains eighteen entries | `backend/app/api/v1/internal/management_tools.py` |
| `_MODELS` | constant | Resource key → (model name, name field); gains eighteen entries | `backend/app/api/v1/internal/management_tools.py` |
| `_SERIALIZERS` | constant | Resource key → serializer; gains eighteen entries | `backend/app/api/v1/internal/management_tools.py` |
| `_import_model` | function | Imports the ORM model for a resource key; gains eighteen branches | `backend/app/api/v1/internal/management_tools.py` |
| `_eager_load_options` | function | Relationship eager-loads the detail serializers need | `backend/app/api/v1/internal/management_tools.py` |
| `_ALLOWED_CREATE_FIELDS` | constant | Per-family allowed create keys; unknown keys rejected | `backend/app/api/v1/internal/management_tools.py` |
| `_ALLOWED_UPDATE_FIELDS` | constant | Per-family allowed update keys; unknown keys rejected | `backend/app/api/v1/internal/management_tools.py` |
| `_assert_dispatchable_tool` | function (new) | Rejects an unknown verb/resource BEFORE any permission evaluation (fail closed) | `backend/app/api/v1/internal/management_tools.py` |
| `_KNOWN_MANAGEMENT_PLURALS` / `_READ_ONLY_FAMILY_PLURALS` / `_NEW_FAMILY_PLURALS` | constant (new) | Dispatch metadata DERIVED from the registry family table (no second family list) | `backend/app/api/v1/internal/management_tools.py` |
| `_FAMILY_SPECS` | constant (new) | singular → registry `_ManagementFamilySpec` (parent scope, verb subset, read-only flag) | `backend/app/api/v1/internal/management_tools.py` |
| `_scoped_select` | function (new) | Tenant-scoped SELECT; session rows are constrained through their server | `backend/app/api/v1/internal/management_tools.py` |
| `_guard_tenant_manager` | function (new) | Mirrors REST's manager-membership requirement for member/invitation writes (root exemption) | `backend/app/api/v1/internal/management_tools.py` |
| `_resolve_parent_row_id` | function (new) | Resolves a parent family record (id or exact name) inside the tenant | `backend/app/api/v1/internal/management_tools.py` |
| `_resolve_parent_reference` | function (new) | Resolves a child family's parent reference (top-level arg or `data`) before any write | `backend/app/api/v1/internal/management_tools.py` |
| `_parent_filter_criteria` | function (new) | Applies a supplied parent reference to a read (sessions/availability/policies) | `backend/app/api/v1/internal/management_tools.py` |
| `_apply_family_list_filters` | function (new) | Family list filters (status/channel/group/date, model name, email, role) | `backend/app/api/v1/internal/management_tools.py` |
| `_post_process_records` | function (new) | Batched read enrichment (role assignment counts, provider model counts, effective availability) | `backend/app/api/v1/internal/management_tools.py` |
| `_is_permitted` | function (new) | Best-effort per-child `(resource_type, action)` probe used by the system-configuration child indicators | `backend/app/api/v1/internal/management_tools.py` |
| `_list_order_column` | function (new) | Per-family ordering column for list reads (name, created_at or key) | `backend/app/api/v1/internal/management_tools.py` |
| `_TENANT_SCOPE_VIA_PARENT` | constant (new) | Families whose rows carry no direct `tenant_id` and are scoped through their parent (MCP sessions) | `backend/app/api/v1/internal/management_tools.py` |
| `_SPECIAL_READ_HANDLERS` | constant (new) | Aggregate/observation reads: system configuration, dashboard metrics, execution history | `backend/app/api/v1/internal/management_tools.py` |
| `_SPECIAL_UPDATE_HANDLERS` | constant (new) | Aggregate updates: system configuration (per child), tenant setting (upsert by key) | `backend/app/api/v1/internal/management_tools.py` |
| `_system_configuration_payload` | function (new) | Aggregate read of the three model children + read-only TTL child with per-child permission indicators | `backend/app/api/v1/internal/management_tools.py` |
| `_handle_system_configuration` / `_update_system_configuration` | function (new) | Aggregate read / per-child update (model children only; TTL refused) | `backend/app/api/v1/internal/management_tools.py` |
| `_handle_dashboard_metrics` | function (new) | Read-only indicator aggregate including per-card denied outcomes | `backend/app/api/v1/internal/management_tools.py` |
| `_handle_execution_history` | function (new) | Read-only execution/session history query (status/agent/session/date) | `backend/app/api/v1/internal/management_tools.py` |
| `_update_tenant_setting` | function (new) | Single-row key/value upsert (no create) including the conversation-turn TTL key | `backend/app/api/v1/internal/management_tools.py` |
| `_create_new_family` | function (new) | Per-family create builders (resolve-before-write, credential encryption, catalogue seeding, OIDC discovery) | `backend/app/api/v1/internal/management_tools.py` |
| `_validate_channel_name` | function (new) | Enforces the REST channel-name pattern (lowercase letters, digits, hyphens) | `backend/app/api/v1/internal/management_tools.py` |
| `_validate_channel_properties` | function (new) | Validates NON-sensitive `{key, value}` channel properties; rejects secret properties (UI-only) and keeps omitted values unchanged on update | `backend/app/api/v1/internal/management_tools.py` |
| `_resolve_channel_additions` | function (new) | Resolves a recipient group's additive channel assignments (id-or-name) before any write | `backend/app/api/v1/internal/management_tools.py` |
| `_resolve_channel_row` | function (new) | Resolves a notification-channel reference (id or exact name) inside the tenant | `backend/app/api/v1/internal/management_tools.py` |
| `_add_policy_statements` | function (new) | Validates and appends policy statements to a role (additive; no removal) | `backend/app/api/v1/internal/management_tools.py` |
| `_available_model_options` / `_require_enabled_model_id` | function (new) | Enabled-model catalogue for the tenant and its validated use by the system-configuration child writes | `backend/app/api/v1/internal/management_tools.py` |
| `_system_one_http_error` | function (new) | Maps decision-provider service errors onto the structured error/status shape | `backend/app/api/v1/internal/management_tools.py` |
| `_identity_provider_update_payload` | function (new) | Validates the IdP update fields and omits an absent client credential (omit-preserves) | `backend/app/api/v1/internal/management_tools.py` |
| `_apply_new_family_update` | function (new) | Per-family update branches (incl. IdP reload, catalogue availability, member guards) | `backend/app/api/v1/internal/management_tools.py` |
| `_resolve_update_row` | function (new) | Tenant-scoped update addressing (id, or parent+model name, or display name) | `backend/app/api/v1/internal/management_tools.py` |
| `_revoke_resource` | function (new) | Idempotent revoke dispatcher: resolves the row, runs the family's state transition, commits through the applied marker, never deletes | `backend/app/api/v1/internal/management_tools.py` |
| `_REVOKE_HANDLERS` | constant (new) | Resource key → revoke implementation for exactly the three revoking surfaces (API key, agent client, invitation) | `backend/app/api/v1/internal/management_tools.py` |
| `_declared_data_fields` | function (new) | Derives the allowed create/update field sets from the registry's typed declarations | `backend/app/api/v1/internal/management_tools.py` |
| `_validate_policy_statement` / `_create_policy_statement` | function (new) | Manifest-validated statement authoring (module/effect/actions/resources) | `backend/app/api/v1/internal/management_tools.py` |
| `_reload_identity_provider_registry` | function (new) | Hot-reloads the OIDC registry for the affected slot after an IdP write | `backend/app/api/v1/internal/management_tools.py` |
| `_attach_new_family_result_extras` | function (new) | Adds the credential-delivery statement / connection-test result to a write result | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_notification_channel` | function (new) | Channel serialization with property KEYS + configured indicators, no values | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_notification_recipient_group` | function (new) | Group serialization with channel count and per-channel recipients indicator | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_notification_log` | function (new) | Delivery-log serialization (status, timing, relation, error) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_mcp_session` | function (new) | Session serialization with token state + `has_credentials`, no credentials | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_mcp_tool` | function (new) | Tool-discovery serialization (name, original name, description, active) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_agent_client` | function (new) | Client serialization with origins, rate limits, last used, key prefix only | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_agent_api_key` | function (new) | Key serialization with binding, status, expiry — never the key or hash | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_user_role` | function (new) | Role serialization with policy statements and assignment counts | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_permission_policy` | function (new) | Policy statement serialization (role, module, effect, actions, resources) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_execution_history` | function (new) | Execution/session history record (status, timing, agent, failure) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_decision_model_provider` | function (new) | Provider serialization with enabled flag, model count and `has_api_key` | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_decision_model_availability` | function (new) | Availability serialization with disabled state/reason and effective cascade | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_tenant_setting` | function (new) | Tenant setting key/value serialization | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_tenant_member` | function (new) | Membership serialization (role, status, root flag, user identity) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_tenant_invitation` | function (new) | Invitation serialization (email, role, status, expiry; token withheld) | `backend/app/api/v1/internal/management_tools.py` |
| `_serialize_tenant_identity_provider` | function (new) | Provider config serialization with `has_client_secret`, never the secret | `backend/app/api/v1/internal/management_tools.py` |
| `PayloadValidator` | class | Unknown-field rejection, enum/bool coercion, tenant-scoped id-or-name resolution | `backend/app/services/agents/management_payload.py` |
| `ManagementValidationError` | class | Accumulates structured validation problems | `backend/app/services/agents/management_payload.py` |
| `ReferenceNotFoundError` | class | Signals an unknown referenced entity (rendered as 404) | `backend/app/services/agents/management_payload.py` |
| `structured_error` | function | Builds the `field` / `problem` / `remedy` error unit | `backend/app/services/agents/management_payload.py` |
| `is_uuid_shaped` | function | Detects whether a raw value is UUID-shaped (parent reference detection) | `backend/app/services/agents/management_payload.py` |
| `reject_unknown` | method | Rejects undeclared `data` keys, naming the accepted set | `backend/app/services/agents/management_payload.py` |
| `resolve_fk` | method | Resolves a single id-or-name reference inside the tenant | `backend/app/services/agents/management_payload.py` |
| `resolve_fk_list` | method | Resolves a list of id-or-name references inside the tenant | `backend/app/services/agents/management_payload.py` |
| `coerce_enum` | method | Coerces to an enum member with valid values in the error | `backend/app/services/agents/management_payload.py` |
| `coerce_bool` | method | Coerces a boolean with a structured error | `backend/app/services/agents/management_payload.py` |
| `AssistantSeeder` | class | Idempotently seeds the assistant agent type, skill, `cc` entity rows and bindings | `backend/app/services/agents/assistant_seeder.py` |
| `_seed_skill` | method | Creates or refreshes the management skill; owns the instruction digest compare | `backend/app/services/agents/assistant_seeder.py` |
| `ASSISTANT_SYSTEM_INSTRUCTION` | constant | Assistant system instruction text; widened remit and credential statement | `backend/app/services/agents/assistant_seeder.py` |
| `MANAGEMENT_SKILL_INSTRUCTIONS` | constant | Management skill instruction text and digest-compare source | `backend/app/services/agents/assistant_seeder.py` |
| `ASSISTANT_GUARDRAIL_MAX_ITERATIONS` | constant | Seeded assistant iteration budget (unchanged) | `backend/app/services/agents/assistant_seeder.py` |
| `MANAGEMENT_SKILL_DESCRIPTION` / `ASSISTANT_AGENT_TYPE_DESCRIPTION` | constant (new) | Canonical user-visible descriptions, converged on every seeder run when the remit widens | `backend/app/services/agents/assistant_seeder.py` |
| `MANAGEMENT_SKILL_NAME` | constant | Stable skill name (`control-center-management`) | `backend/app/services/agents/assistant_seeder.py` |
| `_ensure_skill_bindings` | method | Binds every registry management/meta tool to the skill (missing only) | `backend/app/services/agents/assistant_seeder.py` |
| `_ensure_management_tool_rows` | method | Upserts per-tenant `cc` MCP tool mirror rows | `backend/app/services/agents/assistant_seeder.py` |
| `_seed_agent_type` | method | Creates/refreshes the per-tenant assistant agent type | `backend/app/services/agents/assistant_seeder.py` |
| `_KNOWLEDGE_ENTRIES` | constant | Platform-rule corpus searched by the assistant | `backend/app/services/agents/assistant_knowledge.py` |
| `search_knowledge` | function | Keyword search over the platform knowledge corpus | `backend/app/services/agents/assistant_knowledge.py` |
| `get_entry_count` | function | Returns the corpus size (meta-tool and test invariant) | `backend/app/services/agents/assistant_knowledge.py` |
| `ResourceTypeManifest` | constant | Declared resource types and their allowed actions | `backend/app/core/resource_types.py` |
| `MODULE_GROUPS` | constant | Module groups and their submodule membership | `backend/app/core/resource_types.py` |
| `RT_AGENT_CLIENTS` | constant (new) | `agent::clients` (`read` / `manage`) | `backend/app/core/resource_types.py` |
| `RT_TENANT_IDENTITY_PROVIDERS` | constant (new) | `tenant::identity_providers` (`read` / `manage`) | `backend/app/core/resource_types.py` |
| `RT_API_KEYS` | constant | `agent::api_keys`; gates every API-key route including reads | `backend/app/core/resource_types.py` |
| `RT_SYSTEM_CONFIG` | constant | `system::system_config`; declared and granted but consulted by no route (flagged gap) | `backend/app/core/resource_types.py` |
| `RT_SYSTEM_OBSERVABILITY` | constant | Entry parity for dashboard indicators | `backend/app/core/resource_types.py` |
| `RT_AGENT_TRAILS` | constant | Read gate for execution and session history | `backend/app/core/resource_types.py` |
| `RT_TENANT_SETTINGS` | constant | Tenant settings read/manage and conversation-turn TTL | `backend/app/core/resource_types.py` |
| `RT_TENANT_MEMBERS` | constant | Tenant members and invitations | `backend/app/core/resource_types.py` |
| `RESOURCE_TYPE_MANIFEST` | constant | Frontend mirror of the resource type manifest | `frontend/src/constants/resourceTypes.ts` |
| `MODULE_GROUPS` | constant | Frontend mirror of module groups | `frontend/src/constants/resourceTypes.ts` |
| `RESOURCE_TYPE_OPTIONS` | constant | Flattened options derived from the frontend manifest | `frontend/src/constants/resourceTypes.ts` |
| `DEFAULT_TENANT_ROLE_PRESETS` | constant | The four default tenant role presets | `backend/app/services/tenancy/default_tenant_roles.py` |
| `_full_tenant_permissions` | function | Manifest-derived full permission set for the tenant system-admin preset | `backend/app/services/tenancy/default_tenant_roles.py` |
| `sweep_missing_tenant_default_roles` | function | Startup sweep; tops up every preset role (existing roles included) and reports `statements_topped_up` | `backend/app/services/tenancy/default_tenant_roles.py` |
| `_ensure_preset_role` | function | Creates a preset role if missing and tops up missing per-resource statements (idempotent); thin wrapper over `_top_up_preset_role` | `backend/app/services/tenancy/default_tenant_roles.py` |
| `_top_up_preset_role` | function (new) | Ensures the preset role and adds only missing per-resource statements; returns `(role, statements_added)` | `backend/app/services/tenancy/default_tenant_roles.py` |
| `validate_presets_against_manifest` | function | Fails loudly when a preset leaves the manifest | `backend/app/services/tenancy/default_tenant_roles.py` |
| `seed_default_tenant_roles` | function | Seeds the four default roles for one tenant | `backend/app/services/tenancy/default_tenant_roles.py` |
| `require_permission` | function | REST dependency factory enforcing a `(resource_type, action)` pair | `backend/app/api/deps.py` |
| `authorize_identity` | function | Identity-scoped permission evaluation used by internal dispatch | `backend/app/api/deps.py` |
| `_PERMISSION` | constant | Agent-client router READ dependency (`agent::clients` `read`) for list/get | `backend/app/api/v1/agent_clients.py` |
| `_MANAGE_PERMISSION` | constant (new) | Agent-client router WRITE dependency (`agent::clients` `manage`) for create/update/status/rotate/delete | `backend/app/api/v1/agent_clients.py` |
| `_ADMIN_PERMISSION` | constant | API-key router permission dependency (`agent::api_keys` `manage`) | `backend/app/api/v1/api_keys.py` |
| `get_identity_provider` | endpoint | Authenticated get-by-scope; requires `tenant::identity_providers` `read` | `backend/app/api/v1/system_config.py` |
| `_IDP_READ` / `_IDP_MANAGE` | constant (new) | IdP route permission dependencies (`tenant::identity_providers` `read` / `manage`) | `backend/app/api/v1/system_config.py` |
| `_require_authenticated` | function (new) | Dependency form of `_require_auth`, declared BEFORE the permission dependency so an unauthenticated call is a clean 401 | `backend/app/api/v1/system_config.py` |
| `test_oidc_connection` / `initiate_test_login` | endpoint | IdP connection-test probe initiators; require `tenant::identity_providers` `manage` (they persist nothing, but perform outbound requests) | `backend/app/api/v1/system_config.py` |
| `list_identity_providers` | endpoint | PUBLIC login-page discovery probe — deliberately ungated (method-aware bypass); response stays masked | `backend/app/api/v1/system_config.py` |
| `create_identity_provider` | endpoint | Provider create; gains `tenant::identity_providers` `manage` | `backend/app/api/v1/system_config.py` |
| `update_identity_provider` | endpoint | Provider update; gains `manage` | `backend/app/api/v1/system_config.py` |
| `toggle_identity_provider` | endpoint | Provider enable/disable; gains `manage` | `backend/app/api/v1/system_config.py` |
| `_reload_registry` | function | Hot-reloads the OIDC provider registry for one scope after a write | `backend/app/api/v1/system_config.py` |
| `_resolved_tenant_id` | function | Resolves the request's tenant for provider slot addressing | `backend/app/api/v1/system_config.py` |
| `BYPASS_GET_PATHS` | constant | Method-aware public GET bypass for login-page probes | `backend/app/middleware/tenant_resolution.py` |
| `_is_bypassed` | function | Method-aware bypass predicate used by tenant resolution | `backend/app/middleware/tenant_resolution.py` |
| `test_mcp_session_connection` | function | Connection test performed on session create/update | `backend/app/services/mcp_session_test.py` |
| `_resolve_session_credential_requirement` | function | Validates passthrough vs stored-credential requirement | `backend/app/api/v1/mcp_hub.py` |
| `_clear_other_defaults` | function | Enforces at-most-one default session per server | `backend/app/api/v1/mcp_hub.py` |
| `DecisionModelCatalogueService` | class | Vendor catalogue enable/disable and enabled-model listing | `backend/app/services/system_one/decision_model_availability_service.py` |
| `DashboardMetricsService` | class | Dashboard indicator aggregation with per-card permission flags | `backend/app/services/dashboard_metrics_service.py` |
| `get_tenant_quota_service` | function | Returns the quota service used by invitation/member writes | `backend/app/services/tenancy/quota_service.py` |
| `ensure_users` | method | Enforces the users quota, returning the structured tier/limit/usage refusal | `backend/app/services/tenancy/quota_service.py` |
| `AgentRuntimeExecutor` | class | Executes agent turns and the assistant meta-tool loop | `backend/app/services/agents/runtime_executor.py` |
| `_HUMAN_INTERVENE_TOOL_DEF` | constant | Always-bound approval tool definition in the constant meta set | `backend/app/services/agents/runtime_executor.py` |
| `ConversationTurnPause` | class | Durable paused-turn handle produced on a `human_intervene` pause | `backend/app/services/agents/runtime_executor.py` |
| `NotificationChannel` | model | Notification channel row (no secret column; secrets live as properties) | `backend/app/db/models/notifications.py` |
| `RecipientGroup` | model | Recipient group row | `backend/app/db/models/notifications.py` |
| `NotificationLog` | model | Immutable delivery record (read-only observation) | `backend/app/db/models/notifications.py` |
| `McpSession` | model | Named session row under a server (auth type, binding, re-auth state) | `backend/app/db/models/mcp_hub.py` |
| `McpTool` | model | Synced tool row (read-only discovery) | `backend/app/db/models/mcp_hub.py` |
| `AgentClient` | model | Third-party client grant (origins, rate limits, status) | `backend/app/db/models/agent_client.py` |
| `AgentApiKey` | model | Hashed agent API key bound to an identity and role | `backend/app/db/models/agent_api_key.py` |
| `Role` | model | Permission role carrying policy statements | `backend/app/db/models/identity.py` |
| `PolicyStatement` | model | One allow statement per resource type (parent: role) | `backend/app/db/models/policy_statement.py` |
| `SystemOneProviderConfig` | model | Decision model provider configuration (encrypted credential) | `backend/app/db/models/system_one_provider_config.py` |
| `DecisionModelAvailability` | model | Per-model enablement row with manual/vendor-cascaded reasons | `backend/app/db/models/decision_model_availability.py` |
| `TenantSetting` | model | Per-tenant key/value setting row (single-row family) | `backend/app/db/models/tenant_setting.py` |
| `TenantUserMembership` | model | Tenant membership row (role and status changes only) | `backend/app/db/models/tenant_membership.py` |
| `TenantInvitation` | model | Invitation row with hashed token and tenant role | `backend/app/db/models/tenant_invitation.py` |
| `IdentityProviderConfig` | model | Tenant identity-provider slot configuration (encrypted client secret) | `backend/app/db/models/identity_provider_config.py` |
| `ExecutionLogEntry` | model | Per-session execution log entries (UI log view; not read by the history family) | `backend/app/db/models/session_logs.py` |
| `AgentJob` | model | Execution/session record (status, timing, agent, failure) read by the `execution_history` family | `backend/app/db/models/agents.py` |

## Testing Notes

- **Registry / unit:** extend `backend/tests/unit/test_management_mcp_tools.py` (spec shape, verb subsets, read-only families, revoke, parent declarations, id stability) and `backend/tests/unit/test_management_tool_permission_parity.py` (expected parity entry count and per-family pairs).
- **Manifest:** extend `backend/tests/unit/test_resource_type_manifest.py` and `backend/tests/integration/test_namespace_permission_evaluation.py` for the new counts and both submodules.
- **Dispatch / validation:** extend `backend/tests/integration/test_management_toolset_end_to_end.py` (read-only 404 fail-closed, revoked-between-list-and-write refusal, unknown verb/resource) and `test_management_tool_full_field_parity.py` (per-family lifecycle, parent scoping, aggregate reads, quota refusal), plus `backend/tests/unit/test_management_payload_validator.py` (parent resolution, field guards) and `backend/tests/unit/test_management_tool_idempotency.py` / `test_management_tool_applied_marker.py` (revoke exactly-once).
- **Credential boundary:** `backend/tests/unit/test_management_tool_credential_boundary.py` (new) asserts across the six credential-bearing families that no result carries a secret/hash/ciphertext and that omission on update preserves the stored value.
- **Preset top-up:** extend `backend/tests/test_default_tenant_roles.py` for "existing role gains the two statements; second run is a no-op".
- **Seeder / knowledge:** extend `backend/tests/unit/test_assistant_seeder.py` (digest refresh, binding growth) and `test_assistant_knowledge.py` (new entries searchable).
- **Identity-provider and agent-client routes:** extend `backend/tests/test_system_config_api.py` (public probe ungated, authenticated `read`/`manage` gates) and `backend/tests/test_agent_client.py` (read vs manage split); `backend/tests/api/v1/test_api_keys_api.py` and `backend/tests/integration/test_notification_api.py` cover the parity sources those families mirror.
- **Frontend:** update `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` counts and add assertions for the two new submodules.
- **E2E:** `e2e/tests/control-center-assistant-tool-coverage.spec.ts` (new) carries the mocked preview→approve journey and the real-backend MCP suite (inventory breadth, read-only observation answers, idempotent channel write, API-key credential boundary and exactly-once revoke, in-band refusals, fail-closed role-less member); `e2e/tests/control-center-chatbot.real-backend.spec.ts` is extended to assert the wider catalogue.

## Rollout and Backfill Notes

1. Ship as a code-only change; no Alembic revision, no `alembic upgrade` step. Verify the database is already at head before testing (`alembic current`).
2. Restart Control Center. The preset sweep now tops up existing preset roles, so tenants whose system-admin role predates this change receive the two new statements on the first restart. Until that restart, existing tenant system-admins are refused on the two adopted REST routes; `*::*` holders are unaffected.
3. The assistant seeder re-runs on the same startup: per-tenant `cc` tool mirror rows and skill bindings are added for the new families, and the instruction digest refreshes existing rows.
4. Read-only observation families, notification channels/groups, MCP sessions, roles/policies, decision providers, tenant settings/members/invitations already have stored data; no backfill is needed because the families read existing tables.
5. Rollback is a code revert: the added registry rows, bindings and mirror rows are inert without the code, and the two extra policy statements grant access only to surfaces the routes still guard. No data cleanup is required.
6. Re-running the startup sweep is safe at any time; the per-resource top-up skips statements that already exist.
