# Data Model: Built-in Agent Identities

Delta against the current entity model. A **built-in agent identity** is a second
*kind* of agent principal, not a second entity: it is an `AgentIdentity` with no
tokens, no expiry and no credentials, discriminated from provider-backed
identities on the same record. Permission, binding, execution and audit
relationships are unchanged, so nothing new is added to the permission graph.

---

## 1. New Entities

**None.** The design deliberately reuses `AgentIdentity` so that roles, agent-type
bindings and execution/audit history apply with full parity rather than through a
parallel permission path.

---

## 2. Modified Entities

```mermaid
erDiagram
    AgentIdentity {
        uuid id
        uuid tenant_id "mandatory; name unique per tenant"
        string name
        enum identity_kind "provider_backed | built_in (discriminator)"
        enum identity_type "principal flavour; provider-backed only"
        enum status "active | suspended | deprovisioned"
        enum token_status "provider-backed only; empty for built_in"
        datetime token_expires_at "provider-backed only; empty for built_in"
        enum token_health_state "provider-backed only; empty for built_in"
        string realm_name "provider-backed only"
        datetime created_at
        datetime updated_at
    }
    AgentType {
        uuid id
        uuid tenant_id
        string name
        uuid identity_id "either identity kind; re-pointable"
        uuid role_id
        enum input_type
        enum output_type
        boolean is_active
        datetime created_at
        datetime updated_at
    }
    AgentRoleIdentity {
        uuid role_id
        uuid identity_id "any identity kind"
        datetime assigned_at
        uuid assigned_by
    }
    TenantLicense {
        uuid id
        uuid tenant_id
        enum tier "free | team | enterprise"
        int max_users
        int max_agent_types
        int monthly_agent_executions
        int max_builtin_agent_identities "new dimension; free tier = 5"
        boolean is_active
        datetime assigned_at
        datetime unassigned_at
        datetime created_at
    }
    TenantQuotaUsage {
        uuid id
        uuid tenant_id
        enum quota_type "users | agent_types | monthly_executions | builtin_agent_identities"
        datetime period_start
        int used_count
        datetime created_at
        datetime updated_at
    }
    Tenant {
        uuid id
        string name
        boolean is_root_tenant
    }

    Tenant ||--o{ AgentIdentity : "owns"
    AgentIdentity ||--o{ AgentType : "authenticates as (bound identity)"
    AgentIdentity ||--o{ AgentRoleIdentity : "can assume (any identity kind)"
    Tenant ||--o{ TenantLicense : "is entitled by"
    Tenant ||--o{ TenantQuotaUsage : "accumulates quota usage for"
```

### `AgentIdentity` — added identity-kind discriminator

| Field | Change | Notes |
|---|---|---|
| `identity_kind` | **add** enum | Values `provider_backed` and `built_in`. Every existing record is `provider_backed`; the discriminator is the only thing that distinguishes the two kinds. |
| token fields (`token_status`, `token_expires_at`, `refresh_token_expires_at`, `token_health_state`, `last_token_refresh_outcome`, encrypted token references, `realm_name`) | **no change** | Retained and populated for provider-backed identities only. For `built_in` they stay empty, and the product shows no token-health, expiry or re-authentication state. |
| `identity_type` | **no change** | Still describes the principal flavour of a provider-backed identity; it is not the kind discriminator and must not be overloaded for built-ins. |
| `status` | **no change** | `active` / `suspended` / `deprovisioned` already covers the built-in lifecycle, so no extra status value is introduced. |

Business rules:

- A built-in identity holds no tokens, never expires and is never refreshed; it is
  excluded from pass-through authentication to tenant MCP servers and third-party
  APIs (a stated capability limit, not a permission-model difference).
- Roles (`AgentRoleIdentity`), agent-type bindings (`AgentType.identity_id`),
  execution records and audit entries reference both kinds identically — one
  identity → role → permission chain, one history.
- **Deletion is restricted:** an identity may not be deleted while any
  `AgentType` still references it; the tenant retires it through the lifecycle
  status (`suspended` → `deprovisioned`) instead.
- **Deprovisioning an identity already bound** to an agent type leaves the binding
  and its history intact, prevents the identity from being newly bound, and
  requires the agent type to be re-pointed before it can run again.

### `AgentType.identity_id` — binding to either kind

| Field | Change | Notes |
|---|---|---|
| `identity_id` | **semantics widened** | May reference a `built_in` or a `provider_backed` identity. Re-pointing an agent type from a built-in identity to a provider-backed one is the supported transition path to a tenant's own identity provider. |

Business rule: a built-in identity that has been re-pointed away from survives as
an internal historical principal — its role assignments and past execution/audit
entries remain attributable to it. The model therefore keeps the reference
ordinary and does not introduce a "migrated" marker.

### `TenantLicense` — new quota dimension

| Field | Change | Notes |
|---|---|---|
| `max_builtin_agent_identities` | **add** int | Per-tier cap on built-in identities; free tier = 5. Absent/zero means the tier allows none. |

### `TenantQuotaUsage` — new quota dimension

| Field | Change | Notes |
|---|---|---|
| `quota_type` | **add** enum value | New value `builtin_agent_identities` alongside `users`, `agent_types`, `monthly_executions`. |

Business rules:

- The dimension is checked **at creation**, in the single database gateway, so
  every creation path (API, UI, automation) enforces the same cap.
- Counting follows the existing derived-live pattern used for `users` and
  `agent_types` — the live count of the tenant's `built_in` identities — so a
  deletion releases quota immediately and no counter row is required; the enum
  value exists so the dimension is representable in the usage entity either way.
- Exhausting this dimension blocks only built-in identity creation; every other
  workspace action is unaffected.

---

## 3. Removed Entities/Fields

**None.** No column, entity or relationship is dropped. Provider-backed
identities, their token attributes and their token-health behaviour are unchanged,
and `identity_type` keeps its existing values.

---

## 4. Schema File References

`source.schema` = `backend/app/db/models/`.

| Concern | File |
|---|---|
| Identity-kind discriminator, identity lifecycle and agent-type binding | `backend/app/db/models/agents.py` |
| Built-in identity quota dimension on the tenant licence | `backend/app/db/models/tenant_license.py` |
| Built-in identity quota dimension in quota usage | `backend/app/db/models/tenant_quota_usage.py` |

Domain rule on naming: an identity name is unique within a tenant, for both
kinds; a deleted identity's name may be reused.

---

## 5. Master Data Model Update Instructions

| Master file | Update |
|---|---|
| `docs/master/data-model/modules/agents/entities.md` | In the `AgentIdentity` entity block, add `enum identity_kind "provider_backed or built_in"`, mark every token/realm attribute as provider-backed-only, and add a business rule that an identity cannot be deleted while an `AgentType` references it. Add a note under `AgentType` that its bound identity may be either kind and is re-pointable. |
| `docs/master/data-model/modules/licensing/entities.md` | Add `int max_builtin_agent_identities` to `TenantLicense`, extend the `quota_type` enum line with `builtin_agent_identities`, and add the counting-representation bullet (derived live; enforced at identity creation; deletion releases quota). |
| `docs/master/data-model/overview.md` | Update the Agents and Licensing & Quota module scope text to mention the two identity kinds and the built-in-identity quota dimension. No change to the cross-domain relationship map — no new module or entity is added. |

---

## Implementation Notes (for the developer)

**Not part of the domain model.** These are implementation mechanics for the
es-developer agent to carry into the tech spec and implementation plan.

- **Enum-value migration:** `quota_type` is backed by an existing native enum
  type. Adding a value to an already-deployed native enum is not the same as
  adding a nullable column — the value must be introduced explicitly, be additive
  only (no reordering, no removals), and be forward-only in practice, because a
  value cannot be cleanly removed on rollback. Introduce the value before any code
  writes it.
- The new `identity_kind` attribute on an existing, populated entity needs an
  unambiguous default/backfill for pre-existing rows (all `provider_backed`) so no
  identity is ever left without a kind; treat a missing value as
  `provider_backed` on read.
- **Schema-file edits:** on `AgentIdentity` in `backend/app/db/models/agents.py`,
  add the `identity_kind` attribute backed by a two-value enum, annotate the token
  attributes as provider-backed-only, and note the delete-while-referenced
  restriction; `AgentIdentityStatus`, `AgentIdentityType` and
  `AgentType.identity_id` keep their shape. Add `max_builtin_agent_identities` to
  `TenantLicense` and extend the free-tier defaults owned by the licensing
  service. Add `builtin_agent_identities` to the quota-type enum.
