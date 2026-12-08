# Agent Identity Test Plan

> Owning module plan for **agent identities** — both identity kinds. The two-kind model was introduced by
> `builtin-agent-identities` (2026-12). Runtime execution and token plumbing stay in
> [`agent-runtime-test-plan.md`](agent-runtime-test-plan.md); MCP credential declarations in
> [`mcp-hub-test-plan.md`](mcp-hub-test-plan.md); tier limits and plan defaults in
> [`multi-tenancy-test-plan.md`](multi-tenancy-test-plan.md).

## 1. Scope

Covers the agent-identity principal end-to-end:

- **Two kinds on one model.** A *provider-backed* identity is an OIDC principal in the tenant's own identity
  provider and carries tokens. A *built-in* identity is created in-product, holds no credentials, never
  expires, and is an authorization principal only.
- **Provider-free creation.** A tenant with zero enabled identity-provider configs can create an identity,
  assign a role, bind it to an agent type and run the agent.
- **Parity.** Role assignment, permission resolution, agent-type binding, execution logging, audit history
  and refusal messages are identical for both kinds.
- **Token-health non-applicability.** Built-ins are never classified, itemised, preflighted or audited as
  token-bearing principals.
- **Save-time credential boundary.** Binding a built-in identity to a role/skill that reaches a
  per-identity-credential server is refused before anything is written.
- **Quota dimension.** `builtin_agent_identities` is a per-tier, live, tenant-scoped count; retire keeps the
  slot, delete releases it and the name.
- **Lifecycle.** Retire is the history-preserving path; delete is refused while referenced.
- **Tenant containment.** Identities, bindings, counts, health aggregates and logs never cross tenants.
- **UI surfaces.** Kind distinction, two-mode create dialog, quota strip and structured 403, detail surfaces,
  picker hygiene, i18n.

Non-conversational and conversational execution behaviour, certificate authentication and API-key access are
out of scope here (see the linked plans).

## 2. Test Layers

| Layer | Location | Covers | Bar |
|---|---|---|---|
| Backend unit | `backend/tests/unit/` | Kind dispatch, token-free creation, name uniqueness, kind-aware update refusals, retire idempotency, token-op refusal, session credential-requirement declaration | 100% pass; provider-backed branches asserted unchanged |
| Backend service | `backend/tests/services/` | Token-health exclusion, credential-requirement resolver, structured refusal shape, assistant-path parity | 100% pass |
| Backend API | `backend/tests/api/` | Create/list/get/update/retire/delete routes, permission path, 400/403/404/409/422 mappings, structured quota payload | 100% pass; every refusal asserts its named cause |
| Backend DB / migration (real PostgreSQL) | `backend/tests/db/` | `information_schema` columns, enum values, nullability, defaults, backfill, negative inserts | 100% pass against real PostgreSQL |
| Isolation sweep | `backend/tests/` | `AgentIdentity` cross-tenant probe; tenant-scoped usage reads | 100% pass |
| Frontend component (Vitest, JSON reporter) | `frontend/src/__tests__/` | Kind column/actions, two-mode dialog, quota 403 alert, detail surfaces, lifecycle dialogs, agent-type save banner | 100% pass |
| E2E mocked (Playwright) | `e2e/tests/` | Evaluator journey with `page.route()` mocks, parent-list refresh, retire/delete confirmations | 100% pass |
| E2E real backend | `e2e/tests/*.real-backend.spec.ts` | One unmocked built-in journey against the migrated database; hard failure (not a skip) on a 500 from a migration-backed read | 100% pass when stack + token provided; skip reported |
| Manual / exploratory | — | Cross-service run under a built-in identity; provider-connected tenant regression walk | Operator sign-off recorded |

### Pre-test checklist (`has_db_changes: true`)

1. The additive migration is present, reviewed and reversible (the added enum value is forward-only).
2. `alembic current` in `backend/` matches the newest revision file; otherwise stop.
3. `alembic upgrade head` applied, then `alembic current` re-checked; backend restarted afterwards.
4. The test database (`parthenon_test`) is at the same head; a 500 from an identity/tenant route is treated as
   an unapplied-migration failure, never a skip.

### Test data rules

- Identifiable, timestamped names; every writing scenario removes its rows and asserts the cleanup.
- Quota scenarios run at `limit-1`, `limit`, `limit+1` on an unlicensed tenant, a licensed tenant with an
  explicit value, and a licensed tenant with a null value.
- Two tenants are required for every isolation scenario; cross-tenant expectations are 404/absent, never
  403-with-data.
- No scenario asserts that a read path rewrote a stored value.

## 3. Coverage Areas

| Area | Why critical | What must be proven |
|---|---|---|
| Discriminator column | A kind-less identity would break every read and the quota count | Column exists, is non-nullable and enum-typed, defaults to `provider_backed`; pre-existing and omit-column inserts read `provider_backed`; absent/null projects as `provider_backed` |
| Additive quota enum value | A missing value fails at insert on a deployed enum | `builtin_agent_identities` present alongside the pre-existing values; a usage/count path references it without a cast error; an unknown value is rejected by the database |
| Built-in limit nullability | Null means "grants none" and must not silently become the free default | Column nullable with no default; null persists as null and resolves to 0 for a licensed tenant, 5 only for an unlicensed one |
| Credential-requirement declaration | The save-time guard reads it; an undeclared session must not become silently valid | Session declaration non-nullable with an auth-type-derived default/backfill; tool override tri-state nulls inherit the owning server |
| Provider-free creation | The commercial purpose of the change | Creation succeeds with zero enabled provider configs; no realm/OAuth/token field is populated; provider-backed create semantics unchanged |
| Permission parity | A second permission path would be a governance breach | Identity → role → permission yields the same tools/SOPs/skills for both kinds; unentitled binding refusals are worded identically |
| Execution and audit parity | Traceability must not degrade | A run under a built-in identity completes, appears in execution logs and audit history with the same detail |
| Token-health exclusion | A token surface for a token-free principal misleads and pollutes counts | Classifier returns no state (never `unknown`); dashboard counts and items exclude built-ins; preflight target list is empty → verdict `proceed`; zero token-health audit rows |
| Token operations | No route may imply a credential exists | Refresh-token and reauth-url on a built-in return a kind-specific refusal; provider-backed behaviour unchanged |
| Credential-requirement guard | A run must fail before it starts, not midway | Create and update refuse a per-identity-server binding with a structured detail naming the server and remedies; no agent type row is written; the assistant path returns the same refusal |
| Quota dimension | Off-by-one either blocks evaluation or over-grants | Live count spans active/suspended/deprovisioned built-ins and excludes provider-backed; boundary create behaviour; structured 403 payload names tier, limit, usage and next step (upgrade **and** connect-your-provider) |
| Lifecycle | Silent orphaning and fake deletion are the recurring defects | Delete refused while referenced (409 naming the agent type); delete after re-point frees the slot and the name; retire keeps the row, roles, bindings and history and does not free the slot; second retire is a no-op; retired identities cannot be newly bound |
| Tenant containment | A shared identity or count is a trust breach | List exclusion, direct-fetch 404, bind refusal, per-tenant usage and health aggregates, log/audit containment |
| UI surfaces | The limitation must be discoverable, not intrusive; stale tables are the recurring bug class | Kind column/actions, single limitations bar with one help dialog, no evaluation/production labelling, quota strip + structured 403 inside the dialog cleared on open/close, parent list and counts refresh with no page reload, retired identity not selectable, all strings via `t()` |
| Regression | The change must be invisible to connected customers | Provider-backed refresh, expiry classification, alerts, re-auth and human identity behaviour byte-identical; existing identity CRUD suites pass unmodified |

## 4. Critical Scenarios

### Creation and parity

- **WHEN** a tenant admin with zero enabled identity-provider configs submits a built-in identity with only a
  name **THEN** it is created (201), appears in the list with kind Built-in, and carries no token/realm/OAuth
  value anywhere in the record.
- **WHEN** that identity is given a role, bound to an agent type and run against a platform-held-credential
  tool **THEN** the run completes and produces a result with no provider interaction.
- **WHEN** a built-in and a provider-backed identity hold the same role **THEN** permission resolution and
  refusal wording are identical, and both appear in execution logs and audit history with the same detail.
- **WHEN** a duplicate name is submitted in the same tenant **THEN** creation is refused with a name-specific
  message and no partial row is written; the same name in another tenant is allowed.
- **WHEN** an identity is created or edited from the dialog **THEN** the list and quota strip update with no
  page reload.

### Token health and preflight

- **WHEN** a built-in identity exists **THEN** its token-health classification is "not applicable" (no state,
  never `unknown`), the dashboard summary excludes it from counts and items, and no token chip, expiry or
  re-auth action renders.
- **WHEN** a run is preflighted for a built-in-bound agent type **THEN** the target list is empty, the verdict
  is `proceed`, the hub gate does not error, and the token-health audit row count is unchanged.
- **WHEN** refresh-token or reauth-url is invoked for a built-in **THEN** both are refused with a kind-specific
  message; the same calls for a provider-backed identity behave exactly as before.
- **WHEN** a run is preflighted for an expired provider-backed token **THEN** the verdict is still `blocked`.

### Credential boundary

- **WHEN** an agent type is saved with a built-in identity bound to a role/skill that reaches a
  per-identity-credential server **THEN** the write is refused (422) naming the server, the requirement and the
  remedies, and no agent type row is persisted; the banner clears when the identity changes.
- **WHEN** the same binding is attempted through the assistant/management path **THEN** the same structured
  refusal is returned.
- **WHEN** the built-in identity's role reaches only platform-held-credential servers **THEN** the save
  succeeds and the run proceeds.

### Quota and lifecycle

- **WHEN** a tenant holds exactly `limit` built-in identities and creates one more **THEN** creation is refused
  with the structured 403; at `limit-1` creation succeeds and usage increments; at the limit no unrelated
  action (agent-type create, user invite, execution submit) is blocked.
- **WHEN** an unreferenced built-in identity is deleted **THEN** the live count decrements and a new identity
  with the freed name is accepted (proving real deletion).
- **WHEN** an identity is retired **THEN** it stays listed as Deprovisioned with roles, bindings and history
  intact, the count is unchanged, and one more create still returns the structured 403.
- **WHEN** delete is attempted while an agent type references the identity **THEN** 409 names the referencing
  agent type and what must be re-pointed; after re-pointing the delete succeeds and detail returns 404.
- **WHEN** an agent type is created or updated selecting a deprovisioned identity **THEN** the write is refused
  with a status-specific message; an already-bound agent type still loads and is flagged for re-pointing.

### Containment and schema

- **WHEN** a built-in identity exists in tenant A **THEN** tenant B's list excludes it, direct fetch returns
  404, bind attempts are refused, and tenant B's usage/health aggregates never count it.
- **WHEN** `information_schema` is queried **THEN** the discriminator, quota enum value, built-in limit
  nullability and credential-requirement columns match the declared shape; a bogus enum value is rejected.
- **WHEN** the migration cycle `upgrade → downgrade → upgrade` runs **THEN** it succeeds, with the documented
  forward-only enum caveat the only non-reversed item.

## 5. Edge Cases & Risks

| Risk | Why it matters | Mitigation in tests |
|---|---|---|
| Nullable-by-accident discriminator | Any legacy writer creates a kind-less row | `information_schema` nullability, omit-column insert, read-time fallback |
| Enum value added inside a transaction that already used the type | PostgreSQL errors ("unsafe use of new value") | Upgrade/downgrade/upgrade cycle with separate statements |
| Quota counted from a status-filtered source | Retire would free a slot the product says it must not | Count across all statuses; retire-retains and delete-releases boundaries |
| Quota counted across tenants | Over-grant or wrong refusal | Two-tenant usage comparison |
| Concurrent creates at `limit-1` | Both could pass a non-atomic check | Concurrency test: at most one success, structured 403 for the loser |
| `identity_type` overloaded as the discriminator | Breaks provider-backed reads and reporting | Assert provider-backed values unchanged; built-ins never surface theirs |
| Token-health surface inferred from null timestamps | Built-ins would show "unknown"/"expired" | Explicit "not applicable" assertions on classifier, dashboard, list and detail |
| Audit row written before the skip | Evidence of an evaluated credential for a token-free identity | Row-count equality and target-identity query |
| Retire frees the name or the slot | Contradicts the retire/delete distinction | Retire-then-create-same-name must fail; count unchanged |
| Guard only on create, not update | Conflict sneaks in via edit | Both create and update refused, plus the assistant path |
| Guard misses a server reached only via a bound skill | A per-identity server is missed | Resolver test covers role sessions **and** bound skills |
| Explicit declaration contradicts auth type | Undeclared incompatibility at run time | Validation rejects incompatible combinations |
| Cross-tenant bind via a direct id | Hard trust breach | Tenant B bind refused; direct fetch 404 |
| Parent list not invalidated after retire/delete | Stale UI is the recurring bug class | Mutation-then-no-reload assertions in component and E2E layers |
| Real-backend suite silently skipped on a 500 | Migration issues ship undetected | 500 is a hard failure; skip only on absent token/unreachable host |

## 6. Acceptance Criteria

- A tenant with no identity provider completes create → assign role → bind → run, with the run producing a
  result and appearing in execution logs and audit history.
- A built-in identity carries no credential, never expires, and produces no token-health warning, dashboard
  count or preflight target anywhere.
- Per-identity-credential requirements are refused at save time with an actionable message, before any run.
- Tier limits are enforced with a structured tier/limit/usage/next-step payload; retire keeps the slot, delete
  releases slot and name, and exhausting the quota blocks nothing unrelated.
- Both kinds are strictly contained in their tenant across list, fetch, bind, counts, health and history.
- Every schema invariant is verified against real PostgreSQL; the migration is additive and reversible.
- Provider-backed identity, token and human-identity behaviour is unchanged.

## 7. Test Files (verified present)

### Backend — unit / service

- `backend/tests/unit/test_agent_identity_service.py` — create/defaults/tenant scoping, duplicate name,
  kind-aware update refusals, identity-kind immutability, retire idempotency, delete-blocked, delete-frees-name,
  token-op refusal, provider-backed unchanged.
- `backend/tests/unit/test_agent_role_service.py` — role assignment parity.
- `backend/tests/unit/test_mcp_session_credential_requirement.py` — session declaration defaulting and tool
  override inheritance.
- `backend/tests/services/test_token_health_service.py` — not-applicable classification, dashboard exclusion,
  empty targets, zero audit rows.
- `backend/tests/services/test_credential_requirement_guard.py` — resolver (role sessions + bound skills),
  built-in vs provider-backed, save-time refusal detail, retired-not-bindable, management/assistant parity.

### Backend — API / DB / isolation

- `backend/tests/api/v1/test_agent_identities_api.py` — create/list/get/update/retire/delete routes, token-op
  refusal, 409 delete-while-referenced detail, name reuse, cross-tenant isolation.
- `backend/tests/api/v1/test_token_health_api.py` — dashboard exclusion and preflight verdict contract.
- `backend/tests/api/test_agent_type_bindings_api.py` — agent-type create/update credential refusal and
  retired-identity refusal at the REST layer.
- `backend/tests/test_tenant_licensing_quotas.py` — `TestBuiltinIdentityQuota` (limit resolution, boundary,
  release-on-delete, retention-on-retire, inert-when-tenancy-off) and `TestLicenseTierDefaults`.
- `backend/tests/db/test_builtin_identity_schema.py` — discriminator, quota enum value, built-in limit
  nullability, credential-requirement default, tool override nullability, migration chain.
- `backend/tests/db/test_token_health_schema.py`, `backend/tests/db/test_tenant_schema_migration.py` — token-health
  and tenant/licence schema regression.
- `backend/tests/test_tenant_isolation_sweep.py`, `backend/tests/test_tenant_scoping.py` — cross-tenant probe and
  identity/usage scoping regression.
- Regressions: `backend/tests/integration/test_agent_role_constraints.py`,
  `backend/tests/integration/test_agent_type_rest_create_guardrails.py`,
  `backend/tests/integration/test_mcp_hub_tenant_slug_isolation.py`.

### Frontend (Vitest)

- `frontend/src/__tests__/AgentIdentityListPage.test.tsx` — kind column/actions, quota strip, no token chip for
  built-ins, refresh after mutation.
- `frontend/src/__tests__/AgentIdentityDialog.test.tsx` — two-mode create, limitations bar + help dialog, name
  validation, pre-emptive limit panel, structured quota 403 alert.
- `frontend/src/__tests__/AgentIdentityViewDialog.test.tsx` — built-in detail with "not applicable"
  credentials, no token surface, provider-backed card unchanged.
- `frontend/src/__tests__/AgentIdentityLifecycleDialogs.test.tsx` — retire wording/idempotent confirm; delete
  unreferenced vs referenced (409 detail parse).
- `frontend/src/__tests__/QuotaBlockedFeedback.test.tsx` — structured payload rendering incl. the new quota type.
- `frontend/src/__tests__/AgentTypeForm.test.tsx`, `frontend/src/__tests__/AgentTypeSaveErrorAlert.test.tsx` —
  identity-kind labels, credential-requirement preview/banner, deprovisioned refusal, retired identity not
  selectable.
- `frontend/src/__tests__/AssignRolesToIdentityDialog.test.tsx` — role dialog shared by both kinds.
- `frontend/src/__tests__/TokenHealthDashboard.test.tsx` — dashboard counts and items unchanged (regression;
  built-in exclusion itself is asserted in the token-health service suite).

### E2E

- `e2e/tests/builtin-agent-identities.spec.ts` — mocked evaluator journey: create with no provider, role
  assignment, agent-type binding refusal banner, list/quota refresh, retire and delete confirmations, quota 403
  in dialog.
- `e2e/tests/builtin-agent-identities.real-backend.spec.ts` — `Real Backend Integration - builtin agent
  identities`: migration-backed list/detail reads, real create → retire → delete → same-name reuse, hard failure
  on a migration-backed 500; skips only without the token.
- Regressions: `e2e/tests/agent-identity-token-refresh.spec.ts`, `e2e/tests/token-expiry-execution-preflight.spec.ts`,
  `e2e/tests/token-expiry-dashboard-remediation.spec.ts`, `e2e/tests/quota-enforcement.spec.ts`,
  `e2e/tests/multi-tenant-isolation.real-backend.spec.ts`.

### Manual

- Cross-service run under a built-in identity against the MCP demo app; provider-connected tenant walk (refresh,
  expiry alert, re-auth) confirming zero visible change; retire-then-re-point transition on a live agent type.
