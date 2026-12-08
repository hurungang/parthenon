# Test Plan: License Tier Defaults

## Test Strategy

Backend integration tests (pytest + real Postgres) for defaults seeding, editing, effective-limit resolution and tenant provisioning; frontend component tests (Vitest + RTL) for the license dialog, plan-defaults editor and creation tier. Migration truth is verified against the live database.

## Coverage Areas

| Area | Why critical | What must be proven |
|---|---|---|
| Defaults seeding | Every tier must resolve without manual setup | Three rows exist with free 10/5/100/5, team 50/50/5000/25, enterprise 500/500/50000/100 |
| Defaults editing | Plan limits must be maintainable | One tier updates without touching the others; validation rejects out-of-range values |
| Effective resolution | Limits must never silently resolve to 0 | No licence → free default; license value wins; null → tier default; explicit 0 → 0 |
| New tenant provisioning | Tenants must start with editable limits | Provisioned tenant has an active licence matching its tier defaults |
| Assignment defaults | Omitted values must be filled | Omitted users/agents/executions resolve from the tier; built-in omitted resolves from the tier |
| Console presets | Displayed limits must match applied limits | The dialog prefills from fetched defaults; no hard-coded presets remain |

## Critical Scenarios (WHEN/THEN)

- **S1** WHEN the defaults are first read THEN all three tiers are present with their seeded values.
- **S2** WHEN one tier's defaults are edited THEN that tier changes and the other tiers are unchanged.
- **S3** WHEN a tenant has no active licence THEN effective limits equal the free-tier defaults.
- **S4** WHEN an active licence omits the built-in limit THEN the effective limit equals that tier's default.
- **S5** WHEN an active licence sets the built-in limit to 0 THEN the effective limit is 0.
- **S6** WHEN a tenant is provisioned on the free tier THEN an explicit active licence exists with the free defaults.
- **S7** WHEN a licence is assigned with omitted limits THEN the resolved tier defaults are persisted.
- **S8** WHEN the migration has not been applied THEN a defaults read fails loudly rather than falling back silently.
- **S9** WHEN an administrator opens the plan-defaults editor THEN each tier's current values are shown and saving a changed tier updates it.
- **S10** WHEN an administrator creates a tenant on the team tier THEN the request carries `license_tier: team` and the tenant starts with team defaults.

## Edge Cases & Risks

- Test-database re-seeding: plan defaults are shared rows; tests that edit them must restore them.
- Legacy licences with a null built-in limit must resolve to their tier, not the free tier.
- An explicit `0` must not be treated as “unset”.
- Changing a tier default must not rewrite existing explicit tenant values.
- Concurrent default edits are last-write-wins; the audit event records previous and current values.

## Acceptance Criteria Checklist

- [x] Three tiers seeded and editable
- [x] New tenant seeded from its tier
- [x] Override → tier-default resolution for all four limits
- [x] Explicit 0 preserved
- [x] Existing overrides not rewritten
- [x] Console uses fetched defaults only

## Test File References

- `backend/tests/test_tenant_licensing_quotas.py` — `TestLicenseTierDefaults` (defaults, resolution, provisioning, assignment)
- `backend/alembic/versions/c4d5e6f7a8b9_license_tier_defaults.py` — migration (seeding + backfill)
- `frontend/src/__tests__/TenantLicenseManagement.test.tsx` — license dialog, built-in field, plan-defaults editor, creation tier
- `frontend/src/__tests__/TenantManagementPage.test.tsx` — creation body and defaults mock
