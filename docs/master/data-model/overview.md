# Data Model Overview

Parthenon's entity model is split into domain modules. This page is the **hub**:
it shows how the domains relate, carries the domain diagrams for the entity
groups changed most recently (identity kinds, license tier defaults, decision
contracts, tenant secret protection, account lifecycle & platform email), and
links to each module page, which holds that domain's full authoritative
entity-relationship diagram and descriptions.

Schema source files live in `backend/app/db/models/` (`source.schema` in
`easyspec-config.yaml`). **Ownership boundary:** only Control Center connects to
the database. Agent Runtime and Communication Hub reach persisted state
exclusively through Control Center internal (mTLS) APIs.

---

## Cross-Domain Relationship Map

Domain-to-domain links only — each box is a module page, not an entity.

```mermaid
erDiagram
    Tenancy ||--o{ Licensing : "entitles/quota"
    Tenancy ||--o{ IdentityPlane : "owns identity providers"
    Tenancy ||--o{ IAM : "contains roles + grants"
    Tenancy ||--o{ McpHub : "owns servers/tools"
    Tenancy ||--o{ SkillsSops : "owns skills/SOPs"
    Tenancy ||--o{ Agents : "owns agent types/plans"
    Tenancy ||--o{ Communication : "scopes conversations"
    Tenancy ||--o{ WorkflowCompilation : "scopes plans/scripts"
    Tenancy ||--o{ Operations : "scopes results/logs"
    Tenancy ||--o{ Scheduling : "scopes schedules"
    Tenancy ||--o{ Security : "wraps tenant secrets under data keys"
    Licensing ||--o{ Tenancy : "defaults + seeds each tenant license"
    IAM ||--o{ Agents : "authorizes"
    IdentityPlane ||--o{ Agents : "supplies agent principals (provider-backed or built-in)"
    McpHub ||--o{ SkillsSops : "provides tools to"
    SkillsSops ||--o{ Agents : "bindings + delegation"
    Agents ||--o{ Communication : "runs turns/sessions"
    Agents ||--o{ WorkflowCompilation : "authors plans/scripts"
    Agents ||--o{ McpHub : "types decision contracts"
    Agents ||--o{ Security : "issues certs, refreshes tokens"
    WorkflowCompilation ||--o{ Operations : "execution evidence"
    Communication ||--o{ Operations : "decision results"
    Scheduling ||--o{ Agents : "triggers"
```

**Source**: `backend/app/db/models/`

**Cross-domain invariants** (detail per module):

- **Strict tenant containment:** every data-plane business entity belongs to
  exactly one tenant; grants, name resolution, dispatch, and reads match the
  exact session tenant only. No NULL-tenant shared slot, no fail-open resolution.
  When multi-tenancy is disabled everything binds to the **root tenant** (default
  workspace `root`) — behaviour is identical, never tenant-less. Platform-level
  entities (see below) are the deliberate exception and are never tenant-filtered.
- **Permission containment:** role/policy grants apply only inside their owning
  tenant; `platform::` grants exist only in the root tenant's role space.
- **Conversation entities have no own tenant column** — they inherit scope via
  their `AgentType`; durable turn records (`ConversationTurnResume`) do carry
  `tenant_id` because they outlive a single request.
- **One principal record, two identity kinds:** an agent principal is either
  `provider_backed` (holds tokens) or `built_in` (token-free). Roles, agent-type
  bindings and execution/audit history reference both kinds identically — there
  is no parallel permission path.
- **Limits resolve license override → tier default:** a license dimension that is
  not overridden resolves from that tier's plan default; an absent license
  resolves entirely from the tenant's tier defaults. Editing a plan default never
  rewrites an explicit tenant value.
- **Every secret is tenant- and record-bound:** a protected value is wrapped under
  its tenant's data key (or the platform scope for unassigned legacy rows) and is
  not replayable into another tenant, record or field. The wrapping key lives
  outside the database; destroying a data key is unrecoverable by design.
- **Platform accounts are tenant-independent principals:** one `PlatformUser`
  joins any number of workspaces through memberships. Password resets, password
  changes and the credential generation/invalidation point therefore belong to
  the **account**: a credential change is account-wide, never workspace-scoped,
  and completing a reset signs the account out everywhere.
- **A platform-scoped, tenant-less entity family exists** beside the tenant
  containment rule: the platform email integration, its protected property
  values and its delivery records carry **no tenant reference at all** and are
  never filtered by tenant — lifecycle mail happens before any workspace exists
  or while an account spans several workspaces. Account email-verification
  requests are likewise account-scoped: their optional workspace reference is
  issue context only, never proof and never a filter.
- **Email status is a sign-in admission gate** for platform-issued accounts:
  `unverified` blocks sign-in and all workspace access; only a redeemed
  verification request admits the account (token consumption and admission
  commit together). Federated accounts are provider-owned and are not gated by
  the field; accounts existing when the gate shipped are grandfathered
  `verified`. Password reset never verifies an address.

---

## Domain Diagrams

Entity groups touched by the most recent model changes. Attributes are business
attributes only; each module page carries the complete diagram plus rules.

### Tenancy & Licensing

A tenant license is an explicit, editable override seeded from its **plan tier
default**; quota usage is per tenant, per dimension. Tenant-owned protected
secrets are wrapped under a per-tenant data key (one `platform` scope exists for
rows with no tenant assignment).

```mermaid
erDiagram
    Tenant {
        uuid id
        string name "editable unique alias"
        string slug "immutable workspace address"
        enum status "active | suspended | deleted"
        enum admin_contact_role "JIT default role for first admin"
        boolean is_root_tenant
        boolean is_onboarded
        datetime created_at
        datetime updated_at
    }
    LicenseTierDefault {
        enum tier "free | team | enterprise — identity is the tier itself"
        int max_users
        int max_agent_types
        int monthly_agent_executions
        int max_builtin_agent_identities "free 5 | team 25 | enterprise 100"
        uuid updated_by_id
        datetime updated_at
    }
    TenantLicense {
        uuid id
        uuid tenant_id
        enum tier "free | team | enterprise"
        int max_users
        int max_agent_types
        int monthly_agent_executions
        int max_builtin_agent_identities "null = inherit tier default; 0 = none"
        boolean is_active "at most one active license per tenant"
        datetime assigned_at
        datetime unassigned_at
    }
    TenantQuotaUsage {
        uuid id
        uuid tenant_id
        enum quota_type "users | agent_types | monthly_executions | builtin_agent_identities"
        datetime period_start "calendar-month bucket start"
        int used_count
        datetime created_at
    }
    TenantDataKey {
        uuid id
        uuid tenant_id "null = platform scope"
        enum scope "tenant | platform"
        int key_version "increments on tenant re-key"
        string external_key_generation "wrapping key generation"
        string wrapped_key_material "wrapped only; never a readable key"
        enum status "active | rotating | retired"
        datetime created_at
        datetime activated_at
        datetime last_rotated_at
        datetime retired_at
    }
    KeyRotationRun {
        uuid id
        uuid tenant_id "null = platform-wide run"
        uuid data_key_id "null for a platform key re-wrap"
        enum scope "platform_key | tenant_data_key"
        enum status "queued | running | completed | failed | cancelled"
        int from_key_version
        int to_key_version
        int total_records
        int processed_records
        int failed_records
        boolean is_dry_run
        string resume_cursor "batch checkpoint"
        string last_error
        uuid triggered_by
        datetime started_at
        datetime completed_at
    }

    Tenant ||--o{ TenantLicense : "is entitled by"
    Tenant ||--o{ TenantQuotaUsage : "accumulates quota usage for"
    Tenant ||--o{ TenantDataKey : "owns (platform scope has no tenant)"
    Tenant ||--o{ KeyRotationRun : "requests (platform-wide runs have none)"
    TenantDataKey ||--o{ KeyRotationRun : "is renewed by"
    LicenseTierDefault ||--o{ TenantLicense : "seeds and back-fills (same tier)"
```

**Resolution order:** a license dimension the license does not override →
that tier's plan default → the built-in plan fallback when the tier row is
missing. A tenant with no active license resolves entirely from its tier
defaults; a tenant created without a license is seeded an active license from
its tier, so its limits are explicit and editable from day one.

### Identity & Agent Principals

One `AgentIdentity` record shape carries both identity kinds; the discriminator
is `identity_kind`, and the token/realm attributes are meaningful only for
provider-backed identities.

```mermaid
erDiagram
    AgentIdentity {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name "slug-safe runtime identifier"
        string slug
        enum identity_kind "provider_backed | built_in"
        enum identity_type "principal flavour; provider-backed only"
        enum status "active | suspended | deprovisioned"
        enum token_status "provider-backed only"
        datetime refresh_token_expires_at "provider-backed only"
        enum token_health_state "healthy | expiring | expired | unknown"
        string realm_name "provider-backed only"
        string access_token "protected; provider-backed only"
        string encrypted_refresh_token "protected; provider-backed only"
        datetime created_at
        datetime updated_at
    }
    AgentRole {
        uuid id
        uuid tenant_id
        string name
        string slug
    }
    AgentRoleIdentity {
        uuid role_id
        uuid identity_id "any identity kind"
        datetime assigned_at
        uuid assigned_by
    }
    AgentType {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        string slug
        uuid identity_id "either kind; re-pointable"
        uuid role_id
        enum input_type "none | text | typed | conversation"
        enum result_type "typed | text"
        boolean is_active
        boolean is_system
    }
    AgentSession {
        uuid id
        uuid tenant_id
        uuid agent_type_id
        enum status "queued | running | waiting_for_human | completed | failed | terminated"
    }
    Tenant {
        uuid id
        string name
        boolean is_root_tenant
    }
    TenantLicense {
        uuid id
        uuid tenant_id
        int max_builtin_agent_identities
    }
    TenantQuotaUsage {
        uuid id
        uuid tenant_id
        enum quota_type "… | builtin_agent_identities"
        int used_count
    }

    Tenant ||--o{ AgentIdentity : "owns"
    AgentRole ||--o{ AgentRoleIdentity : "can be assumed by"
    AgentIdentity ||--o{ AgentRoleIdentity : "can assume"
    AgentIdentity ||--o{ AgentType : "authenticates as (bound identity)"
    AgentType ||--o{ AgentSession : "executes"
    Tenant ||--o{ TenantLicense : "caps built-in identities via"
    Tenant ||--o{ TenantQuotaUsage : "counts built-in identities in"
```

### MCP Hub — Decision Tools & Contracts

A decision tool's answer shape is its **contract** (derived from its questions);
the legacy output data type reference is retired and kept only for compatibility
and audit. `enabled` is the single callability switch.

```mermaid
erDiagram
    DecisionTool {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name "stored plain; decision____ prefix at the tool surface"
        string purpose "author intent; drives description generation"
        string description "generated from purpose + input type + contract"
        uuid input_data_type_id "input contract; nullable (state-only tools)"
        json input_signature "snapshot of the input type at save time"
        json contract "answer shape: key/type/required/options or rubric"
        uuid output_data_type_id "RETIRED — accepted/echoed, never read"
        json state_preset "input-only mappings into decision state"
        float act_threshold "default 0.6"
        float confirm_threshold "default 0.2"
        uuid decision_model_availability_id "selected enabled decision model"
        boolean enabled "sole callability switch"
        boolean is_system
    }
    DecisionToolQuestion {
        uuid id
        uuid decision_tool_id
        int ordering
        string question_key "unique per tool; mirrors a contract field key"
        enum question_type "choice | score | noul"
        boolean is_required
    }
    AgentDataType {
        uuid id
        uuid tenant_id
        string name
        string slug
        json schema
        json fields
    }
    DecisionModelProvider {
        uuid id
        uuid tenant_id
        enum vendor_type
        string display_name
        string encrypted_credential "protected; never returned"
        boolean enabled "vendor switch; cascades to models"
    }
    DecisionModelAvailability {
        uuid id
        uuid decision_model_provider_id
        string model_name
        boolean is_disabled
        enum disabled_reason "manual | vendor_cascaded"
    }
    DecisionExecutionResult {
        uuid id
        uuid tenant_id
        uuid decision_tool_id
        json answers "per contract field: value, probabilities, confidence"
        enum outcome "act | confirm | escalate"
        enum status "completed | failed"
    }
    Tenant {
        uuid id
        string name
    }

    Tenant ||--o{ DecisionTool : "scopes"
    DecisionTool ||--o{ DecisionToolQuestion : "contains"
    AgentDataType |o--o{ DecisionTool : "types input of"
    AgentDataType |o--o{ DecisionTool : "legacy output ref (retired)"
    DecisionModelProvider ||--o{ DecisionModelAvailability : "offers models"
    DecisionModelAvailability |o--o{ DecisionTool : "selected by"
    DecisionTool ||--o{ DecisionExecutionResult : "produces"
```

### Security — Key Store & Protected Secrets

Two credential classes coexist: **one-way hashed** (passwords, reset/verification
token digests, API keys, invitation tokens — never reversible) and **reversibly
protected** (OAuth, model, decision, identity-provider, agent-token and
notification credentials — wrapped under a tenant data key; platform email
integration property values are wrapped under the **platform scope**, no tenant
and no tenant parent) and returned only as a *configured* indicator.

```mermaid
erDiagram
    TenantDataKey {
        uuid id
        uuid tenant_id "null = platform scope"
        enum scope "tenant | platform"
        int key_version
        string external_key_generation
        string wrapped_key_material "wrapped only"
        enum status "active | rotating | retired"
    }
    KeyRotationRun {
        uuid id
        uuid tenant_id "null = platform-wide"
        uuid data_key_id "null for platform key re-wrap"
        enum scope "platform_key | tenant_data_key"
        enum status "queued | running | completed | failed | cancelled"
        int total_records
        int processed_records
        int failed_records
        boolean is_dry_run
        string resume_cursor
    }
    Tenant {
        uuid id
        string name
        boolean is_root_tenant
    }
    McpServer {
        uuid id
        uuid tenant_id
        string base_url "no embedded credentials"
        string encrypted_oauth_client_secret "protected; write-only"
        enum status
    }
    McpSession {
        uuid id
        uuid server_id
        string encrypted_oauth_client_secret "protected; write-only"
        boolean requires_reauth
    }
    ModelConfig {
        uuid id
        uuid tenant_id
        string api_base_url "no embedded credentials"
        string encrypted_api_key "single protected home"
        boolean is_active
    }
    DecisionModelProvider {
        uuid id
        uuid tenant_id
        string base_url "no embedded credentials"
        string encrypted_credential "single protected home"
        boolean enabled
    }
    IdentityProviderConfig {
        uuid id
        uuid tenant_id
        string encrypted_client_secret "protected; never echoed"
        boolean is_enabled
    }
    AgentIdentity {
        uuid id
        uuid tenant_id
        string access_token "tenant+record bound envelope"
        string encrypted_refresh_token "tenant+record bound envelope"
    }
    AgentApiKey {
        uuid id
        string key_hash "one-way hash; never encrypted"
        enum status "active | revoked"
    }
    ChannelProperty {
        uuid id
        uuid channel_id
        string encrypted_value "protected at rest"
        boolean is_secret "disclosure only, not a storage claim"
    }
    PlatformEmailIntegration {
        uuid id
        string singleton_key "fixed sentinel; at most one integration"
        enum provider_family "smtp | sendgrid | resend"
        string sender_address
        boolean enabled
    }
    PlatformEmailIntegrationProperty {
        uuid id
        uuid integration_id
        string key "configuration setting name"
        string encrypted_value "protected under the PLATFORM scope; no tenant parent"
        boolean is_secret "disclosure only, not a storage claim"
    }

    Tenant ||--o{ TenantDataKey : "owns (platform scope has no tenant)"
    Tenant ||--o{ KeyRotationRun : "requests"
    TenantDataKey ||--o{ KeyRotationRun : "is renewed by"
    Tenant ||--o{ McpServer : "protects secrets for"
    McpServer ||--o{ McpSession : "has"
    Tenant ||--o{ ModelConfig : "protects secrets for"
    Tenant ||--o{ DecisionModelProvider : "protects secrets for"
    Tenant ||--o{ IdentityProviderConfig : "protects secrets for"
    Tenant ||--o{ AgentIdentity : "protects tokens for"
    AgentIdentity ||--o{ AgentApiKey : "authenticated by (hashed)"
    Tenant ||--o{ ChannelProperty : "protects values for (via channel)"
    PlatformEmailIntegration ||--o{ PlatformEmailIntegrationProperty : "protects values for (platform scope, no tenant)"
```

### Account Lifecycle & Platform Email (platform scope)

The account, its lifecycle requests and the platform mail sender. `PlatformUser`
is tenant-independent; verification and reset requests belong to the account,
and only the verification request carries an **optional** workspace reference
(issue context, `SET NULL`, never proof). The email integration family carries
**no tenant reference at all**.

```mermaid
erDiagram
    PlatformUser {
        uuid id
        string sub "OIDC subject or platform-issued identifier; unique"
        string email "unique; one account per address"
        string display_name
        string password_credential "hashed; absent for federated accounts"
        enum email_status "unverified | verified — sign-in admission gate"
        datetime email_verified_at "null while unverified"
        int credential_version "account-wide session invalidation point"
        datetime password_changed_at
        datetime credential_invalidated_at
        datetime first_seen_at
        datetime last_seen_at
    }
    EmailVerificationRequest {
        uuid id
        uuid platform_user_id
        uuid tenant_id "nullable issue context; SET NULL, never proof"
        string email "address being verified"
        string token_digest "one-way digest; unique"
        enum status "pending | used | expired | superseded | revoked"
        enum request_source "registration | resend | operator_assisted"
        datetime expires_at
        datetime created_at
        datetime consumed_at
    }
    PasswordResetRequest {
        uuid id
        uuid platform_user_id
        string token_reference "keyed digest; never the token"
        enum status "pending | consumed | expired | revoked"
        enum request_source "sign_in_self_service | resend_link | operator_assisted"
        boolean is_superseded
        datetime expires_at
        datetime consumed_at
        datetime revoked_at
        datetime created_at
    }
    Tenant {
        uuid id
        string name
        string slug
        boolean is_root_tenant
    }
    PlatformEmailIntegration {
        uuid id
        string singleton_key "fixed sentinel; at most one integration"
        enum provider_family "smtp | sendgrid | resend"
        string sender_address
        string sender_name
        boolean enabled "operator switch; independent of tenancy"
        datetime last_tested_at
        datetime last_success_at
        datetime last_failure_at
        string last_failure_reason
        uuid updated_by_id
    }
    PlatformEmailIntegrationProperty {
        uuid id
        uuid integration_id
        string key
        string encrypted_value "platform scope; never returned"
        boolean is_secret
    }
    PlatformEmailDelivery {
        uuid id
        uuid integration_id "historical; null once removed"
        enum consumer "registration_verification | password_reset | password_changed | test_send"
        string recipient_address
        string sender_address
        enum status "pending | delivered | failed"
        string error "reason only; never body/link/token/credential"
        uuid platform_user_id "nullable; address may have no account"
        uuid correlation_id "loose reference to the request carried"
        datetime created_at
        datetime delivered_at
    }

    PlatformUser ||--o{ EmailVerificationRequest : "requests verification of"
    PlatformUser ||--o{ PasswordResetRequest : "requests"
    PlatformUser |o--o{ PlatformEmailDelivery : "is the account mail concerns (nullable)"
    Tenant |o--o{ EmailVerificationRequest : "is optional issue context for"
    EmailVerificationRequest |o..o{ PlatformEmailDelivery : "is carried by (loose correlation)"
    PlatformEmailIntegration ||--o{ PlatformEmailIntegrationProperty : "is configured by"
    PlatformEmailIntegration |o--o{ PlatformEmailDelivery : "carries sends for (retained after removal)"
```

**Source**: `backend/app/db/models/platform_user.py`, `backend/app/db/models/email_verification_request.py`, `backend/app/db/models/password_reset_request.py`, `backend/app/db/models/platform_email_integration.py`, `backend/app/db/models/platform_email_delivery.py`

Availability of the platform sender is **derived, never stored** (no status
field): not configured (no row, or `enabled` false) / configured-not-yet-verified
/ working / failing — computed from `enabled` plus the recorded outcome of real
sends. Full rules live in [`modules/tenancy/entities.md`](modules/tenancy/entities.md)
and [`modules/operations/entities.md`](modules/operations/entities.md).

---

## Domain Modules

| Domain | Scope | Module page |
|---|---|---|
| Tenancy | Workspaces, memberships, invitations, audit, per-tenant settings, **tenant data keys + rotation runs**, tenant creation seeding a license from its tier; the **tenant-independent platform account**, its email-verification and password-reset requests, and the **platform email integration** family | [`modules/tenancy/entities.md`](modules/tenancy/entities.md) |
| Licensing & Quota | **Plan tier default limits**, license tiers, quota counters and their resolution order | [`modules/licensing/entities.md`](modules/licensing/entities.md) |
| Identity | Identity providers, principals, super admin, brand/role catalogue | [`modules/identity/entities.md`](modules/identity/entities.md) |
| IAM & Policy | Roles, policy statements, groups, tags, access requests | [`modules/iam/entities.md`](modules/iam/entities.md) |
| MCP Hub | MCP servers/sessions/tools, tool grants, **decision tools + answer contracts** and decision model providers | [`modules/mcp-hub/entities.md`](modules/mcp-hub/entities.md) |
| Skills & SOPs | Skills, tool bindings, SOP steps, A2A permissions | [`modules/skills/entities.md`](modules/skills/entities.md) |
| Agents | Agent types/roles/identities (**provider-backed or built-in**), plans, live tests, clients; registry data types are the single **input + output contract** unit (one-level child references, list fields) — plus [`runtime control & guardrails`](modules/agents/runtime-control.md) and [`Software 3.0 scripting`](modules/agents/scripting.md) | [`modules/agents/entities.md`](modules/agents/entities.md) |
| Workflow Compilation | Script registry, versions, verification, fallback/repair evidence | [`modules/workflow-compilation/entities.md`](modules/workflow-compilation/entities.md) |
| Communication | Conversation sessions/turns, activity state, resume records, interventions | [`modules/communication/entities.md`](modules/communication/entities.md) |
| Operations | Results, decision executions, **tenant** notification delivery (channels, groups, delivery log), **platform-scoped account email delivery** (separate record, no tenant), script execution/mock logs | [`modules/operations/entities.md`](modules/operations/entities.md) |
| Scheduling | Cron schedules and job executions | [`modules/scheduling/entities.md`](modules/scheduling/entities.md) |
| Security | Instance certificates, revocation, token refresh/health, API keys, and the **tenant key store with key rotation runs** | [`modules/security/entities.md`](modules/security/entities.md) |

Each module page opens with its entity-relationship diagram and `**Source**`
line naming the schema files, then entity descriptions and business rules.
