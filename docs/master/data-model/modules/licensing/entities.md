# Licensing & Quota — Entities

[← Data model overview](../../overview.md)

License-based entitlements and per-tenant quota enforcement. **Plan limits are
data, not constants:** each commercial tier has one editable row of default
limits, every tenant license is an explicit, editable override seeded from its
tier, and the effective limit of a dimension resolves in the order
**license override → tier default → built-in fallback**. Licenses are
assigned/changed/removed only by the platform admin and every change is audited
in `TenantAuditEvent`.

```mermaid
erDiagram
    LicenseTierDefault {
        enum tier "free | team | enterprise — one row per tier; identity is the tier"
        int max_users
        int max_agent_types
        int monthly_agent_executions
        int max_builtin_agent_identities "free 5 | team 25 | enterprise 100"
        uuid updated_by_id "platform user who last edited the tier"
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
        datetime assigned_at
        datetime unassigned_at "null while active"
        boolean is_active "latest active license per tenant wins"
        datetime created_at
        datetime updated_at
    }
    TenantQuotaUsage {
        uuid id
        uuid tenant_id
        enum quota_type "users | agent_types | monthly_executions | builtin_agent_identities"
        datetime period_start "calendar-month bucket start"
        int used_count "incremented at enforcement time"
        datetime created_at
        datetime updated_at
    }
    Tenant {
        uuid id
        string name
        enum status "active | suspended | deleted"
        boolean is_root_tenant
    }

    LicenseTierDefault ||--o{ TenantLicense : "plan default → tenant override (same tier)"
    Tenant ||--o{ TenantLicense : "is entitled by"
    Tenant ||--o{ TenantQuotaUsage : "accumulates quota usage for"
```

**Source**: `backend/app/db/models/license_tier_default.py`, `backend/app/db/models/tenant_license.py`, `backend/app/db/models/tenant_quota_usage.py`

| Entity | Description |
|---|---|
| `LicenseTierDefault` | The canonical default limits for one commercial tier (one row per tier; the tier itself is the identity). Governs the four licensed dimensions: users, agent types, monthly agent executions and built-in agent identities. Seeded by migration, editable by a platform administrator at runtime; `updated_by_id` / `updated_at` record the last edit. A missing row falls back to the built-in plan defaults (free 10/5/100/5, team 50/50/5000/25, enterprise 500/500/50000/100). |
| `TenantLicense` | A tenant's entitlement (tier + the four limits). Limits are optional overrides: a dimension the license carries is the tenant's explicit value, a dimension it omits resolves from that tier's plan default, and built-in identities legitimately resolve to `0` (none). At most one active license per tenant — superseded licenses remain as history (`is_active = false`, `unassigned_at` set); a tenant with no active license runs entirely on its tier defaults. |
| `TenantQuotaUsage` | Per-tenant, per-quota-type usage counter bucketed by calendar month (`period_start`); unique per (tenant, quota_type, period); incremented once per accepted execution at the enforcement point. |
| `Tenant` | Workspace that holds the license and accumulates quota usage (see the tenancy module). |

**Plan-default → license resolution:**

- **Effective limit** = the license's own value when set → that tier's plan
  default → the built-in plan fallback. Resolution is derived per read; no
  resolved value is cached as a second stored copy.
- **New tenant** = provisioning seeds one active license populated from its tier
  plan defaults (default tier `free`), so the tenant starts with explicit,
  editable limits and needs no manual licensing step.
- **Editing a plan default** applies to licenses that do not override that
  dimension and to tenants created afterwards. It never rewrites an explicit
  tenant value, and no license history is retroactively edited.
- Only the built-in identity dimension may resolve to `0` (grants none); the
  other three must be at least `1`.

**Counting representation per quota type:**

- `users` — **derived live**: count of active `TenantUserMembership` rows for the tenant (checked at invite/creation time); no counter row.
- `agent_types` — **derived live**: count of `AgentType` records owned by the tenant (checked at creation time); no counter row.
- `builtin_agent_identities` — **derived live**: count of the tenant's `AgentIdentity` records whose identity kind is `built_in` (checked at identity-creation time in the Control Center database gateway); deleting a built-in identity releases quota immediately; no counter row is required, the enum value exists so the dimension is representable in the usage entity.
- `monthly_executions` — **maintained counter** (`TenantQuotaUsage` row): incremented once per accepted execution at submission acceptance; a new calendar month starts a fresh bucket, so counters reset implicitly and completed/failed executions are never refunded or double-counted.

**Enforcement:** quota checks run in Control Center — user invites, agent-type
creation, built-in identity creation, execution submission and scheduler
dispatch. A blocked action returns the structured quota refusal (tier, limit,
usage, upgrade path); exhausting one dimension never blocks other workspace
actions.
