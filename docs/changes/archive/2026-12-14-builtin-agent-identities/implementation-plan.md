# Implementation Plan: builtin-agent-identities

## Overview

Add a second identity kind — `built_in` — to the existing `AgentIdentity` principal, carrying no tokens, never expiring, excluded from pass-through authentication but with full permission parity. Then close the three consequences of that kind: a per-tenant built-in identity quota enforced at creation, token-health "not applicable" classification with preflight exclusion, and a save-time credential-requirement guard on agent-type bindings. Existing provider-backed identity behaviour must remain byte-for-byte unchanged.

## Task Checklist

### Phase 1 — Schema, discriminator and migration

- [x] 1.1 — Add the `AgentIdentityKind` enum and `identity_kind` column to `AgentIdentity`
- [x] 1.2 — Add the credential-requirement declaration to `McpSession` and `McpTool`
- [x] 1.3 — Add the built-in identity quota to `TenantLicense` and `QuotaType`
- [x] 1.4 — Write the additive Alembic migration with backfills
- [x] 1.5 — Apply the migration and add a schema-level regression test

### Phase 2 — Identity lifecycle service and API

- [x] 2.1 — Extend the identity Pydantic schemas for the identity kind
- [x] 2.2 — Implement `create_builtin_identity` in the identity service
- [x] 2.3 — Make list/read/update kind-aware without touching token behaviour
- [x] 2.4 — Implement the retire (deprovision) transition
- [x] 2.5 — Harden delete semantics for built-in identities
- [x] 2.6 — Expose create/list/read/update/delete/retire on the identity router
- [x] 2.7 — Refuse token operations on built-in identities

### Phase 3 — Built-in identity quota dimension

- [x] 3.1 — Carry the quota dimension through licensing and effective limits
- [x] 3.2 — Add count/check/ensure for the built-in identity dimension
- [x] 3.3 — Extend the quota contract schemas and usage read model
- [x] 3.4 — Enforce the quota at built-in identity creation
- [x] 3.5 — Cover the quota dimension with unit tests

### Phase 4 — Token health and preflight exclusion

- [x] 4.1 — Classify built-in identities as not applicable in the classifier
- [x] 4.2 — Exclude built-in identities from the dashboard health summary
- [x] 4.3 — Exclude built-in identities from execution preflight targets
- [x] 4.4 — Verify preflight verdict and audit-row behaviour end to end

### Phase 5 — Credential requirement boundary

- [x] 5.1 — Declare credential requirements on MCP session create/update
- [x] 5.2 — Implement the credential-requirement resolver in binding validation
- [x] 5.3 — Enforce the guard on agent-type create and update
- [x] 5.4 — Refuse binding a retired identity to an agent type
- [x] 5.5 — Expose the declaration and identity kind for the management UI

### Phase 6 — Frontend identity surfaces

- [x] 6.1 — Extend frontend types and i18n keys
- [x] 6.2 — Rebuild the identity list with kind, quota strip and kind-aware actions
- [x] 6.3 — Rebuild the create dialog with identity-kind choice and on-demand limitations help
- [x] 6.4 — Add the built-in variant to the identity detail dialog
- [x] 6.5 — Implement retire and delete confirmation flows
- [x] 6.6 — Wire structured quota refusal feedback into the create dialog

### Phase 7 — Frontend binding guard

- [x] 7.1 — Surface credential requirements in the agent type form
- [x] 7.2 — Render the save-time credential refusal
- [x] 7.3 — Label identity kind and hide retired identities in identity pickers

### Phase 8 — Tests

- [x] 8.1 — Backend unit tests for built-in identity lifecycle
- [x] 8.2 — Backend tests for quota, token health and preflight
- [x] 8.3 — Frontend tests for list, create dialog and quota feedback
- [x] 8.4 — Run the full affected suites against a migrated database

### Phase 9 — Documentation

- [x] 9.1 — Update master product, architecture and data-model docs — deferred to `/es-change-update-master`
- [x] 9.2 — Update the token-refresh architecture note — deferred to `/es-change-update-master`
- [x] 9.3 — Record operations notes for the new quota and token-health exclusions

## Phase 1 — Schema, discriminator and migration

**1.1 — Add the `AgentIdentityKind` enum and `identity_kind` column to `AgentIdentity`**
In `backend/app/db/models/agents.py`, add a two-value `AgentIdentityKind` enum (`provider_backed`, `built_in`) next to `AgentIdentityType`. Add `identity_kind` to `AgentIdentity` as a non-null enum column backed by a new native type, with a server default of `provider_backed` so pre-existing and ORM-created-by-legacy-path rows are never kind-less. Annotate every token, realm and refresh attribute as provider-backed-only in the docstring, and note the delete-while-referenced restriction. Leave `AgentIdentityType`, `AgentIdentityStatus`, `AgentRoleIdentity` and `AgentType.identity_id` shape untouched.
**Done when**: importing the model yields an `identity_kind` attribute defaulting to `provider_backed`; `AgentIdentityType` still has its existing four values; no token column changed nullability.

**1.2 — Add the credential-requirement declaration to `McpSession` and `McpTool`**
In `backend/app/db/models/mcp_hub.py`, add a `CredentialRequirement` enum (`platform_held`, `per_identity`, `none`) and a non-null `credential_requirement` column on `McpSession`, defaulting to `platform_held`. Add a nullable `requires_per_identity_credentials` override on `McpTool` where "null" means "inherit from the owning server's sessions". Document in the docstrings that the declaration is written once at configuration time and read by the save-time binding guard, never inferred at run time.
**Done when**: both attributes exist with the described defaults; nothing reads them yet so no behaviour changes; `McpSessionAuthType` is unchanged.

**1.3 — Add the built-in identity quota to `TenantLicense` and `QuotaType`**
In `backend/app/db/models/tenant_license.py` add a nullable `max_builtin_agent_identities` integer to `TenantLicense` (null = not overridden, resolves to the free-tier default; an explicit 0 grants none). In `backend/app/db/models/tenant_quota_usage.py` add `builtin_agent_identities` to the `QuotaType` enum and extend the module docstring to say the dimension is derived live like `users` and `agent_types` (no counter rows). Do not change `TenantQuotaUsage`'s shape.
**Done when**: the enum has four values; the license column is nullable with no default; existing quota counters are unaffected.

**1.4 — Write the additive Alembic migration with backfills**
Create one migration under `backend/alembic/versions/` following `6363bb7ee8c3_phase_10_licensing_quota_schema.py` in style. It must: create the two new enum types idempotently; add `identity_kind` NOT NULL with a `provider_backed` server default and backfill every existing row; add `max_builtin_agent_identities` nullable with no backfill; add `credential_requirement` NOT NULL with a `platform_held` server default and backfill existing sessions from `auth_type` (only `passthrough` becomes `per_identity`; `none` stays `none`; OAuth2 and all other stored-credential types are `platform_held`); add the nullable tool override; and introduce `builtin_agent_identities` as an additive value on the existing `quota_type_enum`, guarded by dialect, in its own statement. No parameterized DDL, correct `down_revision` chain, reversible `downgrade()` except for the enum value (documented, forward-only).
**Done when**: `python -m alembic upgrade head` then `downgrade` then `upgrade` succeeds on Postgres; a fresh row inserted without `identity_kind` reads `provider_backed`.

**1.5 — Apply the migration and add a schema-level regression test**
Apply the migration to the local database, restart the backend, and add a schema test under `backend/tests/db/` asserting the column defaults, nullability and backfill outcome for `agent_identities.identity_kind` and `mcp_sessions.credential_requirement`.
**Done when**: `python -m alembic current` matches the new head; the schema test passes; the backend starts with no ORM/metadata errors.

## Phase 2 — Identity lifecycle service and API

**2.1 — Extend the identity Pydantic schemas for the identity kind**
In `backend/app/schemas/agents.py`, add `identity_kind` to `AgentIdentityRead` and to the create/update payloads with `provider_backed` as the default. Make `realm_name`/`realm_username` optional at the schema level and enforce them as required only for provider-backed creation (a built-in identity supplies only `name`). Remove the duplicated schema definitions in that block so exactly one `AgentIdentityCreate` and one `AgentIdentityUpdate` exist, keeping the existing lowercase/hyphen name constraint.
**Done when**: a create payload with only `name` and `identity_kind: built_in` validates; a provider-backed payload without `realm_name` is rejected with a field-specific message; the read model round-trips `identity_kind`.

**2.2 — Implement `create_builtin_identity` in the identity service**
Add `AgentIdentityService.create_builtin_identity(db, tenant_id, name)` in `backend/app/services/agents/identity_service.py`. It writes an `AgentIdentity` with `identity_kind=built_in`, `status=active`, no tokens, no realm and no credential references, scoped to the resolved tenant. `identity_type` is NOT NULL and unchanged by this change, so the record stores its existing default value only to satisfy the column; the discriminator is `identity_kind` and no product surface reads `identity_type` for a built-in identity. Enforce per-tenant name uniqueness and surface a clear conflict message. Keep `create_identity` (provider-backed) exactly as it is today.
**Done when**: the created record has all token fields null, belongs to one tenant, and a duplicate name in the same tenant is refused; a duplicate name in another tenant is allowed.

**2.3 — Make list/read/update kind-aware without touching token behaviour**
Update `list_identities`, `get_identity` and `update_identity` so the kind is always projected and a built-in identity's token fields are never written — an update of `realm_name`/`realm_username` on a built-in identity is refused rather than silently dropped. Do not add any filtering that hides provider-backed identities.
**Done when**: existing provider-backed CRUD behaviour is unchanged; updating a built-in identity's name and status works; attempting to set realm fields on a built-in identity returns a specific error.

**2.4 — Implement the retire (deprovision) transition**
Add `AgentIdentityService.retire_identity(db, identity_id)` that moves the identity to `deprovisioned`, keeps the row and all role/binding references intact, and is idempotent. Retiring must not delete role assignments and must not release quota.
**Done when**: after retire the identity is still listed with status `deprovisioned`, its role assignments and `AgentType.identity_id` references are unchanged, and a second retire is a no-op.

**2.5 — Harden delete semantics for built-in identities**
Keep `delete_identity` as the single deletion path and its existing referential guard, but make the conflict error for a built-in identity name what must be re-pointed first. Deleting a built-in identity must free its quota slot (the count is derived live, so no counter maintenance) and make the name reusable.
**Done when**: delete is refused with a 409 naming the referencing agent type; after unlinking, delete succeeds, the row disappears, and a new identity with the same name can be created.

**2.6 — Expose create/list/read/update/delete/retire on the identity router**
In `backend/app/api/v1/agents.py`, dispatch create to the built-in path when the payload declares that kind, keep every existing endpoint contract, and add `POST /agents/identities/{identity_id}/retire` returning the updated record. Preserve the current permission dependency (`agent::agents` read/create/update/delete) and the existing 404/409 mappings.
**Done when**: the six operations succeed against a tenant-scoped caller and return 403 for a caller without the resource permission; retire is idempotent.

**2.7 — Refuse token operations on built-in identities**
Make `POST /agents/identities/{id}/refresh-token` and `GET /agents/identities/{id}/reauth-url` return a specific, non-generic refusal for a built-in identity instead of a provider error, so no UI path implies a credential exists. The service-level `refresh_token` and `get_reauth_url` guard as well, not just the endpoint.
**Done when**: both endpoints return a clear 400/409 with a kind-specific message for a built-in identity; the identical calls for a provider-backed identity behave exactly as before.

## Phase 3 — Built-in identity quota dimension

**3.1 — Carry the quota dimension through licensing and effective limits**
In `backend/app/services/tenancy/licensing_service.py` add a `FREE_TIER_MAX_BUILTIN_AGENT_IDENTITIES` constant (free tier = 5), extend `EffectiveLimits` (and its `as_dict`) with the field, resolve it in `get_effective_limits` (explicit license value when set; otherwise the tier's plan default — free 5, team 25, enterprise 100 — with a null license value falling back to the tier default; an explicit 0 grants none), accept it in `assign_license`, include it in the audit detail, and extend `_validate` to accept a non-negative integer.
**Done when**: an unlicensed tenant reports a limit of 5; a licensed tenant with a null value reports its tier's plan default; a licensed tenant with an explicit 0 reports 0; assigning a license persists and audits the value.

**3.2 — Add count/check/ensure for the built-in identity dimension**
In `backend/app/services/tenancy/quota_service.py` add `count_builtin_identities` (live count of the tenant's `built_in` identities, all statuses — retirement keeps the slot, deletion releases it), `check_builtin_agent_identities` returning the existing `QuotaCheckResult`, and `ensure_builtin_agent_identities` raising `QuotaExceededError`. Extend `get_usage` with the limit and the current count, and widen the module's quota-type literal.
**Done when**: the new check is inert when multi-tenancy is off, refuses at the limit with a structured payload, and does not affect the three existing checks.

**3.3 — Extend the quota contract schemas and usage read model**
In `backend/app/schemas/tenant_quota.py` add the new value to `QuotaTypeLiteral` and the new limit/usage fields to `TenantUsageRead`. Keep `QuotaBlockedPayload` shape stable (the frontend renders it generically) and give the built-in dimension a server-side upgrade path message that names connecting the tenant's own provider as well as upgrading.
**Done when**: `GET /api/v1/tenant/usage` serialises the new fields; the existing three-dimension response stays backwards compatible.

**3.4 — Enforce the quota at built-in identity creation**
Call `ensure_builtin_agent_identities` in the create endpoint before any write, using the resolved tenant context exactly as the agent-type gate does, so the existing 403 handler produces the tier/limit/usage/next-step payload and the `quota_exhausted` audit row. Confirm no other endpoint consults the dimension.
**Done when**: creating beyond the limit returns 403 with the structured payload; creating an agent type, inviting a user or launching an execution still succeeds at the built-in limit.

**3.5 — Cover the quota dimension with unit tests**
Extend `backend/tests/test_tenant_licensing_quotas.py` with limit resolution, boundary (limit-1/limit/limit+1), release-on-delete, retention-on-retire and inert-when-tenancy-off cases.
**Done when**: the new cases pass and no existing quota case regressed.

## Phase 4 — Token health and preflight exclusion

**4.1 — Classify built-in identities as not applicable in the classifier**
In `backend/app/services/token_health.py` add a small predicate for "this identity carries tokens" and make `classify_identity_health` short-circuit for a non-token-bearing identity, returning no state rather than `unknown`. Make `compute_identity_state` propagate that. Do not add a new value to the `TokenHealthState` enum and do not touch `classify_session_health`.
**Done when**: a built-in identity yields no health state; every provider-backed classification outcome is identical to today for the same timestamps (existing classifier tests unchanged and green).

**4.2 — Exclude built-in identities from the dashboard health summary**
Make `TokenHealthService.list_identity_states` skip non-token-bearing identities so `GET /api/v1/dashboard/token-health` counts and itemises only provider-backed identities. Leave the MCP session category untouched.
**Done when**: adding built-in identities to a tenant changes neither the expired nor the expiring identity counts, and no built-in identity appears in the itemised list.

**4.3 — Exclude built-in identities from execution preflight targets**
In `resolve_execution_targets`, skip a built-in identity before appending a `PreflightTarget`, so `run_preflight` neither auto-refreshes it nor writes a `TokenHealthCheck` row for it. The target list for a run under a built-in identity is empty, so the verdict stays `proceed`.
**Done when**: a run whose agent type is bound to a built-in identity produces an empty target list, a `proceed` verdict, and zero new audit rows; a run with an expired provider-backed token still returns `blocked`.

**4.4 — Verify preflight verdict and audit-row behaviour end to end**
Confirm `enforce_execution_preflight` and the Communication Hub gate need no change (they consume the verdict, not the targets), and add regression tests proving the empty-target case is not treated as an error and that no "unknown" state is ever persisted for a built-in identity.
**Done when**: the gate proceeds for a built-in identity, blocks for an expired provider-backed one, and the audit table contains no row whose target is a built-in identity.

## Phase 5 — Credential requirement boundary

**5.1 — Declare credential requirements on MCP session create/update**
In `backend/app/schemas/mcp_hub.py` and `backend/app/api/v1/mcp_hub.py`, accept an optional `credential_requirement` on session create/update (and the tool override), deriving `per_identity` from `auth_type` when it is omitted so existing clients keep working, and rejecting token/passthrough sessions that declare `platform_held`. Expose the effective value on the read model.
**Done when**: an OAuth2 session created without the field reads `platform_held` (stored, platform-refreshed credential); a passthrough session reads `per_identity`; an API-key session reads `platform_held`; an existing client payload still validates.

**5.2 — Implement the credential-requirement resolver in binding validation**
In `backend/app/services/agents/binding_validation.py` add `resolve_credential_requirement_violations` which, for a candidate (identity, role, SOP/skill bindings) tuple, resolves the MCP servers reached through the role's sessions and the bound skills, and returns the servers/tools that demand per-identity credentials when the identity is built-in. Return the existing structured `BindingError` shape (new rule value) rather than raising.
**Done when**: a built-in identity with a role whose sessions are all platform-held yields no violations; one bound to a per-identity OAuth server yields a violation naming the server; a provider-backed identity never yields a violation.

**5.3 — Enforce the guard on agent-type create and update**
Call the resolver before the write in `create_agent_type` and `update_agent_type`, returning a 422 with a dedicated detail model (`error` code plus the violating servers and the provider route) so the refusal happens at save time, never mid-run. Apply the same guard on the assistant/management write path so parity holds.
**Done when**: saving an agent type that binds a per-identity-credential server to a built-in identity is refused with the named server; saving the same configuration with a provider-backed identity succeeds; the assistant path returns the same structured error.

**5.4 — Refuse binding a retired identity to an agent type**
Reject `identity_id` pointing at a `deprovisioned` identity on agent-type create and update with a specific message, while leaving already-persisted references untouched so historical runs stay attributable.
**Done when**: a new or updated agent type cannot select a retired identity; existing agent types bound to a since-retired identity still load and are flagged for re-pointing.

**5.5 — Expose the declaration and identity kind for the management UI**
Ensure the agent-type read model and the MCP session read model surface the effective credential requirement, and the identity read model surfaces the kind, so the UI can render the refusal preview and the kind chips without extra calls.
**Done when**: one agent-type GET is enough for the form to know which bound servers require per-identity credentials; one session GET reports its effective requirement.

## Phase 6 — Frontend identity surfaces

**6.1 — Extend frontend types and i18n keys**
In `frontend/src/types/index.ts` add the identity-kind type to `AgentIdentity`, widen the quota payload's quota-type union, and add the new tenant usage fields. Add every new label, helper text, error and confirmation string to `frontend/src/i18n/locales/en.json` under the existing `agents.identities` and `tenant.quota` namespaces — no hardcoded strings.
**Done when**: TypeScript compiles, and no component added in this phase introduces a literal user-facing string.

**6.2 — Rebuild the identity list with kind, quota strip and kind-aware actions**
In `frontend/src/pages/agents/AgentIdentityListPage.tsx` add a kind column (Built-in vs OIDC), a quota strip showing used/limit for the tier with a remaining/limit-reached caption, and kind-aware actions: built-in rows show assign roles, retire (when not deprovisioned) and delete; provider-backed rows keep refresh-token / re-authenticate exactly as today and render no token chip when the identity carries no tokens. Invalidate the identity and tenant-usage queries after every mutation so counts update without a reload.
**Done when**: a newly created built-in identity appears with its kind and increments the strip immediately; a provider-backed identity's token chip and actions are unchanged.

**6.3 — Rebuild the create dialog with identity-kind choice and on-demand limitations help**
In `frontend/src/components/agents/AgentIdentityDialog.tsx` add a two-option choice: connect a provider (existing OAuth popup flow, unchanged) and built-in. The built-in branch shows one unobtrusive information bar titled "Limitations of built-in agent identity" with a help affordance that opens a single dialog containing the factual difference between the two kinds; it must not label either kind evaluation-only or production, and must not present a provider pitch. Include a name field with inline validation for required/length/charset/uniqueness. Follow the Dialog Error Handling Standard (dialog error state, cleared on open/close, alert rendered first in the content).
**Done when**: a built-in identity can be created end to end from the dialog; the OAuth popup flow still works byte-identically; the limitation and provider benefits are visible before the create button is usable.

**6.4 — Add the built-in variant to the identity detail dialog**
In `frontend/src/components/agents/AgentIdentityViewDialog.tsx` render a kind-aware detail: built-in shows a neutral note (no credentials / never expires / no re-authentication), a credentials card reading "not applicable", role assignment, linked agent types with the delete-blocked note, and retire/delete actions. Provider-backed keeps the existing token-health card and re-authenticate action untouched.
**Done when**: both kinds render correctly from the same dialog and no token-health surface is reachable for a built-in identity.

**6.5 — Implement retire and delete confirmation flows**
Add a retire confirmation explaining the Active → Suspended → Deprovisioned outcome, history retention and the re-point requirement, and a delete confirmation that distinguishes the referenced case (blocked, listing the agent types, action to open them) from the unreferenced case (frees a quota slot, name reusable). Wire the existing 409 conflict detail parsing to the delete flow.
**Done when**: retiring keeps the row visible as Deprovisioned; deleting a referenced identity is blocked with a route to the offending agent type; deleting an unreferenced one removes the row and releases quota.

**6.6 — Wire structured quota refusal feedback into the create dialog**
Add the new quota type to `frontend/src/components/tenant/QuotaBlockedAlert.tsx` and render it inside the create dialog so the tier/limit/usage/next-step payload from a 403 is shown in place. Also drive a pre-emptive "limit reached" panel from the tenant usage read so the user is warned before submitting.
**Done when**: a 403 at creation renders the structured quota alert in the dialog; the pre-emptive panel matches the actual remaining count.

## Phase 7 — Frontend binding guard

**7.1 — Surface credential requirements in the agent type form**
In `frontend/src/pages/agents/AgentTypeForm.tsx` show, for the selected identity and role, which bound MCP servers require per-identity credentials, and show the identity kind in the selector labels. Compute it from loaded sessions/servers rather than adding a new endpoint.
**Done when**: an evaluator sees, before saving, that a bound server is incompatible with the selected built-in identity.

**7.2 — Render the save-time credential refusal**
Handle the structured 422 from the backend: a banner naming the server and the requirement, the affected tools where available, and the available remedies (select a provider-backed identity, remove the server, or connect a provider). Clear it on identity change.
**Done when**: saving a conflicting configuration shows the refusal and no agent type is persisted; switching to a provider-backed identity saves successfully.

**7.3 — Label identity kind and hide retired identities in identity pickers**
Update every identity picker reachable from the agent-type surfaces so retired identities are not selectable and each option names its kind.
**Done when**: a deprovisioned identity cannot be chosen anywhere in the agent-type flows and each option shows its kind.

## Phase 8 — Tests

**8.1 — Backend unit tests for built-in identity lifecycle**
Extend `backend/tests/unit/test_agent_identity_service.py` with create (defaults, tenant scoping, duplicate name), update, retire (idempotency, references preserved), delete-blocked and delete-frees-name cases, plus explicit assertions that provider-backed paths are unchanged.
**Done when**: all new and existing cases in that file pass.

**8.2 — Backend tests for quota, token health and preflight**
Extend `backend/tests/test_tenant_licensing_quotas.py` and the token-health suites (`backend/tests/db/test_token_health_schema.py`, `backend/tests/api/v1/test_token_health_api.py`) with: structured 403 shape, unrelated-action non-blocking, not-applicable classification, dashboard exclusion, empty preflight target list and zero audit rows for built-in identities.
**Done when**: the suites pass and a built-in identity never appears in a health count, a target list or an audit row.

**8.3 — Frontend tests for list, create dialog and quota feedback**
Extend `frontend/src/__tests__/AgentIdentityListPage.test.tsx`, `AgentIdentityDialog.test.tsx`, `AgentIdentityViewDialog.test.tsx` and `QuotaBlockedFeedback.test.tsx` with kind rendering, quota strip, built-in creation, quota 403 rendering and the retire/delete confirmations.
**Done when**: `npx vitest run` passes for those files with no console errors about missing i18n keys.

**8.4 — Run the full affected suites against a migrated database**
Apply migrations, run the backend suites and the frontend suite with the JSON reporter, and confirm no regression in provider-backed token health.
**Done when**: backend and frontend suites are green and migration state is at head.

## Phase 9 — Documentation

**9.1 — Update master product, architecture and data-model docs**
**Deferred to `/es-change-update-master`.** When that command runs, apply the update instructions in `architecture.md`, `data-model.md` and `spec-change.md`: `docs/master/product/features/agent-identity.md`, `multi-tenancy.md`, `foundation-platform.md`, `docs/master/architecture/modules/identity.md`, `multi-tenancy.md`, `docs/master/data-model/modules/agents/entities.md`, `licensing/entities.md` and `docs/master/data-model/overview.md`.
**Done when** (under `/es-change-update-master`): every listed file names both identity kinds and the new quota dimension, and no surface implies a built-in identity can authenticate externally.

**9.2 — Update the token-refresh architecture note**
**Deferred to `/es-change-update-master`.** Add the not-applicable exclusion to `docs/master/architecture/modules/token-refresh.md` and the scope note to `docs/master/product/features/token-expiry-alerting.md`.
**Done when** (under `/es-change-update-master`): both docs state that non-token-bearing identities are never classified, never preflighted and never warned about.

**9.3 — Record operations notes for the new quota and token-health exclusions**
Reconcile `docs/changes/builtin-agent-identities/operations.md` (created during proposal) with the implemented behaviour: per-tier plan defaults (free 5, team 25, enterprise 100) with a null licence value resolving to the tier default and an explicit 0 granting none (tenancy-off inert case noted), retirement retaining the slot and deletion releasing it, built-in identities excluded from token health and preflight with zero audit rows, the save-time 422 shapes (`credential_requirement_failed`, `identity_deprovisioned`), the dashboard counts, and the actual log lines emitted by Control Center. Fix any statement that no longer matches; master `docs/master/operations/...` edits remain deferred to `/es-change-update-master`.
**Done when**: the note is complete and consistent with the implemented behaviour.

## Completion Checklist

- [x] All Phase 1–9 tasks are complete (9.1 and 9.2 completed in /es-change-update-master)
- [ ] Identity kind is additive and every pre-existing identity reads `provider_backed`
- [ ] Built-in identities hold no tokens, never expire and have no token-health surface
- [ ] Provider-backed token refresh, health states and warnings are unchanged (verified by existing tests)
- [ ] Quota refusal returns tier, limit, usage and an actionable next step at 403
- [ ] Exhausting the built-in quota blocks no unrelated action
- [ ] Per-identity credential requirements are refused at save time, never mid-run
- [ ] Retire preserves history; delete is blocked while referenced and frees quota when allowed
- [ ] All strings go through i18n; no hardcoded UI text
- [ ] Backend and frontend suites green against a migrated database
- [x] Operations notes reconciled with the implemented behaviour
- [x] Master docs updated — deferred to `/es-change-update-master`
