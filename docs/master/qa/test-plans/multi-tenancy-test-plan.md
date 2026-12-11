# Test Plan Summary: Multi-Tenancy (multi-tenant-support)

> Master QA record for the completed change `multi-tenant-support`.
> Coverage spans the multi-tenancy areas, scenarios CS-01..CS-47 and edge cases E-01..E-20 recorded in this plan.

## 1. Test Strategy

Multi-tenancy is a platform-mode switch (default **OFF**) with hard security requirements. The strategy is layered so that:

1. **Default-off invariant** — single-tenant behavior is proven unchanged (all existing suites pass unmodified; responses identical).
2. **Real-database schema proof** — migrations verified against real PostgreSQL via `information_schema`, not ORM metadata; negative constraint tests included.
3. **Negative-first isolation** — every cross-tenant attack path must fail closed (404/403, never leaking data) **and** write a security-relevant `cross_tenant_access_denied` audit event.

| Layer | Location | Purpose |
|-------|----------|---------|
| Backend unit (pytest) | `backend/tests/` | Scope filters (`apply_tenant_scope`), PermissionEngine tenant binding, JWT tenant-claim validation, signed header sign/verify, fail-closed resolution, default-off settings cache |
| Backend integration (pytest + real PostgreSQL) | `backend/tests/integration/`, `backend/tests/db/`, `backend/tests/security/`, `backend/tests/agent_runtime/`, `backend/tests/communication_hub/` | Migration verification, adoption idempotency, cross-tenant API flows with audit assertions, AR/CH header verification; fixtures apply `alembic upgrade head` in setup |
| Frontend component (Vitest, JSON reporter per AGENTS.md) | `frontend/src/__tests__/` | Tenant picker, platform route gating, manifest mirror parity for `platform::*`/`tenant::*`, auth store active-tenant state, i18n coverage |
| E2E (Playwright) | `e2e/tests/` | Mocked suites for speed plus **real-backend gated variants** (`.real-backend.spec.ts` convention, no mocks, skip cleanly without live stack/token) |
| Manual / prototype review | change prototype + Phase 9.8 security hardening review against `top_priority_rules` | Three segregated services, agents only in AR, only CC touches DB, agents hold no secrets |

Test data conventions: timestamp-suffixed identifiable names, per-test cleanup via platform delete API or fixture teardown, exactly two tenants (A, B) plus the system tenant.

## 2. Coverage Areas (condensed)

| Area | Summary |
|------|---------|
| 2.1 Default-off regression | No tenant middleware/claims/headers when off; existing suites pass unmodified; stray tenant headers ignored |
| 2.2 Schema & migrations | 7 new tables; nullable indexed `tenant_id` on every direct-scoped entity (~40 tables); join/child tables carry none; reversible migration |
| 2.3 Tenant lifecycle | CRUD + suspend (blocks sign-in, kills sessions) + delete (true deletion, address reusable) + audit events |
| 2.4 Resolution & fail-closed | Single resolution point; unknown/suspended/deleted slugs rejected before feature logic; enumerated exemptions only |
| 2.5 Token/claim & per-tenant OIDC | JWT validated only via resolved tenant's JWKS; claim must match; per-tenant provider registry isolation |
| 2.6 Row-level scoping | Every scoped entity group: lists exclusive, foreign IDs 404, writes contained, audits written; scope at the `get_db` choke point |
| 2.7 Signed header propagation | CC signs, AR/CH verify-only (cannot sign); tamper/replay/unsigned rejected; CH/AR surfaces tenant-bound |
| 2.8 RBAC tenant binding & new resource types | Roles resolve within tenant only; `platform::*`/`tenant::*` registered in both manifests (mirror test mandatory-green) |
| 2.9 Platform admin restrictions | Metadata + aggregates only, never business data; platform audit platform-admin-only |
| 2.10 Frontend tenant UX | Platform console guards; tenant workspace session semantics (one session = one tenant, never persisted) |
| 2.11 Audit & observability | TenantAuditEvents for lifecycle + denials; OTEL tenant attribute when on, absent when off |
| 2.12 Registration, root & licensing/quotas | Atomic registration → root; one-tenant-per-user; root immutability; license lifecycle; 3 quota types with structured feedback |
| 2.13 Systematic entity-isolation sweep | Every model classified; 47 tenant-scoped models probed; `TENANT_AGNOSTIC_REGISTRY` future-leak guard |
| 2.14 Root-tenant platform model | All grants (incl. `*::*`) evaluated within session tenant; `platform::` only in root tenant space; tenancy-off = root-tenant single-tenant behavior |

## 3. Critical Scenario Groups (CS-01..CS-47)

- **Default-off invariant / root-default** (CS-01–CS-03, 2.14 tenancy-off) — switch-off byte-for-byte unchanged behavior; stray headers inert; enable→disable→enable idempotent with no data loss; root-tenant model contains all grants per-tenant.
- **Isolation sweep + registry guard** (CS-44–CS-47, 2.13) — row-level cross-tenant probes across ALL 47 tenant-scoped models (`select` own-row only, `get` → None); every non-scoped model must be in `TENANT_AGNOSTIC_REGISTRY` with a documented strategy — a newly added unclassified model fails the suite (future-leak guard); per-request scope-criteria rebinding (A→B→A) with no stale-criteria replay; platform-user membership-join strategy (CS-44).
- **Claim validation & provider fallback** (CS-14–CS-16) — tenant A tokens rejected at tenant B everywhere; missing/mismatched claims rejected pre-sync; per-tenant OIDC isolation. Related OIDC hardening verified in `backend/tests/test_oidc_provider_fallback.py` (provider fallback chain) and `backend/tests/test_oidc_jit_default_role.py` (JIT default role assignment), plus `backend/tests/test_platform_permission_gating.py` (platform permission containment, 2.14).
- **Signed-header & agent/MCP isolation** (CS-17–CS-20) — AR/CH verify-only signatures; A2A and MCP/API-key paths tenant-bound; no widening path exists.
- **JIT default role & RBAC containment** (CS-21) — roles/wildcards resolve strictly within the request tenant; identical role names across tenants do not collide.
- **Registration / root / licensing / quotas** (CS-26–CS-43) — atomic registration, root protection against every actor (incl. platform admin, audited `root_protection_rejected`), immutable slug / root-only alias; license assign/change/remove with supersede history and immediate free fallback; three quota types enforced with structured tier/limit/usage/upgrade feedback; per-calendar-month execution counter, no double-counting, scheduler dispatch counted at dispatch time (CS-40); quota-bypass attempts rejected (CS-42).
- **Probe bypass / fail-closed** (CS-10–CS-11) — unresolvable tenants rejected before any feature logic; exemption set exact; resolution happens exactly once, conflicts rejected.
- **CRUD slots** (CS-07–CS-09, CS-22–CS-23) — tenant overview CRUD with immediate refresh, duplicate rejection, suspend/resume, delete-and-recreate (true deletion), aggregates-only platform admin surface.

## 4. Test File References (all paths verified present)

### Backend unit (`backend/tests/`)
- `backend/tests/test_tenant_scoping.py` — `apply_tenant_scope` isolation, join-table inheritance, PermissionEngine tenant binding (CS-21), tenant lifecycle service
- `backend/tests/test_tenant_resolution.py` — fail-closed resolution, middleware inertness, bypass enumeration (CS-10)
- `backend/tests/test_tenant_context.py`, `backend/tests/test_tenant_signature.py`, `backend/tests/test_platform_settings_service.py` — context immutability, sign/verify, default-off seeding
- `backend/tests/test_tenant_oidc_isolation.py` — per-tenant registry, claim matrix (CS-14/15/16)
- `backend/tests/test_oidc_provider_fallback.py` — OIDC provider fallback chain
- `backend/tests/test_oidc_jit_default_role.py` — JIT default role assignment
- `backend/tests/test_platform_permission_gating.py` — platform permission containment / root-tenant gating (2.14)
- `backend/tests/test_tenant_registration.py`, `backend/tests/test_tenant_root_protection.py`, `backend/tests/test_tenant_licensing_quotas.py` — CS-26–CS-43
- `backend/tests/test_tenant_user_leak.py` — platform-users membership-filter leak regression (CS-44)
- `backend/tests/test_tenant_isolation_sweep.py` — 52 tests: registry-completeness guard + parametrized probes over all tenant-scoped models (CS-44–CS-46)
- `backend/tests/test_tenant_memberships_invitations.py`, `backend/tests/test_platform_admin_api.py` — invitations, platform CRUD/permission guards

### Backend integration / security
- `backend/tests/db/test_tenant_schema_migration.py` — `information_schema` verification vs real PostgreSQL (downgrade cycle gated behind `PARTHENON_TEST_MIGRATION_CYCLE=1`)
- `backend/tests/integration/test_tenant_adoption.py` — adoption/backfill/idempotency (CS-05/CS-06)
- `backend/tests/integration/test_tenant_quota_scheduler.py` — scheduler dispatch quota consultation (CS-40)
- `backend/tests/security/test_cross_tenant_isolation.py` — per-domain negatives + audit assertions (CS-12/CS-13)
- `backend/tests/agent_runtime/test_tenant_header_verification.py`, `backend/tests/communication_hub/test_tenant_header_verification.py` — AR/CH signed-header verification (CS-17–CS-20)

### Frontend (`frontend/src/__tests__/`)
- `TenantPicker.test.tsx`, `PlatformAdminRoute.test.tsx`, `TenantManagementPage.test.tsx`, `PlatformSettingsPage.test.tsx`, `PlatformAuditPage.test.tsx`
- `TenantWorkspacePages.test.tsx` (settings + onboarding + members, incl. root-only alias edit and license/usage panel)
- `SignUpPage.test.tsx`, `TenantLicenseManagement.test.tsx`, `QuotaBlockedFeedback.test.tsx`
- `ResourceTypeManifestMirror.test.ts` — `platform::*`/`tenant::*` mirror parity (E-14, mandatory green)

### E2E (`e2e/tests/`)
- `single-tenant-regression.spec.ts` — switch-off canary (CS-01/CS-02, CS-29 UI)
- `multi-tenant-lifecycle.spec.ts` — CRUD lifecycle incl. alias-edit/slug-immutability (CS-07/CS-09/CS-32)
- `multi-tenant-login-flows.spec.ts` — suspended/deleted tenant sign-in, org picker, session semantics (CS-24)
- `self-serve-signup.spec.ts`, `quota-enforcement.spec.ts` — registration journey, quota feedback (CS-26–CS-28, CS-34/CS-35/CS-41)
- `multi-tenant-isolation.real-backend.spec.ts`, `self-serve-signup.real-backend.spec.ts` — **gated real-backend variants** (`Real Backend Integration - ...`, no mocks, honest skip without live stack + `E2E_REAL_BACKEND_TOKEN`)

### Verified totals (Phase 10 run, 2026-09-27)
- Backend: 2133 passed / 226 skipped / 0 failed (clean-environment re-run semantics documented in the change test plan)
- Frontend: 1559 passed / 18 skipped (pre-existing) / 0 failed; `tsc --noEmit` clean
- E2E: all mocked suites green; real-backend variants honest-skip without live stack

## 5. Execution Order (per AGENTS.md)

1. `alembic current` → `alembic upgrade head` if pending → restart backend (`parthenon.ps1 restart -Services backend`)
2. Backend unit + integration (real DB) suites
3. Frontend Vitest with JSON reporter (`npx vitest run --reporter=json --outputFile=vitest_results.json`)
4. E2E: `single-tenant-regression.spec.ts` first (canary), then mocked tenant suites, then real-backend variants last
5. Manual Phase 9.8 security hardening review against `top_priority_rules` before sign-off

---

## 6. strict-tenant-isolation Update (2026-10)

Change `strict-tenant-isolation` retired the NULL-tenant shared slot and made tenant containment strict across the data plane. Covered areas: NULL→root adoption migration with NOT NULL enforcement; fail-closed signed `X-Internal-Tenant-*` headers on all internal data-plane routers; system tools (query_result/save_data/get_data/get_output) and notification dispatch strictly tenant-stamped and tenant-filtered; per-tenant MCP slug scoping.

Test files added (all verified present, all paths relative to repo root):

- `backend/tests/integration/_strict_tenant_utils.py` — shared parthenon_test schema/fixture helpers (two-tenant builder, agent type/job builders, NULL-row counters)
- `backend/tests/integration/test_multitenant_auth_chain.py` — per-tenant OIDC provider isolation, tenant-claim binding, signed-header acceptance/fail-closed 401/stale/tampered/mismatched rejections, tenancy-off root binding
- `backend/tests/integration/test_internal_tenant_header_failclosed.py` — 401 on missing/invalid/stale/tampered/partial/mismatched signed headers on every internal data-plane router; root binding when multi-tenancy off; structural enforcement check
- `backend/tests/integration/test_system_tools_tenant_containment.py` — cross-tenant negatives with identical names for query_result/save_data/get_data/get_output/outputs; DB-level tenant stamping; service-level defense in depth
- `backend/tests/integration/test_notification_tenant_dispatch.py` — per-tenant group resolution/dispatch, shared-slot retirement, fail-closed group miss
- `backend/tests/db/test_tenant_adoption_migration.py` — runs the real Alembic chain from scratch on parthenon_test; `information_schema` NOT NULL verification, retired NULL-variant index checks, DB-level negative inserts, upgrade-twice idempotency, downgrade→replay

E2E: N/A — backend-only change, no UI changes; the real-migration-chain integration suite provides the real-backend coverage.

---

## license-tier-defaults Update (2026-12)

Tier limits became maintainable data instead of seeded constants. Three plan-default rows (free, team, enterprise)
are the source for effective-limit resolution and tenant provisioning.

**Behaviour deltas:**
- `LicenseTierDefault` rows are seeded per tier (free 10 users / 5 agent types / 100 monthly executions / 5
  built-in identities; team 50 / 50 / 5000 / 25; enterprise 500 / 500 / 50000 / 100). Editing one tier leaves the
  other two untouched and rejects out-of-range values.
- Effective resolution never silently falls to 0: no active licence → the free tier's defaults; an explicit licence
  value wins; a null licence value → that tier's default; an explicit 0 stays 0.
- Provisioning a new tenant writes an explicit, editable active licence filled from the requested tier's defaults.
  Assigning a licence with omitted limits persists the tier defaults (including the built-in identity limit).
- The tenant console prefills from the fetched defaults — no hard-coded presets remain.

**Critical scenarios:**
- **WHEN** the defaults are read for the first time **THEN** all three tiers are present with their seeded values.
- **WHEN** a tier's defaults are edited **THEN** only that tier changes and existing explicit tenant overrides are
  not rewritten.
- **WHEN** an active licence omits a limit, or sets it to 0 **THEN** the effective limit is the tier default, or 0
  respectively — an explicit zero is never treated as unset.
- **WHEN** a tenant is provisioned on the team tier **THEN** the request carries the tier and the tenant starts with
  team defaults.
- **WHEN** the defaults migration has not been applied **THEN** a defaults read fails loudly rather than falling
  back silently.
- Concurrent default edits are last-write-wins and the audit event records previous and current values.

**Test files (verified present):**
- `backend/tests/test_tenant_licensing_quotas.py` — `TestLicenseTierDefaults` (seeding, single-tier edit, provision
  from defaults, omitted-limit fill, explicit 0).
- `backend/alembic/versions/c4d5e6f7a8b9_license_tier_defaults.py` — seeding + backfill migration
  (followed by `d5e6f7a8b9c0_align_license_tier_defaults.py`).
- `frontend/src/__tests__/TenantLicenseManagement.test.tsx` — licence dialog, built-in field, plan-defaults editor,
  creation tier.
- `frontend/src/__tests__/TenantManagementPage.test.tsx` — creation body and defaults mock.

---

## encrypt-tenant-secrets Update — Tenant Binding (2026-12)

The protection guarantee is tenant-scoped, so it is a first-class isolation dimension. Full coverage lives in
[`secret-protection-test-plan.md`](secret-protection-test-plan.md); the tenancy deltas are:

- A secret encrypted for tenant A fails to decrypt under tenant B, another record, another column or another table,
  with no fallback to plaintext and a secret-free security event recorded.
- NULL-tenant/platform-scope rows decrypt only under the platform scope; tenancy-off and tenancy-on both hold.
- Creating a tenant and adopting existing configuration re-protects adopted secrets under the adopting tenant's key
  (idempotent), and the adopted integrations keep working.
- Per-tenant key rotation touches only that tenant's values; every other tenant's rows and key generations remain
  byte-identical and readable.
- The isolation sweep covers the new key tables automatically: `tenant_data_keys` and `key_rotation_runs`
  carry `tenant_id`, so they are included in the parametrized row-level cross-tenant probes (scoped `select`
  sees only own rows), and the only accepted NULL-tenant key row is the platform-scope one.

**Test files (verified present):**
- `backend/tests/security/test_tenant_secret_boundary.py` — cross-tenant/record/column reuse, platform scope,
  adoption re-protection.
- `backend/tests/services/test_tenant_secret_reprotection.py` — adoption idempotency.
- `backend/tests/services/test_secret_rotation.py` — per-tenant rotation with other tenants untouched.
- `backend/tests/db/test_tenant_secret_encryption_schema.py` — key-table constraints and NULL-tenant platform key.
- Regression: `backend/tests/integration/test_multitenant_auth_chain.py`,
  `backend/tests/security/test_cross_tenant_isolation.py`, `backend/tests/integration/test_database_isolation.py`.

---

## platform-email-integration & workspace-signin Update (2026-12)

Two changes add tenancy dimensions rather than new tenant modes: platform email is a
**platform-scoped (tenant-less)** capability, and sign-in became workspace-aware.

**Platform email — platform scope, not a tenant channel**

- The integration and its credential envelope live under the **platform scope** (null tenant id);
  the delivery record is platform-scoped. No tenant channel, group mapping or notification log row is
  ever created by a platform send — asserted against real rows.
- A **tenant administrator or tenant user** is refused on every integration route (read, save,
  remove, test send, delivery list) with no provider family, sender or key-name detail, and no tenant
  surface lists platform email among its channels.
- The integration resolves the root-tenant context for permission evaluation only; the mail path
  itself reads no tenant setting or credential and succeeds with no workspace context at all.
- Behaviour is identical with `multi_tenancy_enabled` **on and off**: availability, test send, the
  registration gate, sign-in admission, registration verification and reset/change carriage —
  including that a closed gate refuses registration and an unverified account is refused a session in
  both states.
- The verification/reset digest locations are hashed (one-way) and are not envelope-encrypted; the
  only accepted null-tenant key row remains the platform-scope one.

**Workspace sign-in — one session, one tenant**

- Membership resolution is tenant-authoritative: a one-membership account enters directly, a
  multi-membership account chooses, an explicit workspace must be one the user belongs to, and no
  active membership yields the existing no-access outcome (never a silent tenant switch).
- The intermediate selection credential is short-lived and single-purpose and is rejected by every
  protected API; successful selection binds the session to exactly one tenant claim.
- The branded `/<workspace>/login` route resolves the workspace by slug (normalised,
  case-insensitive); unknown or suspended workspaces render a recovery state and platform routes are
  never reachable from a tenant workspace context.
- Dashboard session-health is tenant-contained: a workspace with no MCP servers shows zero token-health
  items even when another workspace has an expired session.
- Registration verification requests carry the workspace (`email_verification_requests.tenant_id`,
  nullable for legacy) so the message and landing page name it; a legacy token-only link derives the
  workspace from the account.
- With tenancy disabled there is no chooser and root-only behaviour is preserved.

**Test files (verified present)**

- `backend/tests/api/v1/test_platform_email_integration_api.py` — platform-scoped CRUD, route ordering, delivery filters, permission-denial leak sweep
- `backend/tests/security/test_platform_email_permissions.py` — tenant admin/user denied via the real permission engine; root platform admin allowed; no tenant channel created
- `backend/tests/api/v1/test_registration_gate.py`, `backend/tests/api/v1/test_signin_admission_gate.py` — gate refusal and admission refusal with no token, tenancy-off parity
- `backend/tests/test_tenant_registration.py` — token-free registration contract, tenancy-off admission, workspace selection and verification-workspace persistence
- `backend/tests/services/test_platform_mail_dispatcher.py` — no `NotificationChannel` / `ChannelProperty` / `NotificationLog` row from a platform send; no tenant resolution
- `backend/tests/services/test_platform_email_availability.py` — scope isolation (null-integration attempts never taint a new integration), resolver agreement
- `backend/tests/core/test_platform_email_secrets.py`, `backend/tests/core/test_secret_registry.py` — null-tenant platform-scope envelope, AAD record binding, digest not envelope
- `backend/tests/db/test_platform_email_schema.py` — singleton/constraint/cascade proof, delivery `integration_id` nulling, grandfathering backfill
- `backend/tests/api/v1/test_workspace_selection_api.py`, `backend/tests/unit/test_platform_account_auth.py` — membership resolution, selection-credential exchange and rejection
- `backend/tests/security/test_token_health_tenant_scope.py` — dashboard session-health containment
- `backend/tests/db/test_email_verification_workspace_schema.py` — nullable workspace on the verification request
- `frontend/src/__tests__/PlatformSettingsPage.test.tsx`, `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` — platform surface + `tenant::identity_providers` mirror parity
- `frontend/src/__tests__/LoginPage.workspace.test.tsx`, `frontend/src/__tests__/VerifyEmailPage.workspace.test.tsx`
- `e2e/tests/platform-email.spec.ts` — tenant-boundary refusal case; `e2e/tests/platform-email.real-backend.spec.ts`
- `e2e/tests/workspace-signin.spec.ts` — branded login, chooser, unknown-workspace recovery
- `e2e/tests/multi-tenant-login-flows.spec.ts` — suspended/deleted tenant sign-in and session semantics (unchanged reference)
