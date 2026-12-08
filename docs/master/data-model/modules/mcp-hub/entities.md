# MCP Hub — Entities

[← Data model overview](../../overview.md)

```mermaid
erDiagram
    McpServer {
        uuid id
        uuid tenant_id "mandatory; every server belongs to exactly one tenant"
        string name
        string slug "unique per tenant (business identity is (tenant, slug))"
        string base_url "no embedded credentials"
        json oauth_config "NON-secret discovery parameters only"
        string encrypted_oauth_client_secret "protected, tenant+record bound; write-only"
        enum status
        datetime last_synced_at
        datetime created_at
        datetime updated_at
    }
    McpSession {
        uuid id
        uuid server_id
        string name
        string description
        enum auth_type "api_key|bearer_token|basic_auth|oauth2|none|passthrough"
        string encrypted_credentials "protected token envelope"
        json oauth_metadata "NON-secret metadata only; no client secret"
        string encrypted_oauth_client_secret "protected, tenant+record bound; write-only"
        string identity_subject
        json identity_binding
        json credential_config
        datetime oauth_expires_at
        datetime oauth_refresh_expires_at
        datetime last_token_refresh_at "nullable; last CC OAuth refresh of this session"
        enum last_token_refresh_outcome "success | failure (nullable)"
        enum token_health_state "healthy | expiring | expired | unknown (computed, nullable)"
        boolean requires_reauth "set only on an unrecoverable token-refresh failure"
        string last_refresh_error "nullable; failure reason recorded when flagged"
        boolean is_active
        boolean is_default
        datetime created_at
        datetime updated_at
    }
    McpTool {
        uuid id
        uuid server_id
        uuid tenant_id "mandatory denormalized FK; always equals its server's tenant"
        string name "namespaced, unique per tenant"
        string original_name
        boolean is_active
    }
    ToolPermission {
        uuid id
        uuid tool_id
        uuid role_id "same-tenant grant only"
    }

    McpServer ||--o{ McpSession : "has"
    McpServer ||--o{ McpTool : "provides"
    McpTool ||--o{ ToolPermission : "governed by"
    McpSession ||--o{ TokenHealthCheck : "preflighted as"
```

> **Token expiry health tracking:** OAuth-protected sessions carry a computed `token_health_state` (`healthy | expiring ≤7 days | expired | unknown`), refreshed on token refresh and dashboard read. `oauth_refresh_expires_at` is **authoritative** when present; `oauth_expires_at` is only the fallback when no refresh expiry is recorded, so an expired access token that can be refreshed is not `expired`. `requires_reauth = true` always maps to `expired`. Pre-execution evaluations are audited in `TokenHealthCheck` (`backend/app/db/models/token_health.py`).

**Source**: `backend/app/db/models/mcp_hub.py`, `backend/app/db/models/token_health.py`

**Business rules:**
- `McpServer.slug` is the tool namespace **within its tenant only** — two tenants may each register a server with slug `supabase`; business identity of a server is **(tenant, slug)** (platform-wide slug uniqueness is retired). Tool namespaced names (`slug/tool`) are likewise unique per tenant.
- Server display labels can change, but slug remains stable for references and namespaced tool IDs within the tenant.
- `McpTool.tenant_id` is a **denormalized, mandatory tenant stamp** (defense in depth): tool lookups in hot paths (tool naming, permission resolution, skill binding validation) prove tenant containment on the row itself without joining through the server. The server remains the source of truth; the tool's binding must always equal its server's tenant and is kept consistent by tool sync.
- Tool **permission grants** (role → tool) resolve within the granting tenant: a grant in tenant A never authorizes a tool in tenant B (roles and tools share the same tenant scope).
- At most one `McpSession` per `McpServer` may be marked `is_default = true`; a sole session is automatically treated as default. Sessions inherit tenant scope through their server (no own tenant column).
- **OAuth re-auth flag:** `requires_reauth` is set — with `last_refresh_error` recording the reason — only when a token refresh fails **unrecoverably** (e.g. the identity provider reports the refresh token no longer exists). It is cleared when the user completes in-place re-auth on the **same** session; transient failures (network, temporary provider errors) never set it.
- **OAuth client secrets are protected, never stored in the blobs:** the confidential client secret of a server or a session lives in its own `encrypted_oauth_client_secret` value, protected and bound to `(tenant, record, field)`. `oauth_config` / `oauth_metadata` keep **non-secret** discovery parameters only (authorisation/token endpoint, client identifier, scopes, grant type, expiry hints). Responses return those parameters plus a *client secret configured* indicator — the blob is never echoed whole to a browser. `base_url` must not carry credentials; a credential-bearing address is rejected or stripped at write so no second plaintext copy survives.

| Entity | Description |
|--------|-------------|
| **McpServer** | A tenant-owned registered external tool server with a slug unique per tenant; its status (active/inactive) is tracked by the platform. The OAuth block holds non-secret discovery parameters only; the confidential client secret is a protected, write-only value bound to the server record and surfaces only as *configured*. |
| **McpSession** | A named connection configuration on a server that carries a specific identity, credential binding, and session-level config for outbound calls; supports structured identity binding and per-session credential configuration. `auth_type` may be `passthrough`, in which case the executing agent's identity is forwarded at call time and no credentials are stored. `is_default` designates the session used for sync operations and default tool calls when no specific session is requested. The client secret is a protected, write-only value bound to the session record (`oauth_metadata` keeps non-secret metadata only) and token material is a tenant-bound protected envelope. Token health fields (`last_token_refresh_at`, `last_token_refresh_outcome`, `token_health_state`) carry the computed health state (`healthy | expiring ≤7d | expired | unknown`) surfaced on dashboard and topology. `requires_reauth` flags an unrecoverable token-refresh failure (with `last_refresh_error` as the reason); it is cleared by in-place re-auth on the same session, and transient failures never set it. |
| **McpTool** | A capability synced from an external server; namespaced under the server's slug, unique within the tenant, and carrying its own denormalized tenant binding. |
| **ToolPermission** | Grants a Role or Identity the right to invoke a specific tool — always within one tenant's role space. |

---

## Decision Tools (tenant-authored)

Decision tools are the tenant-authored counterpart of built-in system tools; they surface alongside system tools in listings, permission grants, and MCP tool lists without altering the system-tool entities. Tool names are unique **within a tenant only**; the stored name is plain — the `decision____<name>` prefix (four underscores, mirroring `system____`) is applied only at the tool surface (tool registry, permission grants, MCP tool list), never in storage. The tool description is **auto-generated** from the definition (purpose + input contract + the answer contract's fields, with no output-type line) and is stored on the entity — that generated description is what skills, agents, and MCP clients see. **The answer shape is the tool's own `contract`**, derived from its questions; the legacy output data-type reference is retired.

```mermaid
erDiagram
    DecisionModelProvider {
        uuid id
        uuid tenant_id "owning tenant, optional, survives tenant deletion"
        enum vendor_type "decision vendor type, extensible (e.g. typesafe)"
        string display_name "unique per vendor type within tenant"
        string base_url "vendor endpoint; no embedded credentials"
        string default_model "fallback for migrated tools"
        string encrypted_credential "protected, tenant-bound, never returned"
        boolean enabled "vendor-level switch, cascades to all models"
        datetime created_at
        datetime updated_at
    }
    DecisionModelAvailability {
        uuid id
        uuid tenant_id
        uuid decision_model_provider_id "FK to parent provider"
        string model_name "vendor model identifier, unique per provider"
        boolean is_disabled "per-model toggle"
        enum disabled_reason "manual | vendor_cascaded"
        datetime created_at
        datetime updated_at
    }
    DecisionTool {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name "stored plain; 'decision____' prefix applied at tool surface"
        string purpose "author-provided intent; drives description generation"
        string description "auto-generated from purpose + input type + contract fields, stored"
        uuid input_data_type_id "FK to AgentDataType, nullable (state-only tools)"
        json input_signature "snapshot of the input type at save time; drives the drift warning"
        json contract "answer shape derived from questions (key/type/required/options|rubric)"
        uuid output_data_type_id "RETIRED: legacy output type, accepted/echoed and audited, never read"
        json state_preset "input-only mappings: input/agent data to decision state fields"
        float act_threshold "default 0.6"
        float confirm_threshold "default 0.2"
        uuid decision_model_availability_id "FK to selected enabled decision model"
        string provider_model "legacy free-text, superseded by availability FK"
        boolean enabled "sole callability switch"
        boolean is_system "false; mirrors the system-tool flag"
    }
    DecisionToolQuestion {
        uuid id
        uuid decision_tool_id
        int ordering
        string question_key "unique per tool; mirrors a contract field key"
        enum question_type "choice | score | noul"
        string instructions
        json criteria_options
        boolean is_required
    }
    ModelGuardrailConfiguration {
        uuid id
        uuid tenant_id
        string config_source "model_config | decision_provider"
        uuid decision_provider_id "nullable FK; set only for decision rows"
        string model_name "denormalised; decision rows keep model_id NULL"
        enum period "hour | day | week | month"
        int limit_value
        enum enforcement_posture "terminate | observe_only"
        boolean is_active
    }

    Tenant ||--o{ DecisionTool : "scopes (name unique per tenant)"
    DecisionModelProvider ||--o{ DecisionModelAvailability : "offers models"
    DecisionModelAvailability |o--o{ DecisionTool : "selected by"
    AgentDataType |o--o{ DecisionTool : "types input of (input_signature snapshot)"
    AgentDataType |o--o{ DecisionTool : "legacy output reference (retired)"
    DecisionTool ||--o{ DecisionToolQuestion : "contains"
    DecisionModelProvider ||--o{ ModelGuardrailConfiguration : "guardrails scoped to (config_source=decision_provider)"
```

**Sources**: `backend/app/db/models/decision_tools.py`, `backend/app/db/models/system_one_provider_config.py`, `backend/app/db/models/decision_model_availability.py`, `backend/app/db/models/model_guardrail_configuration.py`

**Business rules:**
- **The contract is the answer shape.** `contract` is a versioned document holding one field per answer key (`key`, `type`, `required`, plus `options` for a choice field or a `rubric` for a score field). It is derived and written on every save, is the source of truth at execution and for the authoring preview, and its field order follows question order. When a tool has no authored questions the contract is the **only** definition of its answer keys; when questions exist, `contract.fields[*].key` equals `DecisionToolQuestion.question_key`.
- **Input contract** is the referenced `AgentDataType` (`input_data_type_id`, nullable for state-only tools). `input_signature` is a **snapshot** of that type's field signature captured at save time — never a live join — so a re-pointed child reference or an edited field counts as **drift**. Drift is reported to the author as a warning and never applied automatically.
- **`output_data_type_id` is retired:** the column is kept, still accepted and echoed for compatibility, and preserved for audit, but it is no longer read by readiness, execution, description generation, usage maps or plan fan-out, and its reference is released (`set null`) if the data type goes away. The returned shape is `contract`.
- **No `status` label:** a decision tool has no draft/active/disabled lifecycle column. `enabled` is the single callability switch; the retired status value was only ever a list filter and gated nothing.
- **Readiness**: a decision tool is ready when it has an input data type **and** a non-empty contract. Legacy rows that predate contracts still count as ready when they carry a non-null output reference.
- **Questions are auto-derivable** from the contract; `DecisionToolQuestion` rows persist the authored, ordered form, unique per tool by `question_key`.
- Act/confirm confidence thresholds (`act_threshold` default `0.6`, `confirm_threshold` default `0.2`) gate the computed execution outcome; existing rows keep their authored values. `DecisionExecutionResult` (see the Operations module) records each run.
- **Model selection**: each tool references a `DecisionModelAvailability` row (`decision_model_availability_id`); only enabled models (provider enabled + row not disabled) are selectable, and vendor-level disable cascades to all its model rows while preserving manually-disabled state. A disabled/unavailable selection surfaces an actionable error at evaluation time. The legacy free-text `provider_model` field is superseded. Provider deletion is blocked while any tool still references one of its models.
- **Guardrail scoping**: decision guardrails reuse `ModelGuardrailConfiguration` / `ModelUsagePosture` with `config_source='decision_provider'` and a nullable `decision_provider_id` FK (`model_id` stays NULL on decision rows); the LLM (`model_config`) and decision scopes never mix.
- **Protected credentials**: `DecisionModelProvider.encrypted_credential` is the single home for the vendor credential — a tenant-bound protected value never returned to a client (a *configured* indicator only) — and `base_url` cannot embed credentials.

| Entity | Description |
|--------|-------------|
| **DecisionModelProvider** | Multi-vendor decision model provider registry (formerly the single "System One Provider"; table identity unchanged). Holds a protected, tenant-bound credential and a vendor-level `enabled` switch that cascades to its models; `display_name` is unique per vendor type within a tenant; `base_url` carries no credentials. |
| **DecisionModelAvailability** | Per-model enable/disable row under a provider, mirroring the LLM `ModelAvailability` pattern; `disabled_reason` records `manual` vs `vendor_cascaded`, and re-enabling a provider clears cascaded rows while preserving manual disables. |
| **DecisionTool** | Tenant-authored decision tool whose `contract` defines the answer shape. Selects an enabled decision model and gates execution via act/confirm thresholds; `enabled` is the only callability switch. `input_signature` snapshots the input type for drift warnings; `output_data_type_id` is a retired, audit-only legacy reference. |
| **DecisionToolQuestion** | Authored, ordered question row per tool, unique by `question_key`; auto-derivable from the contract, and the persisted projection of it when authored manually. |
| **ModelGuardrailConfiguration** (decision scope) | Usage guardrail per (provider, model, period) with `config_source='decision_provider'`; partial unique index `(decision_provider_id, model_name, period)`. LLM guardrails share the table via `config_source='model_config'`. |
