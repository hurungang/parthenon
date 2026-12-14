# Test Plan: Built-in Agent Identities

**Change**: `builtin-agent-identities`
**Date**: 2026-12-07
**Status**: Executed — backend 185 passed / 3 skipped (pre-existing), frontend 128 passed / 1 skipped (pre-existing), E2E mocked 6 passed, E2E real-backend 2 skipped without `REAL_API_TOKEN` (2 passed when run live against the dev backend).
**Scope**: `has_db_changes: true`, `has_ui_changes: true`, `has_architecture_changes: true`, `has_operations_changes: true`
**Sources**: [`prd.md`](prd.md) · [`tech-spec.md`](tech-spec.md) · [`data-model.md`](data-model.md) · [`implementation-plan.md`](implementation-plan.md)

---

## 1. Test Strategy

The change adds a second **kind** of the existing `AgentIdentity` principal. The permission graph, role join, agent-type binding, execution logging and audit trail are deliberately reused, so the risk is not a missing feature but **asymmetry**: a second, narrower path sneaking in; a token-health surface still reacting to a token-free record; a quota that drifts because it is counted from a stale source; or a migration that leaves pre-existing rows kind-less.

Five seams carry the risk and therefore the test weight:

1. **Schema truth** — `agent_identities.identity_kind` must exist, be NOT NULL, default/backfill to `provider_backed`, and read as `provider_backed` when absent. The `quota_type` enum value `builtin_agent_identities` must be added additively and be writable. `mcp_sessions.credential_requirement` must be NOT NULL with an auth-type-derived backfill.
2. **Creation without a provider** — a tenant that has configured no identity provider can still create an identity; nothing on the built-in path may touch realm, OAuth or token columns.
3. **Parity** — role assignment, agent-type binding, execution and audit/log history must be identical for both kinds, including identical refusal messages for unentitled bindings.
4. **Non-applicability** — token health must never classify, itemise, preflight or audit a built-in identity, and no UI surface may imply a credential exists.
5. **Boundaries** — the quota (per-tier, live count), delete-while-referenced, retire-not-freeing-quota, save-time credential refusal, and strict tenant containment.

Testing is **assertion-first on observable outcomes**: a passing test must name the HTTP status and structured payload field, the rendered artefact, the database row/`information_schema` value, or the audit/history row that proves the claim. "The dialog renders" is not acceptable evidence for this change.

### 1.1 Test Layers

| Layer | Framework | Location | Covers | Bar |
|---|---|---|---|---|
| Backend unit | pytest | `backend/tests/unit/` | Identity-kind dispatch, token-free creation, name uniqueness, kind-aware update refusals, retire idempotency, token-op refusal | 100% pass; provider-backed branches asserted unchanged |
| Backend API / service | pytest + in-process app + real Postgres | `backend/tests/`, `backend/tests/api/` | Create/list/get/update/delete/retire routes, permission dependency, 404/409/422/403 mappings, structured quota payload, token-op refusal | 100% pass; every refusal asserts its named cause |
| Backend integration (real stack) | pytest + Postgres | `backend/tests/integration/` | End-to-end identity lifecycle with an unconfigured provider, parity chain, preflight verdict, tenant containment | 100% pass; stack-dependent suites skip only when services are absent, and the skip is reported |
| Backend DB / migration | pytest + real Postgres | `backend/tests/db/` | `information_schema` columns, enum values, nullability, server defaults, backfill outcomes, negative constraint inserts, upgrade/downgrade/upgrade | 100% pass against real Postgres |
| Frontend unit / component | Vitest + RTL | `frontend/src/__tests__/` | Kind column/actions, two-mode dialog, quota strip and structured 403, detail dialog token suppression, agent-type credential refusal | 100% pass; run with JSON reporter |
| E2E mocked | Playwright | `e2e/tests/` | Full evaluator journey over `page.route()` mocks, parent-list refresh, retire/delete confirmations | 100% pass |
| E2E real backend | Playwright | `e2e/tests/*.real-backend.spec.ts` | One unmocked built-in-identity create → role → bind → run journey against the migrated database | 100% pass when stack + token provided; skip reported, never silent |
| Manual / exploratory | — | — | Cross-service run under a built-in identity, provider-connected tenant regression walk | Operator sign-off recorded |

### 1.2 Pre-Test Checklist (mandatory — `has_db_changes: true`)

1. The additive Alembic migration is generated, reviewed for `down_revision` chain, enum handling and a reversible `downgrade()` (enum value documented as forward-only).
2. **`python -m alembic current` in `backend/` matches the latest revision** in `backend/alembic/versions/`. If it does not, stop — do not run the suite.
3. **`python -m alembic upgrade head` is run before any test execution**, then `python -m alembic current` is re-checked.
4. Backend services are restarted after migration so ORM metadata is reloaded (`backend/logs/control-center.log` shows no metadata/complaint on startup).
5. The backend session fixture applies `alembic upgrade head` to `parthenon_test`; confirm the test database schema matches the migrated dev schema.
6. Record the head revision id in the test report. Any suite that passes with a 500 from a tenant/identity route is treated as an unapplied-migration failure, not a skip.

### 1.3 Test Data and Isolation Rules

- Identifiable prefixes: `e2e-builtin-<timestamp>`, `e2e-agenttype-<timestamp>`, `e2e-mcp-<timestamp>`.
- Every scenario that writes cleans up (delete or transactional rollback) and the cleanup is asserted, not assumed.
- **Two tenants are required** for every isolation scenario: the root tenant plus a fixture-created second tenant. Cross-tenant assertions drive tenant A's identifiers through tenant B's session and expect 404/absent, never 403-with-data.
- Quota scenarios run at `limit-1`, `limit`, `limit+1` on an unlicensed tenant (free tier = 5) and on a licensed tenant with an explicit value and with a null value.
- No test may assert a stored value was rewritten by read paths. Legacy/no-kind reads compare against the stored value and expect equality.
- The real-backend E2E variant reuses the project convention: it probes liveness, **fails loudly on a 500 from a migration-backed read**, and skips cleanly only when the token/env is absent.

---

## 2. Coverage Areas

### 2.1 Schema and migration truth (blocking)

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| `identity_kind` existence, type, nullability | Every identity must have exactly one kind; a nullable column invites kind-less rows | `information_schema.columns` reports the column non-nullable, enum-typed; `column_default` is `provider_backed` |
| Backfill of pre-existing rows | The table is already populated; a missing value would break every read and quota count | All pre-migration rows read `provider_backed`; a row inserted omitting the column reads `provider_backed` |
| Read-time fallback | Old writers and legacy rows must never surface an empty kind | A record whose value is absent/null is projected as `provider_backed` at the API and service boundary |
| `QuotaType` additive enum value | Adding to a deployed native enum is not a nullable column; a missing value makes writes fail at insert | The enum type contains `builtin_agent_identities` **and** the three pre-existing values, in an additive order; a usage/count path can reference the new value without a cast error |
| Enum negative test | Additive-only means no removals/reorders | A write with a bogus quota-type value is rejected by Postgres; the four valid values persist |
| `max_builtin_agent_identities` nullability | Null is meaningful ("grants none") and must not be coerced to the free default | Column is nullable with **no** default; null persists as null and resolves to 0 for a licensed tenant, 5 only for an unlicensed tenant |
| `mcp_sessions.credential_requirement` | The save-time guard reads this; an undeclared session must not become silently valid/invalid | Column non-nullable, default `platform_held`; backfill maps only `passthrough` to `per_identity`, `none` to `none`, and all stored-credential types (incl. OAuth2) to `platform_held` |
| `mcp_tools.requires_per_identity_credentials` | The override is tri-state; null must mean "inherit" | Nullable with null default; null inherits the owning server's sessions, explicit true/false overrides |
| Downgrade/upgrade cycle | Rollback must not corrupt the deployed enum or leave orphan columns | `upgrade → downgrade → upgrade` succeeds; the documented forward-only enum caveat is the only non-reversed item |

### 2.2 Provider-free creation

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Create with no IdP configured | This is the entire commercial purpose of the epic | With zero enabled identity-provider configs for the tenant, creation returns 201 and the record exists; no provider call is attempted |
| Token-free record | A built-in identity must never imply a credential | All token, refresh, realm and health columns are null/empty after creation and after read |
| `identity_type` not overloaded | Overloading it would corrupt the discriminating contract | The discriminator is `identity_kind=built_in`; no product surface reads `identity_type` for a built-in identity |
| Name uniqueness per tenant | Duplicate names must be refused with a specific message | Duplicate name in the same tenant → conflict with a name-specific message; the same name in another tenant is allowed |
| Input validation | Generic errors break the evaluation journey | Empty name, over-length, illegal charset each rejected with a field-specific message |
| Provider-backed create untouched | The existing OAuth path must be byte-identical | A provider-backed payload without realm fields is still rejected; a full payload still creates and returns the same shape |

### 2.3 Permission parity

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Role assignment | The shared path is the product promise | `AssignRolesToIdentityDialog` flow and `AgentRoleIdentity` join work unchanged; multiple roles assign and unassign |
| Permission resolution | A second permission path would be a governance breach | Identity → role → permission resolution yields identical allowed tools/SOPs/skills for both kinds given the same role |
| Agent-type binding | Binding is how an identity becomes runnable | `AgentType.identity_id` accepts a built-in identity exactly as a provider-backed one; list/detail resolve it |
| Execution | The evaluator must see a real run | A run under a built-in identity completes against a platform-held-credential tool; status, envelope and result are produced |
| Execution log | Auditability is a governance requirement | The run appears in Execution Logs attributed to the built-in identity with the same detail fields |
| Audit history | Traceability must not degrade | Identity create/update/retire/delete and the run produce audit rows naming the identity and tenant |
| Identical refusals | Divergent messaging would signal a second model | An unentitled role/agent-type binding is refused with the same message a provider-backed identity receives |

### 2.4 Quota dimension and lifecycle boundary

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Live count across all statuses | Retirement must retain the slot; a status-filtered count would leak quota | `count_builtin_identities` counts active, suspended and deprovisioned built-ins; provider-backed identities never counted |
| Boundary `limit-1 / limit / limit+1` | Off-by-one either blocks evaluation or over-grants | Creates succeed up to the limit; the next returns 403; usage read reports used/limit correctly |
| Structured 403 content | The PRD requires an actionable message | Payload names tier, limit, used, quota type and a next step that offers **both** upgrade and connect-your-provider |
| Slot release on delete | The upgrade path depends on reuse | After an unreferenced delete, the count decrements, a create succeeds, and the same name is accepted |
| Slot retention on retire | Retiring is not deleting | A retire leaves the count unchanged; at the limit, creating one more still returns 403 |
| Free / licensed / unlicensed resolution | Three different limit sources | Unlicensed → 5; active license with value → that value; licensed with null → 0 (creation refused with the structured payload) |
| Unrelated actions unaffected | The PRD forbids collateral blocking | At the built-in limit, agent-type create, user invite and execution submission still succeed |
| Tenancy off | The check must be inert, not absent by accident | With multi-tenancy disabled the dimension resolves against the root tenant and behaves as the single-tenant case |

### 2.5 Retire, delete and history

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Delete blocked while referenced | Silent orphaning would break attribution and runs | DELETE on a referenced identity → 409 naming the referencing agent type(s) and what must be re-pointed; no row removed |
| Delete succeeds after unlink | The lifecycle must terminate cleanly | Re-point the agent type, delete → 204; row gone from list and detail 404; quota slot freed |
| Retire semantics | Retire is the safe, history-preserving path | Retire → status `deprovisioned`; row remains listed; roles and `AgentType.identity_id` references unchanged; execution/audit history still resolves |
| Retire idempotency | Double-submit must not error | Second retire returns the same deprovisioned record with no side effects |
| Retired cannot be newly bound | A retired identity must not become a live principal again | Create and update agent type with a deprovisioned `identity_id` → refused with a kind/status-specific message; already-persisted bindings still load and are flagged for re-pointing |
| Provider-backed unaffected | No collateral lifecycle change | Deleting/retiring a built-in identity leaves every provider-backed identity, its token state and its bindings untouched |

### 2.6 Token health, dashboard and preflight exclusion

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Single predicate | One predicate is the only way to keep four call sites consistent | The token-bearing predicate returns false for built-in, true for provider-backed |
| Classifier | A built-in identity must never be classified | Classifier returns **no state** (never `unknown`); `compute_identity_state` propagates "not applicable" |
| Dashboard summary | Counts and itemisation must exclude built-ins | Adding built-ins changes neither expired nor expiring identity counts; no built-in appears in the itemised list; MCP session category untouched |
| Preflight target list | A target implies a credential | Resolving targets for a built-in-bound run yields an **empty** list |
| Preflight verdict | The gate must proceed, not block | Empty target list → `proceed` verdict; the Communication Hub gate is unchanged and does not error on empty |
| Zero audit rows | An audit row is evidence of an evaluated target | No `TokenHealthCheck` row is written whose target is a built-in identity; row count before/after is equal |
| UI "not applicable" | The evaluator must not be asked to fix a token | List shows no token chip; detail shows credentials "not applicable / never expires / no re-authentication"; `getIdentityTokenStatus` is never rendered |
| Token-op refusal | No route may imply a credential exists | Refresh-token and reauth-url on a built-in → kind-specific refusal (not a provider error); the same calls on a provider-backed identity behave exactly as before |

### 2.7 Credential requirement boundary (save-time refusal)

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Session declaration defaulting | Existing clients must keep working | `passthrough` session created without the field reads `per_identity`; OAuth2 and API-key read `platform_held`; explicit value is honoured and validated |
| Tool override inheritance | Tri-state must resolve deterministically | Null override inherits the owning server's sessions; explicit true/false overrides |
| Resolver for a platform-held role | Removing the guard would block evaluation | Built-in + role whose sessions are all platform-held → no violations |
| Resolver for a per-identity server | This is the explicit refusal the PRD requires | Built-in + role/skill reaching a per-identity OAuth server → violation naming the server |
| Provider-backed never violated | No false refusals | The same configuration with a provider-backed identity yields no violation and saves |
| Save-time 422 shape | Refusal must be before the run, not mid-run | Create/update agent type returns 422 with a dedicated credential-requirement detail naming the server, the requirement and the provider route; **no** agent type row is written |
| Actionable message | A generic 422 would not help the evaluator | Detail names the violating server and offers remedies: select a provider-backed identity, remove the server, or connect a provider; the UI banner clears on identity change |
| Assistant/management parity | The convention mandates parity across write paths | The management/assistant write path returns the same structured error for the same candidate binding |

### 2.8 Cross-tenant isolation

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Identity containment | A shared identity would be a trust breach | A built-in identity created in tenant A is absent from tenant B's list, 404 on direct id fetch, and not resolvable in a tenant B session |
| Binding refusal across tenants | Cross-tenant binding is the concrete leak vector | Tenant B cannot bind tenant A's built-in identity to its agent type → 404/refused, never a successful bind |
| Quota containment | A shared count would over- or under-grant | Tenant A's built-ins do not consume tenant B's quota; each tenant's usage read reflects only its own rows |
| Token health containment | Aggregates must not leak | Tenant B's dashboard summary never counts tenant A's identities; no built-in appears cross-tenant |
| Audit/log containment | History must not leak | Tenant A's identity name/executions are not visible in tenant B's logs or audit reads |

### 2.9 No regression

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Provider-backed token refresh | The epic must be invisible to connected customers | Refresh writes the same token fields, refreshes expiry, and audits identically; no new kind check alters the outcome |
| Expiry classification and alerts | A silent change would drop customers' remediation | `healthy/expiring/expired` outcomes are byte-identical for the same timestamps; dashboard counts unchanged; `token-expiry` preflight still blocks an expired provider-backed token |
| Re-auth flow | Existing remediation must remain reachable | `reauth-url` and in-place re-auth still work and clear `requires_reauth`/`last_refresh_error` |
| Human identities | Out of scope, must be untouched | Login, permissions and group claims unchanged; no human surface gained a kind selector |
| Existing identity CRUD | The shared lifecycle is easy to break | Existing provider-backed create/list/get/update/delete tests pass unchanged |

### 2.10 Frontend surfaces

| Area | Why it is critical | What the tests must prove |
|---|---|---|
| Kind column and actions | Users must distinguish at a glance and get the right actions | Built-in rows show kind + assign-roles/retire/delete and no token chip; provider-backed rows show the unchanged refresh/re-auth actions |
| Two-mode create dialog | The limitation must be discoverable, not intrusive | A single "Limitations of built-in agent identity" bar is visible; its help affordance opens one dialog with the factual difference; no evaluation/production labelling; OAuth flow unchanged |
| Parent-list refresh | Stale tables are the recurring bug class | Create/update/retire/delete invalidate identity and tenant-usage queries; the list and quota strip update with **no page reload** |
| Quota strip and 403 alert | Pre-emptive and reactive feedback both required | Strip shows used/limit for the tier; a 403 renders the structured `QuotaBlockedAlert` inside the dialog, cleared on open/close |
| Confirmations | Destructive actions need explicit wording | Retire confirmation explains Active→Suspended→Deprovisioned and history retention; delete confirmation distinguishes blocked (lists agent types, route to them) from unblocked (frees slot, name reusable) |
| Detail dialog | No token surface for built-ins | Built-in variant shows evaluation banner + credentials "not applicable"; provider-backed token card unchanged |
| Picker hygiene | Retired identities must not be selectable | Retired identities are absent/disabled in every agent-type identity picker; options show kind |
| i18n | Convention: no hardcoded UI text | All new strings resolve through `t()`; no missing-key console warnings in the suites |

---

## 3. Critical Scenarios (WHEN/THEN)

### 3.1 Provider-free creation and parity

- **S1 — Create with no identity provider configured.** WHEN a tenant admin whose tenant has zero enabled identity-provider configs submits a built-in identity with only a name, THEN the identity is created (201) and appears in the list with kind Built-in, and no token, realm or OAuth field is populated anywhere in the record.
- **S2 — Evaluate the full journey with no provider.** WHEN that identity is assigned an agent role, bound to an agent type, and that agent type is run against a tool using platform-held credentials, THEN the run completes and produces a result without any provider interaction.
- **S3 — Duplicate name.** WHEN a built-in identity name already exists in the tenant, THEN creation is refused with a specific name-conflict message inside the dialog and no partial record is written.
- **S4 — Permission parity.** WHEN a built-in identity and a provider-backed identity hold the same role, THEN permission resolution yields the same allowed tools/SOPs/skills and the same refusal message for an unentitled binding.
- **S5 — Log and audit parity.** WHEN an agent bound to a built-in identity runs, THEN the execution appears in Execution Logs and audit history attributed to that identity with the same detail a provider-backed identity would show.
- **S6 — Parent list refresh.** WHEN a built-in identity is created or updated from the dialog, THEN the identity list and its quota strip reflect the change immediately, with no page reload.

### 3.2 Quota boundary

- **S7 — At the limit.** WHEN a tenant has exactly `limit` built-in identities and creates one more, THEN creation is refused with 403 and the structured payload states tier, limit, used count and a next step offering upgrade **and** connect-your-provider.
- **S8 — Below the limit.** WHEN usage is `limit-1`, THEN creation succeeds and the usage read reports the incremented count.
- **S9 — Deletion frees the slot.** WHEN an unreferenced built-in identity is deleted, THEN the live count decrements, a new creation succeeds, and the freed name is accepted.
- **S10 — Name reuse after delete.** WHEN a built-in identity is deleted and a new one is created with the same name, THEN creation succeeds — proving the deletion was real and not a hidden record.
- **S11 — Retire does not free the slot.** WHEN a built-in identity is retired, THEN the count is unchanged and, at the limit, creating one more still returns the structured 403.
- **S12 — Unrelated actions unblocked.** WHEN the built-in quota is exhausted, THEN agent-type creation, user invitation and execution submission all still succeed.
- **S13 — Licensed tenant with no value.** WHEN an active license has a null built-in limit, THEN the resolved limit is 0 and the first creation is refused with the structured payload (not silently allowed).

### 3.3 Lifecycle: delete refused, retire preserves, retired not bindable

- **S14 — Delete refused while referenced.** WHEN an identity is still referenced by an agent type, THEN DELETE returns 409 naming the referencing agent type(s) and what must be re-pointed, and the identity remains.
- **S15 — Delete after re-point.** WHEN the agent type is re-pointed and delete is retried, THEN the identity is removed from the list and detail returns 404.
- **S16 — Retire succeeds and preserves history.** WHEN a built-in identity with roles and past runs is retired, THEN it stays listed as Deprovisioned, its role assignments and agent-type reference remain, and its execution and audit history still reconcile to it.
- **S17 — Retire is idempotent.** WHEN retire is submitted twice, THEN the second call returns the same deprovisioned record with no side effects.
- **S18 — Retired cannot be newly bound.** WHEN an agent type is created or updated selecting a deprovisioned identity, THEN the write is refused with a status-specific message; an existing agent type already bound to the now-retired identity still loads and is flagged for re-pointing.
- **S19 — Retire does not disturb provider-backed identities.** WHEN a built-in identity is retired or deleted, THEN every provider-backed identity keeps its token state, health and bindings unchanged.

### 3.4 Token health, dashboard and preflight exclusion

- **S20 — Not applicable.** WHEN a built-in identity exists, THEN its token-health classification is "not applicable" (no state, never `unknown`), the dashboard summary excludes it from counts and items, and its list/detail surfaces show no token chip, expiry or re-auth action.
- **S21 — Preflight proceeds with no targets.** WHEN a run is preflighted for an agent type bound to a built-in identity, THEN the target list is empty, the verdict is `proceed`, and the Communication Hub gate does not error.
- **S22 — Zero token-health audit rows.** WHEN that preflight runs, THEN the token-health audit table row count is unchanged and no row targets a built-in identity.
- **S23 — Token operations refused.** WHEN refresh-token or reauth-url is invoked for a built-in identity, THEN both are refused with a kind-specific message; the same calls for a provider-backed identity behave exactly as before.
- **S24 — Expired provider-backed still blocks.** WHEN a run is preflighted for an expired provider-backed token, THEN the verdict is `blocked` — the empty-target change did not weaken the gate.

### 3.5 Credential requirement boundary

- **S25 — Save-time refusal.** WHEN an agent type is saved binding a built-in identity to a role or skill that reaches a per-identity-credential server, THEN the write is refused with 422 and no agent type row is persisted.
- **S26 — Actionable refusal.** WHEN that refusal is rendered, THEN the message names the violating server and the per-identity requirement and offers the remedies: choose a provider-backed identity, remove the server, or connect the tenant's provider; the banner clears when the identity changes.
- **S27 — Platform-held role allowed.** WHEN the built-in identity's role reaches only platform-held-credential servers, THEN the save succeeds and the run proceeds normally.
- **S28 — Provider-backed equivalent saves.** WHEN the same configuration uses a provider-backed identity, THEN no violation is raised and the save succeeds.
- **S29 — Assistant parity.** WHEN the same conflicting binding is attempted through the assistant/management write path, THEN the same structured refusal is returned.

### 3.6 Cross-tenant isolation

- **S30 — Never visible.** WHEN a built-in identity exists in tenant A, THEN tenant B's list does not contain it and a direct fetch by id in tenant B returns 404.
- **S31 — Never bindable.** WHEN tenant B attempts to bind tenant A's built-in identity to its agent type, THEN the write is refused and no cross-tenant reference is stored.
- **S32 — Quota and health containment.** WHEN two tenants each hold built-ins, THEN each tenant's usage read and dashboard summary reflects only its own rows.

### 3.7 Schema verification (backend integration)

- **S33 — Discriminator present and backfilled.** WHEN `information_schema.columns` is queried for `agent_identities.identity_kind`, THEN the column is non-nullable, enum-typed, defaults to `provider_backed`, and every pre-existing row reads `provider_backed`.
- **S34 — New quota dimension is real.** WHEN the `quota_type` enum is inspected, THEN `builtin_agent_identities` is present alongside the three pre-existing values; WHEN a usage/count path references it, THEN no cast/insert error occurs.
- **S35 — Negative enum test.** WHEN a write supplies an unknown quota-type value, THEN Postgres rejects it; the four valid values persist.
- **S36 — License nullability semantics.** WHEN a license is created without a built-in limit, THEN the column is null on read and resolves to 0 for a licensed tenant (and 5 only for an unlicensed tenant) — the null was not silently converted.
- **S37 — Credential-requirement backfill.** WHEN existing sessions are inspected after migration, THEN `passthrough` sessions read `per_identity`, and `none` / OAuth2 / API-key / bearer / basic sessions read `none` or `platform_held` respectively, and the tool override is null by default.
- **S38 — Migration cycle.** WHEN `upgrade → downgrade → upgrade` is executed, THEN it succeeds end to end, with the documented forward-only enum caveat the only non-reversed item.

### 3.8 No regression

- **S39 — Provider-backed refresh unchanged.** WHEN a provider-backed token is refreshed, THEN the same token fields, expiry and audit entries are written as before the change.
- **S40 — Expiry states and alerts unchanged.** WHEN the same timestamps are classified post-change, THEN healthy/expiring/expired outcomes and dashboard counts are identical to the pre-change baseline.
- **S41 — Human identities unchanged.** WHEN a human user signs in and exercises permissions/groups, THEN behaviour is identical and no identity-kind surface is introduced.
- **S42 — Existing identity CRUD unchanged.** WHEN the provider-backed create/list/get/update/delete suite runs, THEN it passes without modification to its asserted semantics.

### 3.9 E2E — Real Backend Integration - builtin agent identities

- **S43 — Unmocked evaluator journey.** WHEN the suite runs against the live backend and migrated database with no route mocking, and an unconfigured-provider tenant creates a built-in identity, assigns it a role, binds it to an agent type, and runs it, THEN each step returns the real status (201/200) with the real persisted record, and the identity appears in the real list with kind Built-in and a token-free detail.
- **S44 — Real quota and delete semantics.** WHEN the real-backend suite creates built-ins to the free-tier limit and beyond, THEN the over-limit create returns the real structured 403, and a real delete frees a real slot that a subsequent real create reuses.
- **S45 — Migration-backed read fails loudly.** WHEN a migration-backed identity read returns 500, THEN the suite fails with an explicit "migration not applied — run `alembic upgrade head`" error rather than skipping.

---

## 4. Edge Cases & Risks

| # | Risk / edge case | Why it matters | Mitigation in tests |
|---|---|---|---|
| R1 | Nullable-by-accident `identity_kind` | Any legacy writer creates a kind-less row | `information_schema` nullability assertion + omit-column insert test + read-time fallback test |
| R2 | Enum value added in a transaction that already touched the type | Postgres errors ("unsafe use of new value") | Upgrade/downgrade/upgrade cycle; separate-statement enum test |
| R3 | Quota counted from a status-filtered or counter row | Retire would free a slot the PRD says it must not | Count across all statuses; retire-retains and delete-releases boundary tests |
| R4 | Quota counted across tenants | Over-grant or wrong refusal | Two-tenant usage read comparison |
| R5 | Race: two concurrent creates at `limit-1` | Both could pass a non-atomic check | Concurrency test expecting at most one success and the structured 403 for the loser |
| R6 | `identity_type` overloaded as the discriminator | Breaks provider-backed reads and reporting | Assertions that provider-backed rows keep all four `identity_type` values and built-ins never surface theirs |
| R7 | A token-health surface inferred from null timestamps | Built-ins would show "unknown"/"expired" | Explicit "not applicable" assertions on classifier, dashboard, list and detail; `unknown` never persisted |
| R8 | Preflight treats an empty target list as an error | Evaluation run would be blocked | Empty-target `proceed` test + gate regression test |
| R9 | Audit row written before the skip | Evidence of an evaluated credential for a token-free identity | Row-count equality and target-identity query |
| R10 | Delete blocked by a stale reference read | Wrong 409 or wrong success | Delete-while-referenced then re-point then delete sequence |
| R11 | Retire frees the name or the slot | Contradicts the PRD distinction | Retire-then-create-same-name must fail; count unchanged |
| R12 | Save-time guard only on create, not update | Conflict sneaks in via edit | Both create and update refused, plus the assistant path |
| R13 | Guard resolves nothing when a skill adds servers | A per-identity server reached only via a bound skill is missed | Resolver test covering role sessions **and** bound skills |
| R14 | Explicit `credential_requirement` contradicts `auth_type` | Undeclared incompatibility at run time | Validation rejects token/passthrough sessions declaring `platform_held` |
| R15 | Migration backfill misses sessions created during deploy | Newly invalid config | Backfill assertion + default-on-insert test |
| R16 | Cross-tenant bind succeeds via a direct id | Hard trust breach | Tenant B bind attempt must be refused; direct fetch 404 |
| R17 | Parent list not invalidated after retire/delete | Stale UI is the recurring bug class | Mutation-then-no-reload assertions in component and E2E layers |
| R18 | Quota 403 rendered as a generic error | The message is the upgrade path | Structured alert inside dialog; cleared on open/close |
| R19 | Provider-backed regression from a shared code path | The epic must be invisible to customers | Existing token-refresh/expiry/alerts suites run unmodified; explicit pre/post baseline comparison |
| R20 | Real-backend suite silently skipped on a 500 | Migration issues ship undetected | 500 is a hard failure, not a skip; skip only on absent token/unreachable host |
| R21 | Test data leaking between quota scenarios | Flaky boundaries | Timestamped names + asserted cleanup per scenario |

---

## 5. Acceptance Criteria Checklist

Each PRD acceptance criterion maps to at least one scenario; a criterion is only "pass" when **all** layers (backend unit, backend API, DB integration, frontend, E2E, E2E real backend) are green.

| # | PRD acceptance criterion | Scenarios | Layers required |
|---|---|---|---|
| AC1 | Tenant with no provider can create → assign role → bind → run successfully | S1, S2, S43 | API, integration, E2E, real backend |
| AC2 | Creation shows a single limitations bar with an on-demand factual difference dialog, and does not label either kind evaluation-only or production | S1, S6 | Frontend, E2E |
| AC3 | A route to provider configuration is available at creation without being presented as a directive | S1 | Frontend, E2E |
| AC4 | Identity list distinguishes built-in from provider-backed at a glance | S6 | Frontend, E2E |
| AC5 | Built-in identity can be assigned roles and bound to agent types with no reduced capability | S4, S5 | Unit, API, integration, E2E |
| AC6 | Permission resolution follows the same identity → role → permission chain | S4 | Unit, API, integration |
| AC7 | Built-in identity appears in execution logs and audit history with the same detail | S5, S16 | API, integration, E2E |
| AC8 | Unentitled role/agent-type use refused with the same message as provider-backed | S4 | Unit, API |
| AC9 | Holds no tokens, never expires, no refresh/re-auth/token-health warning anywhere | S20, S23, S33 | DB, API, frontend, E2E |
| AC10 | Platform-held-credential tools run normally under a built-in identity | S2, S27, S43 | Integration, E2E, real backend |
| AC11 | Per-identity-credential requirement refused up front with an explanation before the run | S25, S26, S29 | API, frontend, E2E |
| AC12 | Creating beyond the tier limit refused with tier, limit, usage and next step | S7, S13, S44 | API, frontend, E2E, real backend |
| AC13 | Quota message is actionable, not generic | S7, S26 | API, frontend, E2E |
| AC14 | Exhausting the quota blocks no unrelated workspace action | S12 | API, integration |
| AC15 | Invalid input (duplicate name, empty required field) rejected specifically | S3 | API, unit, frontend |
| AC16 | Created identity appears in the list immediately with correct details | S6 | Frontend, E2E |
| AC17 | Counts and summaries reflect the new identity without a page reload | S6, S9 | Frontend, E2E |
| AC18 | Editing opens pre-filled, saves, and the list reflects it without reload | S6 | Frontend, E2E |
| AC19 | Retire and delete both confirm; delete removes + frees slot + frees name and is refused while referenced; retire keeps Deprovisioned + history and blocks new binding | S10, S11, S14, S15, S16, S18 | Unit, API, DB, frontend, E2E |
| AC20 | After delete, same-name creation succeeds and quota in use is released | S9, S10 | API, integration, E2E |
| AC21 | Delete-while-referenced explains what must be re-pointed; retire always available | S14, S16 | API, frontend, E2E |
| AC22 | Deleting/retiring a built-in identity does not disturb provider-backed identities | S19 | API, integration |
| AC23 | Provider-backed token refresh, health states, expiry warnings and re-auth unchanged | S39, S40, S41 | Unit, API, DB, E2E regression |
| AC24 | Human identities unaffected | S41 | API, integration |
| AC25 | Built-in identities strictly contained in their tenant (no identity/role/log leakage) | S30, S31, S32 | Integration, security sweep, real backend |
| AC26 | *(DB-change)* Discriminator + backfill default verified, new quota dimension and additive enum verified, negative tests pass | S33, S34, S35, S36, S37, S38 | DB integration |

---

## 6. Test File References

All paths are relative to the workspace root and use `source.tests` locations. Files marked **(new)** did not exist before this change and were created as part of it.

### 6.1 Backend — unit / service
- `backend/tests/unit/test_agent_identity_service.py` — create, defaults, tenant scoping, duplicate name, kind-aware update refusals, retire idempotency, delete-blocked, delete-frees-name, token-op refusal, provider-backed unchanged
- `backend/tests/unit/test_agent_role_service.py` — role assignment parity
- `backend/tests/services/test_token_health_service.py` — not-applicable classification, dashboard exclusion, empty targets, zero audit rows
- `backend/tests/unit/test_agent_schemas.py` — built-in create payload (name only) and read-model kind round-trip

### 6.2 Backend — API / service integration
- `backend/tests/api/v1/test_token_health_api.py` — dashboard exclusion and preflight verdict contract
- `backend/tests/api/v1/test_agent_identities_api.py` **(new)** — create/list/get/update/delete/retire routes, tenant-scoped permission path, structured 403 quota payload, token-op refusal (400), 409 delete-while-referenced detail + name reuse, and **cross-tenant isolation** (list exclusion, direct-fetch 404, quota/health containment)
- `backend/tests/test_tenant_licensing_quotas.py` — limit resolution (free/licensed/null), boundary, release-on-delete, retention-on-retire, inert-when-tenancy-off
- `backend/tests/integration/test_agent_role_constraints.py` — role/identity constraints regression
- `backend/tests/integration/test_agent_type_rest_create_guardrails.py` — agent-type create/update guard regression, extended with the credential guard
- `backend/tests/integration/test_mcp_hub_tenant_slug_isolation.py` — session/server tenant scoping regression for the new declaration
- `backend/tests/services/test_credential_requirement_guard.py` **(new)** — credential-requirement resolver (role sessions + bound skills), built-in vs provider-backed, save-time 422 detail shape, retired-not-bindable guard, management/assistant parity
- `backend/tests/unit/test_mcp_session_credential_requirement.py` **(new)** — session declaration defaulting + tool override inheritance
- `backend/tests/api/test_agent_type_bindings_api.py` — agent-type create/update credential refusal + retired-identity refusal at the REST layer

### 6.3 Backend — DB / migration (mandatory for `has_db_changes`)
- `backend/tests/db/test_builtin_identity_schema.py` **(new)** — `identity_kind` existence/nullability/default/backfill, `quota_type` enum additive value, `max_builtin_agent_identities` nullability semantics, `credential_requirement` default, tool override nullability, migration-file chain
- `backend/tests/db/test_token_health_schema.py` — `TokenHealthCheck` shape regression (no built-in rows)
- `backend/tests/db/test_tenant_schema_migration.py` — tenant/licence schema regression

### 6.4 Backend — isolation / security
- `backend/tests/test_tenant_isolation_sweep.py` — every tenant-scoped model incl. `AgentIdentity` cross-tenant probe
- `backend/tests/test_tenant_scoping.py` — identity/usage scoping regression

### 6.5 Frontend — component (Vitest + RTL)
- `frontend/src/__tests__/AgentIdentityListPage.test.tsx` — kind column, quota strip, kind-aware actions, no token chip for built-ins, refresh after mutation
- `frontend/src/__tests__/AgentIdentityDialog.test.tsx` — two-mode create, limitations bar + help dialog, no evaluation/production labelling, inline name validation, quota 403 alert, pre-emptive limit panel
- `frontend/src/__tests__/AgentIdentityViewDialog.test.tsx` — built-in detail with "not applicable" credentials, no token surface, provider-backed card unchanged
- `frontend/src/__tests__/AgentIdentityLifecycleDialogs.test.tsx` **(new)** — retire lifecycle wording + idempotent confirm; delete unreferenced (frees slot) vs referenced (blocked, lists agent types, 409 detail parse)
- `frontend/src/__tests__/QuotaBlockedFeedback.test.tsx` — structured payload rendering for the new quota type
- `frontend/src/__tests__/AgentTypeForm.test.tsx` — identity-kind labels, credential-requirement preview, retired identity not selectable
- `frontend/src/__tests__/AgentTypeSaveErrorAlert.test.tsx` **(new)** — save-time `credential_requirement_failed` banner (server/tools/remedies), deprovisioned refusal, quota fall-through
- `frontend/src/__tests__/TokenHealthDashboard.test.tsx` — counts exclude built-ins (regression)
- `frontend/src/__tests__/AssignRolesToIdentityDialog.test.tsx` **(new)** — role assignment dialog shared by both kinds (no additional flow, identical behaviour)

### 6.6 E2E — mocked (Playwright)
- `e2e/tests/builtin-agent-identities.spec.ts` **(new)** — evaluator journey: create with no provider, role assignment, agent-type binding + save-time credential-refusal banner, list/quota refresh, retire and delete confirmations, quota 403 in dialog
- `e2e/tests/agent-identity-token-refresh.spec.ts` — provider-backed refresh/re-auth regression
- `e2e/tests/token-expiry-execution-preflight.spec.ts` — expired provider-backed still `blocked`; built-in proceeds
- `e2e/tests/token-expiry-dashboard-remediation.spec.ts` — expiry alerts unchanged
- `e2e/tests/quota-enforcement.spec.ts` — existing quota dimension regression (unrelated actions unblocked)

### 6.7 E2E — real backend (no mocks)
- `e2e/tests/builtin-agent-identities.real-backend.spec.ts` **(new)** — `test.describe('Real Backend Integration - builtin agent identities')`: migration-backed identity list/detail reads, real built-in create → retire → delete → same-name reuse (or the structured 403 when the tenant's grant is exhausted), and a hard failure (not a skip) on a 500 from a migration-backed read. Skips unless `REAL_API_TOKEN` is set (`REAL_API_TENANT` selects a multi-tenant workspace).
- `e2e/tests/multi-tenant-isolation.real-backend.spec.ts` — cross-tenant containment regression for the new identity kind

### 6.8 Manual / exploratory
- Cross-service run under a built-in identity against the MCP demo app; provider-connected tenant walk (token refresh, expiry alert, re-auth) confirming zero visible change; retire-then-re-point transition on a live agent type.
