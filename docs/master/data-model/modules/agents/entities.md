# Agent Management — Entities

[← Data model overview](../../overview.md)

Core agent entities: agent types, roles, identities, plans, sessions, outputs and
their relationships. Adjacent entity groups have their own pages:

| Page | Entities |
|---|---|
| **[Runtime control & guardrails](runtime-control.md)** | Model guardrails, evaluations, usage posture, runtime control, termination and recursion checks |
| **[Software 3.0 scripting](scripting.md)** | Script registry, versions, optimized plans, verification/fallback/repair evidence, LLM mock recordings, command prompts |

Third-party `AgentClient` grants stay on this page (they are a small, tightly
coupled group bound to `AgentType`).


[← Data model overview](../../overview.md)

```mermaid
erDiagram
    ModelConfig {
        uuid id
        uuid tenant_id "mandatory; display_name unique per tenant"
        string name
        enum provider_type "12 providers (OpenAI-compatible + native API); new values are release-led"
        string api_endpoint
        string api_key_encrypted
        json enabled_models
        boolean is_active
        datetime created_at
        datetime updated_at
    }
    AgentRole {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        string slug
        string description
        datetime created_at
        datetime updated_at
    }
    AgentRoleAllowedType {
        uuid id
        uuid agent_role_id
        uuid allowed_agent_type_id
        datetime created_at
    }
    AgentRoleIdentity {
        uuid role_id
        uuid identity_id
        datetime assigned_at
        uuid assigned_by
        datetime created_at
    }
    AgentRoleSOP {
        uuid role_id
        uuid sop_id
    }
    AgentRoleSkill {
        uuid role_id
        uuid skill_id
    }
    AgentRoleMcpSession {
        uuid role_id
        uuid mcp_session_id
        uuid server_id
        datetime assigned_at
        uuid assigned_by
    }
    AgentIdentity {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        string slug
        string display_name
        enum identity_kind "provider_backed | built_in (kind discriminator; never null)"
        enum identity_type "provider-backed only; principal flavour, not the kind"
        string auth_provider "provider-backed only"
        string realm_name "provider-backed only"
        string access_token_encrypted "provider-backed only; protected envelope"
        string refresh_token_encrypted "provider-backed only; protected envelope"
        string encrypted_refresh_token "provider-backed only; protected envelope"
        datetime token_expiry "provider-backed only"
        datetime last_token_refresh_at "provider-backed only"
        datetime refresh_token_expires_at "provider-backed only; drives expiring (≤7d) vs expired"
        enum last_token_refresh_outcome "success | failure (provider-backed only, nullable)"
        enum token_health_state "healthy | expiring | expired | unknown (provider-backed only, nullable)"
        enum status "active | suspended | deprovisioned (both kinds)"
        enum token_status "provider-backed only; empty for built_in"
        datetime created_at
        datetime updated_at
    }
    TokenHealthCheck {
        uuid id
        uuid tenant_id
        uuid agent_type_id
        enum target_kind "agent_identity | mcp_session"
        enum health_state "healthy | expiring | expired | unknown"
        enum check_outcome "passed | blocked"
    }
    AgentType {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        string slug
        string display_name
        string description
        uuid identity_id "same tenant; either identity kind, re-pointable"
        uuid role_id "same tenant"
        string model_id
        string system_instruction
        enum input_type "none | text | typed | conversation"
        string input_description "required when input_type = text"
        uuid input_data_type_id "optional input contract; same tenant"
        json input_schema "legacy free-text input definition; readable, never written"
        enum result_type "declared: typed | text selectable; auto | markdown | json legacy, normalised on read to text"
        uuid output_data_type_id "required when result_type = typed; null otherwise"
        json output_schema "legacy free-text output definition; readable, never written"
        boolean is_active
        boolean is_system "system-provided agent type (e.g. Control Center Assistant); protected from user edit/delete"
        datetime created_at
        datetime updated_at
    }
    AgentTypeSopBinding {
        uuid id
        uuid agent_type_id
        uuid sop_id
        int order
        datetime created_at
    }
    AgentTypeSkillBinding {
        uuid id
        uuid agent_type_id
        uuid skill_id
        int order
        datetime created_at
    }
    AgentSession {
        uuid id
        uuid tenant_id "execution tenant; result queries are tenant-scoped"
        uuid agent_type_id
        uuid triggered_by_user_id
        uuid parent_job_id "delegation hand-off source"
        uuid output_id "optional; convenience link to the typed output"
        json input_data
        enum status "queued | running | waiting_for_human | completed | failed | terminated"
        datetime started_at
        datetime completed_at
        json output_data "result payload of the envelope"
        enum result_type "declared result type recorded at execution time; null on pre-change rows"
        enum result_validation_status "not_applicable | valid | validation_error; null on pre-change rows"
        json conversation_history
        string error_message
        datetime created_at
    }
    InterveneRequest {
        uuid id
        uuid agent_session_id "nullable; NULL for conversation-scoped requests"
        uuid conversation_session_id
        enum intervention_type "approval | choice | text"
        enum status "pending | responded | cancelled | expired"
    }
    InterveneResponse {
        uuid id
        uuid request_id
        uuid operator_user_id
        datetime responded_at
    }
    AgentA2ASessionLink {
        uuid id
        string requester_instance_id
        string receiver_instance_id
        string session_link_id
        boolean receiver_is_dynamic
        enum status
        datetime created_at
        datetime disconnected_at
    }
    AgentData {
        uuid id
        uuid tenant_id "mandatory; get_data matches the calling tenant only"
        uuid agent_type_id
        uuid session_id
        string data_name
        json data_value
        enum data_type
        boolean is_active
        datetime timestamp
    }
    AgentOutput {
        uuid id
        uuid tenant_id "mandatory; get_output/query_result match the calling tenant only"
        uuid data_type_id
        uuid agent_type_id
        uuid execution_session_id
        json field_values "values keyed by field name per the data type schema"
        enum result_type "typed; backfilled on pre-change rows"
        enum validation_status "valid | validation_error"
        string raw_output "unstructured fallback when validation fails"
        datetime created_at
    }
    AgentDataType {
        uuid id
        uuid tenant_id "mandatory; no platform-shared types"
        string name "unique per tenant"
        string slug "unique per tenant; runtime identifier for query_result"
        string description
        json schema "canonical definition; one level of child reference, list on any field"
        int schema_version "definition dialect marker (backfilled-from-fields vs authored)"
        boolean is_guided_representable "false when the guided editor cannot display the full definition"
        json fields "guided projection regenerated from schema on every save; legacy rows carry only this"
        datetime created_at
        datetime updated_at
    }
    AgentDataTypeChildReference {
        uuid id
        uuid tenant_id "must equal the parent's and the child's tenant"
        uuid parent_data_type_id
        uuid child_data_type_id
        string field_name "field on the parent that carries the reference"
        boolean is_list "single value or list of child records"
        datetime created_at
    }
    McpServer {
        uuid id
        string name
        string slug
    }
    McpSession {
        uuid id
        uuid server_id
        string name
        json identity_binding
    }
    Sop {
        uuid id
        string name
    }
    Skill {
        uuid id
        string name
    }
    Identity {
        uuid id
        string subject
    }
    ConversationSession {
        uuid id
        uuid agent_type_id
        enum status
    }

    AgentRole ||--o{ AgentRoleSOP : "grants access to"
    AgentRole ||--o{ AgentRoleSkill : "grants access to"
    AgentRole ||--o{ AgentRoleIdentity : "can be assumed by"
    AgentRole ||--o{ AgentRoleMcpSession : "provides MCP context via"
    AgentRole ||--o{ AgentRoleAllowedType : "allows"
    AgentIdentity ||--o{ AgentRoleIdentity : "can assume"
    AgentRoleIdentity }o--|| Identity : "assigned by"
    AgentRoleSOP }o--|| Sop : "references"
    AgentRoleSkill }o--|| Skill : "references"
    AgentRoleMcpSession }o--|| McpSession : "references"
    AgentRoleMcpSession }o--|| McpServer : "constrained by"
    McpSession }o--|| McpServer : "belongs to"
    AgentPlan {
        uuid id
        uuid agent_type_id
        json plan_steps
        json topology
        enum generation_status "pending | success | failed (outcome of one attempt)"
        string generation_error "failure reason; the last successful plan is preserved"
        string agent_config_hash
        boolean fully_scripted "base-plan mark: single-script zero-LLM workflow candidate"
        datetime generated_at
        datetime created_at
        datetime updated_at
    }

    AgentInstanceCertificate {
        uuid id
        uuid agent_type_id
        string instance_id
        enum status "active | expired | revoked"
    }
    TokenRefreshLog {
        uuid id
        uuid agent_identity_id "nullable; one of identity/session per row"
        enum outcome
    }

    AgentType }o--|| AgentRole : "governed by"
    AgentType }o--|| AgentIdentity : "authenticates as"
    AgentSession }o--|| AgentType : "executes"
    InterveneRequest }o--o| AgentSession : "originates from (null for conversation-scoped)"
    InterveneRequest }o--|| AgentType : "initiated by"
    InterveneRequest }o--|| ConversationSession : "surfaced in"
    InterveneRequest ||--o| InterveneResponse : "resolved by"
    InterveneResponse }o--|| Identity : "responded by"
    AgentType ||--o{ AgentRoleAllowedType : "listed as"
    AgentType ||--o{ AgentA2ASessionLink : "participates via runtime instances"
    AgentSession }o--o| Identity : "triggered by"
    AgentType ||--o| AgentPlan : "has current plan"
    AgentType ||--o{ AgentInstanceCertificate : "issues"
    AgentType ||--o{ AgentTypeSopBinding : "binds SOPs via"
    AgentType ||--o{ AgentTypeSkillBinding : "binds skills via"
    AgentTypeSopBinding }o--|| Sop : "references"
    AgentTypeSkillBinding }o--|| Skill : "references"
    AgentIdentity ||--o{ TokenRefreshLog : "logs"
    Tenant ||--o{ TokenHealthCheck : "scopes"
    AgentType ||--o{ TokenHealthCheck : "preflight before execution"
    AgentIdentity ||--o{ TokenHealthCheck : "preflighted as"
    AgentType ||--o{ AgentData : "saves named data"
    AgentSession ||--o{ AgentData : "contains saved records"
    AgentType ||--o{ AgentOutput : "produces final output"
    AgentSession ||--o| AgentOutput : "typed result stored in"
    AgentDataType ||--o{ AgentOutput : "defines schema for"
    AgentType }o--o| AgentDataType : "output contract defined by"
    AgentType }o--o| AgentDataType : "input contract defined by"
    AgentDataType ||--o{ AgentDataTypeChildReference : "is parent of (one level)"
    AgentDataType ||--o{ AgentDataTypeChildReference : "is referenced as child"
```

**Sources**: `backend/app/db/models/agents.py`, `backend/app/db/models/token_health.py`, `backend/app/db/models/agent_data.py`, `backend/app/db/models/agent_output.py`, `backend/app/db/models/agent_data_type.py`, `backend/app/db/models/agent_security.py`

> **Canonical homes:** `InterveneRequest`/`InterveneResponse` live in the Communication module; `TokenHealthCheck`/`AgentInstanceCertificate`/`TokenRefreshLog` in the Security module. They appear above as relationship context only.

**Tenant containment:** `ModelConfig`, `AgentRole`, `AgentIdentity`, `AgentType`, `AgentData`, `AgentOutput` and `AgentDataType` carry a **mandatory** tenant reference; names, slugs and display names are unique **per tenant only**. Bindings and role grants are same-tenant only; SOP and A2A delegation **by name** resolve by **(tenant, name)**, so a name collision never routes to the wrong tenant's agent. Data saves and typed output queries match the calling tenant only. An `AgentDataTypeChildReference` is tenant-owned and may only join a parent and a child from the **same** tenant; input and output data types assigned to an `AgentType` resolve in that agent type's tenant.

| Entity | Description |
|--------|-------------|
| **ModelConfig** | A named, reusable LLM provider backend configuration. Stores provider type, API endpoint, encrypted credentials, and the explicit list of enabled model IDs. The runtime resolves which config to use by matching a model ID against `enabled_models` on active configs. |
| **AgentRole** | A named permission set granting an agent access to specific SOPs and/or Skills. Controls which MCP tools are available at runtime and which identities may assume the role. |
| **AgentRoleAllowedType** | Explicit allow-list mapping between an agent role and target agent types permitted for delegation. Used for A2A policy preview and enforcement checks. |
| **AgentRoleIdentity** | Join table assigning an AgentIdentity to an AgentRole (an identity may only assume a role recorded here); tracks when and by whom. |
| **AgentRoleSOP** | Join table linking an AgentRole to a Sop. Granting an SOP implicitly includes all Skills it depends on and all MCP tools those Skills require. |
| **AgentRoleSkill** | Join table linking an AgentRole to a Skill directly (outside of any SOP). Contributes the Skill's required MCP tools to the role's allowed tool set. |
| **AgentRoleMcpSession** | Join table giving an AgentRole the credential/resource context of an MCP session (at most one session per server per role). |
| **AgentIdentity** | A first-class agent principal of **one of two kinds**, discriminated by `identity_kind`: `provider_backed` — an agent's user account in a dedicated identity provider realm (e.g. `ai_agents`), holding encrypted OAuth access/refresh tokens refreshed automatically; `built_in` — a token-free, provider-free principal for evaluation and internal execution. Every token, realm and refresh attribute (`identity_type`, `realm_name`, token columns, token-health fields) is meaningful for provider-backed identities only and stays empty for built-ins, which are never refreshed, never expire and are excluded from pass-through authentication to MCP servers and third-party APIs. `status` (`active`/`suspended`/`deprovisioned`) covers the lifecycle of both kinds; `token_status` (`active`/`expired`/`refresh_failed`) blocks execution when it becomes `refresh_failed` and is meaningless for built-ins. Token-health fields (`refresh_token_expires_at`, `last_token_refresh_outcome`, `token_health_state`) carry the computed `healthy | expiring ≤7d | expired | unknown` state surfaced on dashboard and topology. Name/slug is the slug-safe runtime identifier; display labels stay user-friendly. Token columns are **protected at rest** as tenant- and record-bound envelopes — no plaintext duplicate column exists. |
| **AgentType** | The definition of an agent class: identity, permission role, runtime model, system instruction, and input/output **contracts**. `input_type` (`none` \| `text` \| `typed` \| `conversation`) selects the input interface — `text` takes free-text input described by the required `input_description`; `typed` is satisfied by `input_data_type_id` (preferred) or a legacy free-text `input_schema`. `result_type` is the **declared result type**: `text` and `typed` are the selectable values, and the legacy `auto` \| `markdown` \| `json` values stay readable and normalise on read to `text` (conversational agent types always read as markdown rendering). `output_data_type_id` links the `AgentDataType` carrying the output contract and is required exactly when `result_type` is `typed`. `model_id` resolves at runtime against active `ModelConfig.enabled_models` (no direct FK). Slug is the canonical routing key for delegation and protocol metadata. Curated SOP/skill bindings live in `AgentTypeSopBinding` / `AgentTypeSkillBinding`. `is_system = true` marks a **platform-supplied** agent type (e.g. the seeded Control Center Assistant), protected from user edit/delete. `identity_id` may reference an identity of **either kind** (provider-backed or built-in) and is re-pointable. |
| **AgentTypeSopBinding** | Join entity binding an AgentType to a Sop at an explicit `order` position (unique per pair); the merged order across SOP and skill bindings drives system-instruction generation and plan context. |
| **AgentTypeSkillBinding** | Join entity binding an AgentType to a Skill at an explicit `order` position (unique per pair), merged with SOP bindings. |
| **AgentSession** | A single agent execution instance from submission through completion — the agent instance record behind the dashboard, and the **result envelope** for that run: `status` (lifecycle), `result_type` (declared result type as recorded at execution time, so editing the agent type later cannot change what a past result *was*), `result_validation_status` (`not_applicable` \| `valid` \| `validation_error`) and the payload in `output_data`; `error_message` carries the failure reason. Also stores input, timing, `conversation_history` for conversational agents, and `parent_job_id` for delegation provenance; provides session context for `get_data`/`get_output`. `output_id` is an optional convenience link to the typed output. Status includes `waiting_for_human` while paused pending an intervene response. |
| **AgentA2ASessionLink** | Tracks A2A requester/receiver linkage for delegated runs. Supports shared-session lifecycle tracking, receiver cleanup decisions, and delegated execution status visibility. |
| **AgentData** | A named, typed record saved via the `save_data` tool; zero or more per session (intermediate, optional), scoped to an AgentType plus its owning execution context — an AgentSession (`session_id`) for task runs, or a `ConversationSession` (`conversation_session_id`) for conversation turns, which have no backing AgentJob — and queried by `get_data`. |
| **AgentOutput** | Immutable record of one **typed** execution result: agent type + execution session + data type schema, with `field_values` keyed by field name and `result_type` making the record self-describing when read alone (always `typed`). `validation_status` is `valid` or `validation_error`; `raw_output` keeps the unparsed text as a render fallback when validation fails. Non-typed results (text/markdown/JSON) have **no** output row — they are read from the session envelope. |
| **AgentDataType** | Central registry of reusable **input and output contracts**: `schema` is the canonical definition (supported primitive subset plus `text`/multiline fields, one level of child reference, and a list on any field); `schema_version` marks the definition dialect and `is_guided_representable` is false when the guided editor cannot display the full definition (the definition is never truncated). `fields` is the **guided projection**, regenerated from `schema` on every save — legacy rows carry only `fields` and read through a derived definition until saved. `slug` is the canonical identifier used by `query_result` at runtime. Tenant-owned (no platform-shared types); name/slug unique per tenant and resolved within the calling tenant. Cannot be deleted while referenced by an agent type (input or output), a decision tool, or a parent data type. |
| **AgentDataTypeChildReference** | Integrity projection of a **one-level** child reference between two data types. A child-bearing field in the parent's canonical definition stores the child's data type id (so renames never break the parent); this entity mirrors that edge as rows distinguished by `(parent, field_name)` so the same child may be referenced twice through different fields. `is_list` records single vs list-of-child (primitive lists live in the definition, not here). Rows are regenerated wholesale from the definition on every parent save and are never hand-edited. |
| **AgentPlan** | The most recent implementation plan for an agent type — one record per `AgentType` (unique on `agent_type_id`). `plan_steps` is an ordered payload, human-readable for preview and machine-parseable for runtime guidance; steps may carry an optional `parent_order` (tree rendering) and optional `type` (non-entity steps are `processing`). `topology` is an opaque node-edge JSON payload rendered by the Topology Builder. `generation_status` (`pending` \| `success` \| `failed`) is the outcome of the **latest attempt**, not a prerequisite: `generation_error` records the failure **without discarding the last successful plan** (steps, topology, config hash, `generated_at` preserved; a failed row is inserted only when no plan exists yet). Authoring is **explicit only** (saving an agent type never schedules it) and uses the **workspace authoring model** (`TenantSetting.workflow_generation_model_id`), never the agent type's runtime `model_id`; no field records which model authored a plan. `agent_config_hash` detects staleness. The Agent Runtime loads the saved plan at session start. |

**Business rules:**
- `AgentType.slug` is the canonical agent routing identifier within its tenant, unique and normalized. A2A and SOP delegation by name resolve targets by **(tenant, name)**.
- Agent identity runtime identifier (name/slug) must be slug-safe for protocol metadata and routing; identities are tenant-owned and identity–role assignments are same-tenant only.
- Role-to-agent-type allow-list mappings are used to preview and enforce delegation boundaries.
- Binding order is shared across both SOP and skill binding types — the merged list sorted by `order` defines the curated capability sequence for plan generation and system instruction context.
- Bound SOPs and skills must be accessible through at least one role assigned to the agent type; validation runs on save and rejects invalid references.
- Only sessions in `running` state may transition to `waiting_for_human`.
- A session in `waiting_for_human` may transition to `running` (resume), `terminated` (operator terminated), or `failed` (system error during resume).
- Multiple concurrent intervene requests per session are not permitted — a duplicate `human_intervene` call while a `pending` request exists returns the existing request ID.
- When a session transitions from `waiting_for_human` to `terminated`, all `pending` intervene requests for that session are automatically marked `cancelled`.
- `AgentDataType.name` and `AgentDataType.slug` must be unique **per tenant**. At least one field is required in the canonical definition (`fields` is only its projection).
- `AgentDataType.slug` is the canonical identifier used by the `query_result` tool at runtime and should be slug-safe.
- **Bidirectional result-type invariant** (enforced on save, not retroactively on legacy rows): `result_type = typed` ⇒ `output_data_type_id` non-null; `result_type ≠ typed` ⇒ `output_data_type_id` null. Conversational agent types carry no input or output data type and expose no result-type choice (their effective result type is text, rendered as markdown).
- **Legacy result-type states stay readable, never rewritten**: `auto` normalises on read to `text` for task agents (a markdown-looking body is not reclassified) and to markdown rendering for conversational agents; `typed` without a data type normalises to `text`. `auto` is rejected on new and edited configurations.
- **Child-reference rules** (Control Center service layer, not composite foreign keys): a child must be in the **same tenant** as its parent; nesting is **one level only** (a child may not itself have children, and a data type that is a child cannot gain children); self-reference is rejected; a data type referenced as a child **cannot be deleted** (the error names the parent data types and fields) while deleting a parent removes only its own reference rows; saving a child returns its dependent parents so consumers can be warned. References are keyed by data type **id**, so renames, slug changes and description edits never rewrite parents. A stale projection is a defect: reconcile regenerates it from the canonical definition, never by trusting `fields`.
- **Result envelope rules**: every execution path (LLM, fully-scripted, delegated, conversational, failed) records `result_type` + `result_validation_status` + payload on the session; a failed result carries no payload, only the error. `result_validation_status` is `not_applicable` when no typed contract applies. Pre-change sessions keep both columns null and are read through the legacy adapter.
- `AgentOutput.validation_status` is `valid` when `field_values` passes schema validation against the referenced `AgentDataType` definition, `validation_error` otherwise.
- `AgentOutput.raw_output` stores the unparsed agent output as a fallback for UI rendering when validation fails.
- `AgentOutput.field_values` is soft-referenced to the data type schema — the schema is resolved at read time via `data_type_id`, and the recorded verdict is historical (it is not recomputed when the data type is later edited).
- **System-provided agent types are protected**: `is_system = true` (only the Control Center Assistant today) is surfaced specially and cannot be modified or deleted; the flag is set by platform seeding only, never by tenant users.
- **The Control Center Assistant is a seeded agent type**: each tenant gets its own `control-center-assistant` row (conversational, `is_system = true`, bound to the `control-center-management` skill and its management MCP tools) — configuration of an `AgentType` plus bindings, not a separate entity.
- **Conversation-scoped interventions**: an `InterveneRequest` raised from a conversational turn carries `agent_session_id = NULL` (no backing `AgentJob`) and resumes from `conversation_session_id`; job-scoped requests continue to set `agent_session_id`.

**Identity-kind rules:**

- `identity_kind` is the **only** discriminator between the two kinds; `identity_type` keeps describing the principal flavour of a provider-backed identity and must not be overloaded for built-ins. Every pre-existing record is `provider_backed`, and a missing value reads as `provider_backed`.
- Both kinds use the **same** permission and history graph — `AgentRoleIdentity`, `AgentType.identity_id`, execution records and audit entries reference them identically. There is one identity → role → permission chain and one history, never a parallel built-in-only path.
- **Deletion is restricted:** an identity cannot be deleted while any `AgentType` still references it; the tenant retires it through `status` (`suspended` → `deprovisioned`) instead.
- **Deprovisioning a bound identity** keeps the binding and its history, prevents new bindings, and requires the agent type to be re-pointed before it can run again.
- **Re-pointing** an agent type from a built-in identity to a provider-backed one is the supported migration path to the tenant's own identity provider; the former built-in identity survives as an internal historical principal that still owns its role assignments and past execution/audit entries.
- Creating a built-in identity is capped by the tenant's `builtin_agent_identities` quota dimension (license override → tier plan default); the cap is checked at creation time and deletion releases quota immediately. Exhausting it blocks only built-in identity creation.

**Protected credentials on this page:** `ModelConfig.encrypted_api_key` is the single home for a model provider's API key — a tenant-bound protected value, never returned in clear, with only a *configured* indicator surfaced; `api_base_url` cannot embed credentials. `AgentIdentity` token columns are protected **in place** (same names and cardinality, values re-expressed as tenant-bound envelopes) — a token refresh rewrites a fresh envelope on the same row and no plaintext duplicate is ever introduced.

---

## Third-Party Agent Integration Entities

Clients are access grants to an agent type's *input interface* (conversation turn or typed submit) — not identities. `AgentIdentity`, `AgentApiKey`, and `AgentRole` are **unchanged** by this change: clients are a separate table and a separate credential class from API keys (see the security module). `AgentType` gains only a relationship — `AgentType 1:N AgentClient` (a type may be exposed through many clients; the type's `input_type` selects the integration surface — `conversation` → chat widget, `typed` → request/response).

```mermaid
erDiagram
    AgentClient {
        uuid id
        uuid tenant_id "owning tenant"
        string name "unique per tenant"
        string slug "immutable unique per tenant"
        uuid agent_type_id "FK; exactly one agent type"
        enum key_type "secret | publishable"
        string key_hash "SHA-256; raw key never stored"
        string key_prefix "phn_cl_sk_ | phn_cl_pk_"
        enum status "active | inactive | revoked"
        json white_label_theme "publishable: name, avatar, colors"
        json allowed_origins "publishable: serving origins (secondary control)"
        int rate_limit "max requests per window"
        enum rate_limit_window "per_minute | per_hour | per_day"
        datetime expires_at "NULL = never"
        datetime last_used_at
        uuid created_by
        datetime created_at
    }
    AgentClientUsageLog {
        uuid id
        uuid client_id "FK"
        enum action "conversation_turn | submit_request"
        boolean success
        string ip_address
        datetime timestamp
    }
    AgentType {
        uuid id
        string name
        enum input_type "none | typed | conversation"
    }

    AgentType ||--o{ AgentClient : "invoked through"
    AgentClient ||--o{ AgentClientUsageLog : "audited by"
```

**Source**: `backend/app/db/models/agent_client.py`

| Entity | Description |
|--------|-------------|
| **AgentClient** | Tenant-owned access grant to exactly one agent type; `key_type` is `secret` (server-to-server) or `publishable` (browser-safe) and is immutable once created. Grants input-interface-only access — cannot list/call tools, cannot reach the MCP hub, and cannot impersonate an agent identity. |
| **AgentClientUsageLog** | Append-only audit record for each client invocation (success and failure); never stores the credential value. |

---

## Agent Execution Data Flow

Every run produces one **result envelope** on its session (`AgentSession`): execution
status, declared `result_type`, `result_validation_status`, the payload in
`output_data`, and the error when it failed. That envelope is the result on every
path — LLM, fully-scripted, delegated, conversational and failed — so text, markdown
and JSON results are read from it directly and have no output row.

Saved data (`AgentData`) is intermediate and optional — the `save_data` tool may be
called zero or more times per session. Only a **typed** result additionally produces
the singular `AgentOutput` record, validated against the resolved `AgentDataType`
definition; the flow is `AgentType` → `AgentSession` → (0..n) `AgentData` →
(0..1) `AgentOutput`, with `AgentDataType` defining the input contract (validated
before dispatch) and the output contract (validated after the run).

**Source**: `backend/app/db/models/agent_data.py`, `backend/app/db/models/agent_output.py`, `backend/app/db/models/agent_data_type.py`
