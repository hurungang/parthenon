# Implementation Plan: license-tier-defaults

## Overview

Introduce a per-tier plan-defaults table and service, resolve every license limit as "override → tier default", seed new tenants from their tier's defaults, expose plan-default read/update through the platform API, and replace the console's hard-coded presets with the fetched defaults.

## Task Checklist

### Phase 1 — Persistence and migration

- [x] 1.1 — Add the `LicenseTierDefault` model
- [x] 1.2 — Create the migrations with seed rows, active-license backfill and raise-to-default alignment
- [x] 1.3 — Apply the migration and verify the seeded tiers and backfill

### Phase 2 — Resolution service

- [x] 2.1 — Implement `LicenseTierDefaultsService` (seed, read, audited update, validation)
- [x] 2.2 — Resolve effective limits as license override → tier default
- [x] 2.3 — Accept omitted limits on license assignment and persist resolved values

### Phase 3 — Tenant provisioning and API

- [x] 3.1 — Seed a new tenant's license from plan defaults during provisioning
- [x] 3.2 — Accept `license_tier` on platform tenant creation
- [x] 3.3 — Expose plan-default list/update endpoints
- [x] 3.4 — Resolve a legacy null built-in limit in tenant reads

### Phase 4 — Tenant management console

- [x] 4.1 — Fetch plan defaults and remove hard-coded presets
- [x] 4.2 — Add the built-in identity field and tier seeding to the license dialog
- [x] 4.3 — Add the tenant-creation tier selector
- [x] 4.4 — Add the plan-defaults editor and usage summary

### Phase 5 — Verification

- [x] 5.1 — Backend tests for defaults, resolution and provisioning
- [x] 5.2 — Frontend tests for the license dialog, plan defaults and creation tier
- [x] 5.3 — Run the affected suites and type-check

## Completion Checklist

- [x] Free / team / enterprise defaults are seeded and editable
- [x] New tenants receive an explicit license from their tier
- [x] Omitted limits resolve from the tier default; explicit `0` built-in is preserved
- [x] Existing tenant overrides are not rewritten by a default change
- [x] Console has no hard-coded plan presets
- [x] Backend and frontend suites for the affected areas pass
