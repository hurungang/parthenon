# Epic PRD: License Tier Defaults

## Epic Overview

Tenant limits (users, agent types, monthly executions, built-in agent identities) were only fully defined once a platform administrator manually assigned a license, and the tenant console carried hard-coded, drifting presets. Plan limits therefore had no single source of truth: a new tenant could end up with no explicit limits, an existing license could carry an empty value, and the console could not set the built-in-identity limit at all. This epic makes plan limits first-class: each tier (free, team, enterprise) has an editable default set, new tenants are seeded from their tier's defaults, and every tenant license remains a directly editable override.

## Business Goals

- Give every commercial tier one canonical, editable set of default limits.
- Seed each new tenant with an explicit, editable license derived from the chosen tier.
- Keep per-tenant overrides first-class: editing a tier default never rewrites an existing tenant's license.
- Remove hard-coded limit presets from the platform console so displayed and applied limits cannot drift.
- Make the built-in agent identity limit editable end-to-end (defaults and tenant overrides).

## Users & Personas

- **Platform Administrator** — defines plan limits and adjusts individual tenants. Needs one place to edit tier defaults and clear per-tenant overrides.
- **Support / Operations** — investigates a tenant hitting a limit. Needs to see the effective limit and whether it comes from the tier default or a tenant override.
- **New Tenant** — receives usable limits immediately, with no manual licensing step.

## User Stories

- As a platform administrator, I want to edit the default limits for each tier, so that new tenants get sensible limits without manual work.
- As a platform administrator, I want a new tenant to be seeded from its tier's defaults, so that its license is explicit and editable from day one.
- As a platform administrator, I want to override limits for one tenant, so that a contract can differ from the plan default.
- As a support engineer, I want to see the effective limit for a tenant, so that I can explain a refusal without guessing.

## Acceptance Criteria

- Free, team and enterprise each resolve a default for users, agent types, monthly executions and built-in agent identities; built-in defaults are 5, 25 and 100 respectively.
- A tenant created without a license receives an active license populated from its tier's defaults.
- A license that omits a limit resolves that limit from the tier default; an explicit `0` for built-in identities still grants none.
- Editing a tier default applies to tenants created afterwards and to licences that do not override the dimension; existing explicit tenant values are not rewritten.
- The platform tenant console can edit all four limits in a tenant license and all four defaults per tier.
- The console no longer carries hard-coded limit presets.

## Out of Scope

- Billing, invoicing or payment integration.
- Automatic tier upgrades based on usage.
- Retroactive rewriting of existing tenant licenses when a default changes.
- Per-tenant custom tiers beyond the three commercial tiers.

## Dependencies & Constraints

- The platform is the only database gateway; defaults and overrides are read and written through Control Center.
- Existing license history keeps supersede semantics: a changed license deactivates the previous active row.
- The built-in identity limit may legitimately be `0`; the other limits must be at least 1.
