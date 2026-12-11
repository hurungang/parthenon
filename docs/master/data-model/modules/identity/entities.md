# Identity & Access — Entities

[← Data model overview](../../overview.md)

```mermaid
erDiagram
    Identity {
        uuid id
        uuid tenant_id "tenant-scoped"
        string subject
        string idp_subject
        string email
        string display_name
        enum identity_type
        uuid role_id
        boolean is_active
    }
    Role {
        uuid id
        uuid tenant_id "tenant-owned; legacy global roles migrated into root tenant"
        string name
        enum role_type
        boolean is_active
    }
    Permission {
        uuid id
        string name
        string resource
        string action
    }
    RolePermission {
        uuid id
        uuid role_id
        uuid permission_id
    }
    IdentityProviderConfig {
        uuid id
        uuid tenant_id "per-tenant OIDC binding"
        enum provider_scope
        enum provider_type
        string display_name
        string issuer_url
        string client_id
        string encrypted_client_secret "protected; never echoed on read"
        string scopes
        json claim_mappings
        boolean is_enabled
    }
    IdentityProviderConfigAudit {
        uuid id
        uuid config_id
        string changed_by
        enum change_type
        json changed_fields
        json previous_values
        datetime changed_at
    }
    IdentityProviderSetupState {
        uuid id
        boolean is_setup_complete
        boolean user_provider_configured
        boolean agent_provider_configured
        datetime completed_at
        uuid completed_by
    }
    AgentIdentity {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        enum identity_kind "provider_backed | built_in (kind discriminator)"
        enum identity_type "provider-backed only; principal flavour"
        string realm_name "provider-backed only"
        datetime token_expires_at "provider-backed only"
        datetime refresh_token_expires_at "provider-backed only; AUTHORITATIVE for health when a refresh token exists (expiring ≤7d vs expired). Access-token expiry is fallback only when no refresh token exists; unknown refresh expiry = healthy"
        datetime last_token_refresh_at "provider-backed only"
        enum last_token_refresh_outcome "success | failure (provider-backed only, nullable)"
        enum token_health_state "healthy | expiring | expired | unknown (provider-backed only, computed, nullable)"
        enum status "active | suspended | deprovisioned (both kinds)"
        enum token_status "provider-backed only"
    }
    TokenHealthCheck {
        uuid id
        uuid tenant_id "mandatory; tenant-scoped"
        uuid agent_type_id "execution being preflighted"
        uuid session_id "agent execution session, nullable if blocked pre-submission"
        enum target_kind "agent_identity | mcp_session"
        uuid target_id "polymorphic reference, no DB-level FK"
        enum health_state "healthy | expiring | expired | unknown"
        enum check_outcome "passed | blocked"
        string message
        datetime checked_at
    }

    Identity }o--|| Role : "assigned to"
    Role ||--o{ RolePermission : "grants"
    Permission ||--o{ RolePermission : "is granted via"
    IdentityProviderConfig ||--o{ IdentityProviderConfigAudit : "audits"
    IdentityProviderSetupState ||--o| Identity : "completed_by"
    AgentIdentity ||--o{ TokenHealthCheck : "preflighted as"
```

> **Tenant scoping:** `Identity`, `Role`, `IdentityProviderConfig`, and `IdentityProviderConfigAudit` carry a direct tenant reference. **Per-tenant OIDC, strict containment**: each (tenant, scope) slot holds at most one identity provider (`UNIQUE (tenant_id, provider_scope)`); the legacy shared NULL-tenant slot is retired — existing NULL-tenant rows are adopted into the root tenant, and a credential issued by tenant A's provider is rejected outside tenant A (only exact tenant matching remains). `Permission` remains a **global catalogue** (not tenant-scoped) — grants are tenant-local via roles. `IdentityProviderSetupState` remains platform-level. **Legacy global roles are migrated to the root tenant** (workspace `root`, `is_root_tenant = true`), so every business role is tenant-owned and the **permission containment invariant** holds: grants never cross tenant boundaries; `platform::` grants exist only in the root tenant's role space. Super admin credentials are **environment-variable based** (no entity/table in the current model).

> **Account email verification (cross-reference):** `EmailVerificationRequest` (`backend/app/db/models/email_verification_request.py`) is an account-scoped, tenant-agnostic platform entity documented in the [Tenancy module](../tenancy/entities.md). It is not an identity-provider record and is bound to no IdP configuration; its optional workspace reference is issue context only — never proof, never a query filter.

**Sources**: `backend/app/db/models/identity.py`, `backend/app/db/models/identity_provider_config.py`, `backend/app/db/models/identity_provider_config_audit.py`, `backend/app/db/models/identity_provider_setup_state.py`

| Entity | Description |
|--------|-------------|
| **Identity** | An external principal (user or agent) registered in the platform, linked to a Role that defines its access; `idp_subject` stores the subject identifier from the external IdP. |
| **Role** | A named set of permissions representing a class of principal; type is one of: user, agent, or both. |
| **Permission** | A grantable right to perform a specific action on a named resource within the platform. |
| **RolePermission** | The join record that links a Role to a Permission, establishing what that role is allowed to do. |
| **IdentityProviderConfig** | An OIDC identity provider configuration for user or agent authentication. One provider per **(tenant, scope)** slot — strictly per-tenant, no shared NULL-tenant slot. Supports any OIDC-compliant provider via `oidc_generic`, plus first-class support for Keycloak and Azure EntraID. The client secret is a **protected value bound to the tenant and this record** and is never returned to an API client — configuration reads expose only a *client secret configured* indicator (a stored protected payload is secret material, so the disclosure rule covers ciphertext as well as plaintext). |
| **IdentityProviderConfigAudit** | Immutable audit entry recording every administrative change to an identity provider configuration (create, update, test, delete). Stores a snapshot of previous values for rollback and security review. |
| **IdentityProviderSetupState** | Single-row sentinel tracking whether the initial platform bootstrap is complete, plus per-provider-configured flags for user and agent identity domains. |
| **AgentIdentity** (agent principal) | An agent principal with one of two **kinds** — `provider_backed` (holds OIDC tokens/realm) or `built_in` (token-free, provider-free). Kind is the discriminator; every token/realm attribute is populated for provider-backed identities only. Canonical home: the Agents module. |

---

## User Permissions

```mermaid
erDiagram
    TagDefinition ||--o{ TagValue : "has"
    Role ||--o{ PolicyStatement : "contains"
    PolicyStatement ||--o{ PolicyAction : "includes"
    PolicyStatement ||--o{ PolicyResource : "scopes"
    PolicyStatement ||--o{ PolicyTagCondition : "conditions"
    PlatformUser }o--o{ Role : "assigned via UserRole"
    PlatformUser }o--o{ Group : "member via UserGroup"
    Group }o--o{ Role : "assigned via GroupRole"
    Group }o--|| PlatformUser : "owned by"
    AccessRequestBatch }o--|| PlatformUser : "submitted by"
    AccessRequest }o--|| AccessRequestBatch : "part of"
    AccessRequest }o--o| Group : "assigned to"
    AccessRequest }o--|| PlatformUser : "requested by"

    TagDefinition {
        uuid id
        string key
        string scope
        string resource_type
        string description
        datetime created_at
    }
    TagValue {
        uuid id
        uuid tag_definition_id
        string value
        datetime created_at
    }
    Role {
        uuid id
        string name
        string description
        enum role_type
        datetime created_at
        datetime updated_at
    }
    PolicyStatement {
        uuid id
        uuid role_id
        string effect
        string module "namespace::submodule (e.g., agent::management)"
        datetime created_at
    }
    PolicyAction {
        uuid id
        uuid policy_statement_id
        string action
    }
    PolicyResource {
        uuid id
        uuid policy_statement_id
        string resource_type "namespace::submodule (e.g., integration::mcp_hub)"
        string resource_id
    }
    PolicyTagCondition {
        uuid id
        uuid policy_statement_id
        string tag_key
        string tag_value
    }
    PlatformUser {
        uuid id
        string oidc_sub
        string email
        string display_name
        datetime first_seen_at
        datetime last_seen_at
    }
    UserRole {
        uuid user_id
        uuid role_id
        datetime assigned_at
        string assigned_by
    }
    Group {
        uuid id
        string name
        string description
        uuid owner
        string idp_claim_value
        datetime created_at
    }
    GroupRole {
        uuid group_id
        uuid role_id
        datetime assigned_at
    }
    UserGroup {
        uuid user_id
        uuid group_id
        datetime joined_at
        string join_reason
    }
    AccessRequestBatch {
        uuid id
        uuid submitted_by
        string justification
        datetime submitted_at
    }
    AccessRequest {
        uuid id
        uuid batch_id
        uuid group_id "optional"
        uuid requested_by
        string status
        datetime requested_at
        datetime reviewed_at
        string reviewed_by
        string reviewer_reason
    }
```

> **Module::submodule naming convention**: `PolicyStatement.module` and `PolicyResource.resource_type` use a two-layer namespaced format (`module::submodule`, e.g. `agent::management`). There are three modules: `agent`, `integration`, and `system`. Wildcards are supported: `*::*` matches all, `module::*` matches all submodules within a module. Legacy flat values are no longer accepted — validation is enforced via `ResourceTypeManifest`.

> **Tenant scoping:** `Role`, `PolicyStatement`, `PolicyAction`, `PolicyResource`, `Group`, `AccessRequest`, `AccessRequestBatch`, and `TagDefinition` carry a **mandatory** direct tenant reference (no NULL rows after adoption); `UserRole`, `GroupRole`, `UserGroup`, and `PolicyTagCondition` inherit scope via their parents. **Legacy global roles are migrated to the root tenant** (workspace `root`) at adoption — no global (tenant-less) roles remain. The **containment invariant** applies to every grant, including wildcards: `agent::*`, `module::*`, and `*::*` are shorthand *within* one tenant's role space and never cross tenant boundaries; tag keys resolve only within their owning tenant; `platform::` grants exist only in the root tenant's role space.

**Sources**: `backend/app/db/models/identity.py`, `backend/app/db/models/identity_provider_config.py`, `backend/app/db/models/identity_provider_config_audit.py`, `backend/app/db/models/identity_provider_setup_state.py`, `backend/app/db/models/tag_definition.py`, `backend/app/db/models/tag_value.py`, `backend/app/db/models/role.py`, `backend/app/db/models/policy_statement.py`, `backend/app/db/models/policy_action.py`, `backend/app/db/models/policy_resource.py`, `backend/app/db/models/policy_tag_condition.py`, `backend/app/db/models/platform_user.py`, `backend/app/db/models/user_role.py`, `backend/app/db/models/group.py`, `backend/app/db/models/group_role.py`, `backend/app/db/models/user_group.py`, `backend/app/db/models/access_request_batch.py`, `backend/app/db/models/access_request.py`, `backend/app/db/models/agents.py`, `backend/app/db/models/token_health.py`

| Entity | Description |
|--------|-------------|
| **TagDefinition** | Defines a tag key with allowed values, scope, and optional resource-type constraint for resource tagging. |
| **TagValue** | An allowed value for a tag definition. |
| **Role** | A named permission role; `role_type` distinguishes system-managed roles (immutable) from user-defined roles. |
| **PolicyStatement** | A permission statement belonging to a role; `effect` is allow/deny, `module` uses the `module::submodule` namespaced format (e.g., `agent::management`, `integration::*`, `*::*`) to scope the statement to platform resource types. Legacy flat values are no longer accepted. |
| **PolicyAction** | A specific action permitted or denied by a policy statement. |
| **PolicyResource** | A resource (by namespaced type identifier and optional id) that a policy statement applies to. `resource_type` uses the `module::submodule` format (e.g., `integration::mcp_hub`) or wildcard patterns; `resource_id = "*"` matches all instances. |
| **PolicyTagCondition** | A tag-based condition that further constrains when a policy statement applies. |
| **PlatformUser** | A human user cached from OIDC sign-in; `oidc_sub` is the identity provider subject claim. |
| **UserRole** | Direct role assignment to a platform user (junction). |
| **Group** | A named collection of users; `idp_claim_value` enables automatic membership via IdP group claims. |
| **GroupRole** | Roles assigned to a group, inherited by all group members (junction). |
| **UserGroup** | Membership record linking a user to a group (junction). |
| **AccessRequestBatch** | A user's submission requesting access to one or more groups; holds the shared justification. |
| **AccessRequest** | A single group-access request within a batch; `group_id` is optional — users without permission to view groups submit requests without a group, and administrators assign the group during approval. |
