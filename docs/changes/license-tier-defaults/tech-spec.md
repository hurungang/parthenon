# Technical Specification: License Tier Defaults

## Technical Overview

Plan limits become data, not constants. A new `license_tier_defaults` table stores one row per commercial tier with the four governed limits. The licensing service resolves effective limits as **license override → tier default**, and every new tenant receives an explicit active license seeded from its tier. The platform tenants API exposes read/update for the tier defaults and accepts optional limits on tenant license assignment; the tenant management console reads its presets from that API instead of hard-coded constants and can edit both tier defaults and per-tenant overrides.

Existing licences remain valid: a null built-in-identity limit resolves to the tier default, and a migration backfills currently active licences to their tier default.

## Component Breakdown

### LicenseTierDefault (persistence)
One row per tier (`free`, `team`, `enterprise`) carrying `max_users`, `max_agent_types`, `monthly_agent_executions`, `max_builtin_agent_identities`, plus `updated_at` / `updated_by_id`. Seeded by migration; editable at runtime.

### LicenseTierDefaultsService
Owns the built-in plan defaults, idempotent seeding, per-tier reads, and audited updates. `DEFAULT_TIER_LIMITS` is the fallback when a row is missing: free 10/5/100/5, team 50/50/5000/25, enterprise 500/500/50000/100. Updates are validated per dimension and recorded as `platform_setting_updated` audit events.

### TenantLicensingService (changed)
`get_effective_limits` resolves from the tenant's tier defaults when a license is absent, and from the tier default for any dimension a licence does not override. `assign_license` accepts omitted limits, resolves them from the tier defaults, and persists the resolved values so the tenant licence stays an explicit, editable override. A new `assign_tier_default_license` helper seeds a new tenant.

### Tenant provisioning (changed)
`provision_tenant` accepts a `license_tier` (default `free`) and assigns a licence from plan defaults immediately after creating the tenant and its root membership.

### Platform API (changed)
- `GET /api/v1/platform/license-tier-defaults` — list the three tiers' defaults.
- `PUT /api/v1/platform/license-tier-defaults/{tier}` — edit one tier's defaults.
- `POST /api/v1/platform/tenants` accepts `license_tier` and seeds the license.
- `PUT /api/v1/platform/tenants/{id}/license` accepts omitted limits and resolves them from the tier defaults.
- Tenant reads resolve a legacy null built-in limit to the tier default for display.

### Tenant management console (changed)
Fetches plan defaults, derives the licence-dialog presets from them (no hard-coded values), adds the built-in identity field, adds a tier selector to tenant creation, adds a per-tier plan-defaults editor, and shows a usage summary that includes built-in identities.

## API Changes

| Method | Route | Change |
|---|---|---|
| GET | `/api/v1/platform/license-tier-defaults` | **New** — list per-tier defaults |
| PUT | `/api/v1/platform/license-tier-defaults/{tier}` | **New** — edit one tier's defaults |
| POST | `/api/v1/platform/tenants` | Accepts `license_tier`; seeds an explicit license from defaults |
| PUT | `/api/v1/platform/tenants/{tenant_id}/license` | Limits become optional; omitted values resolve from tier defaults |
| GET | `/api/v1/platform/tenants` and `/{id}` | License read resolves a legacy null built-in limit to the tier default |

## Data Access Patterns

- Tier defaults are a three-row table read on limit resolution; resolution is derived, never cached separately.
- Tenant license writes keep supersede semantics (previous active row deactivated) and remain the only per-tenant override path.
- New tenants get one active license row at provisioning time; no counter rows are involved.
- All reads/writes occur in Control Center; no other service touches the database.

## Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `LicenseTierDefault` | model | Per-tier default limits row | `backend/app/db/models/license_tier_default.py` |
| `LicenseTierDefaultsService` | class | Defaults lifecycle: seed, read, audited update | `backend/app/services/tenancy/license_tier_defaults_service.py` |
| `DEFAULT_TIER_LIMITS` | constant | Built-in fallback defaults per tier | `backend/app/services/tenancy/license_tier_defaults_service.py` |
| `TierDefaultLimits` | dataclass | One tier's resolved defaults | `backend/app/services/tenancy/license_tier_defaults_service.py` |
| `get_license_tier_defaults_service` | function | Service singleton accessor | `backend/app/services/tenancy/license_tier_defaults_service.py` |
| `get_effective_limits` | method | Resolves license override → tier default | `backend/app/services/tenancy/licensing_service.py` |
| `assign_license` | method | Accepts omitted limits, persists resolved defaults | `backend/app/services/tenancy/licensing_service.py` |
| `assign_tier_default_license` | method | Seeds a new tenant's license from defaults | `backend/app/services/tenancy/licensing_service.py` |
| `provision_tenant` | method | Accepts `license_tier`; seeds the license | `backend/app/services/tenancy/tenant_provisioning_service.py` |
| `create_tenant` | endpoint | Seeds the tenant license from `license_tier` | `backend/app/api/v1/platform/tenants.py` |
| `list_license_tier_defaults` | endpoint | Lists per-tier plan defaults | `backend/app/api/v1/platform/tenants.py` |
| `update_license_tier_default` | endpoint | Edits one tier's plan defaults | `backend/app/api/v1/platform/tenants.py` |
| `PlatformLicenseDefaultsRouter` | router | `/platform/license-tier-defaults` | `backend/app/api/v1/platform/tenants.py` |
| `getLicenseTierDefaults` | function | Frontend fetch of plan defaults | `frontend/src/api/platformAdminApi.ts` |
| `updateLicenseTierDefault` | function | Frontend update of one tier | `frontend/src/api/platformAdminApi.ts` |
| `TenantManagementPage` | component | Tenant list, license dialog, plan-defaults editor | `frontend/src/pages/platform/TenantManagementPage.tsx` |
| `en` | i18n catalog | Plan-default and license strings | `frontend/src/i18n/locales/en.json` |

## Migration

- `c4d5e6f7a8b9_license_tier_defaults` (parent `ee6af96ab191`) creates the table, seeds the three tiers, and backfills active licences' null built-in limit from their tier. Downgrade drops the table; the data backfill is not reversed.
- `d5e6f7a8b9c0_align_license_tier_defaults` raises any active licence limit that is below its tier's plan default up to that default (never lowers a value). Downgrade is a deliberate no-op.
