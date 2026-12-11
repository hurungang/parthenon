# Testing Strategy: Parthenon Enterprise AI Harness

## Test Pyramid
- **Unit Tests**: Backend service logic, permission enforcement, skill composition (pytest). Frontend component rendering and state management (vitest).
- **Integration Tests**: REST API endpoints, MCP proxy round-trips, OIDC token flow. Database schema migration verification against real PostgreSQL.
- **End-to-End (E2E) Tests**: Full user journeys via Playwright browser automation covering all major UI flows.
- **Security Tests**: Auth boundary enforcement, permission isolation, credential leak prevention, max-instance enforcement, caller-scoped internal allowlists, and deny-by-default verification with audit evidence.
- **Performance Tests**: Agent instance throughput, MCP tool call round-trip latency, Communication Hub message throughput under concurrent sessions.

## Test Layers
- **Backend (pytest)**: API endpoints, service logic, data model operations. Location: `backend/tests/`
- **Frontend (vitest)**: React component rendering, state, and user interaction. Location: `frontend/src/__tests__/`
- **E2E (Playwright)**: User journeys, cross-module flows, UI+backend integration. Location: `e2e/tests/`
- **SDK**: Client SDK suites validating request construction against gateway routes/payloads. Location: `sdk/parthenon-python/test/` (pytest), `sdk/parthenon-js/` (syntax/structure checks). Added by `third-party-agent-integration`.

## E2E Mocking Conventions (Mock-First)

E2E tests are **mocked-first** by default: each suite wires `page.route()` handlers (via the shared `mockApiCatchAllProxyAware` + `standardSetup` helpers) so journeys run fast and deterministically without the live stack.

**Conventions for mocked E2E suites:**
- **Shared per-change mock worlds**: stateful, suite-scoped route handlers live in an underscore-prefixed sibling file (e.g. `e2e/tests/_agent_panel_world.ts`), providing in-memory CRUD endpoints, reusable locators, and a **request-observer route** that lets tests assert network behavior (e.g. "zero write requests until save") rather than relying on absence-of-visibility timing.
- **One real-backend variant per domain**: at least one unmocked test per change probes the live stack and **skips cleanly** when the backend or test credentials are unavailable. For changes with DB schema changes this is mandatory (see Database Migration Testing Requirements below); for frontend-only changes it remains a cheap wiring check.
- **Identifiable, self-cleaning data**: mocked worlds use timestamped test data per test (the per-test world is discarded automatically); real-backend tests use identifiable prefixes with explicit cleanup.
- **Query-string-aware route patterns**: list endpoints are called with pagination (`?limit=&offset=`) and filters, so a mock registered as `**/api/v1/<collection>` never matches. End collection patterns with `**` (e.g. `'**/api/v1/agents/types**'`), and register specific item/sub-resource routes **after** the generic collection route — Playwright resolves handlers last-registered-first.
- **Locate controls the way a user would**: prefer role/row-scoped locators (`getByRole('row', { name })` then a named button) over CSS/test-id hooks. MUI `InputLabel` + `Select` pairs in this app are frequently not programmatically associated, so a labelled select is best located through its `.MuiFormControl-root` wrapper; treat that as an accessibility gap to fix at the product level, not as a test-only workaround.

## Database Migration Testing Requirements

Changes that include database schema changes (`has_db_changes: true`) require additional verification:

**Pre-test checklist (must be confirmed before running any tests):**
1. Alembic migration generated and committed
2. `alembic upgrade head` applied locally — verify with `alembic current`
3. Test database fixture applies migrations via `alembic upgrade head` in setup

The backend session fixture (`backend/tests/conftest.py`) now performs step 3 automatically: when PostgreSQL is reachable it runs `alembic upgrade head` against `parthenon_test` once per session, because request middleware (tenant resolution, root-tenant lookup) uses the real `AsyncSessionLocal` engine and is not covered by FastAPI dependency overrides.

**Backend integration tests must:**
- Run against a real PostgreSQL database (not in-memory mocks)
- Verify schema changes took effect by querying `information_schema.columns`
- Assert the migration's **schema invariants**, not just "the column exists": nullability, server defaults, enum
  membership (and that no legacy value remains), unique/partial-unique indexes with their predicates, and FK
  `ON DELETE` actions — a schema change is only done when those invariants hold in the live database
- Exercise at least one constraint the database must **reject** and one state that was illegal before and must now
  succeed
- Include negative tests for constraint violations (e.g., rejected legacy enum values)
- Test nullable column acceptance and non-nullable constraint enforcement

**E2E tests for database changes must include:**
- At least one `test.describe('Real Backend Integration - ...')` block per domain area that hits the running backend without `page.route()` mocking
- This catches migration issues that purely mocked tests cannot detect

Exception: when the change has **no UI surface** (backend-only security or data hardening), browser E2E is N/A and
the real-database layer carries the real-backend role — see "Backend-Only Security Changes" below.

## Backend-Only Security Changes — Real-Database Layer Instead of Browser E2E

Introduced by `encrypt-tenant-secrets` (2026-12). When a change hardens how data is stored, returned or rotated and
adds no route, screen or user journey, a page-render E2E proves nothing about the guarantee. For these changes:

- **Replace browser E2E with a real-PostgreSQL direct-column layer.** Write a uniquely identifiable sentinel through
  each real write path (API or service entry point), then read the underlying column **by SQL** and assert the
  stored value is in the protected shape, contains no sentinel, and carries no legacy payload. Assert the column,
  never the service's return value. Reference: `backend/tests/db/test_secret_no_plaintext_db.py`.
- **Pair it with a contract layer.** Assert every response field-by-field for the disclosure rule (indicator only,
  no echo, omission means unchanged) — "no crash" is not evidence.
- **Keep a machine-checkable verdict.** An operator/audit command that classifies every affected location and whose
  exit status is the pass/fail signal, with value-free output, replaces "looked at the screen".
- **A 500 from a migration-backed read is a hard failure**, not a skip, in whatever layer stands in for E2E.
- **Do not add a page-render-only E2E** to satisfy a checkbox; state the substitution explicitly in the module test
  plan and record any manual security exercise (e.g. a database copy without the key) as a drill, not a test pass.

Refer to `test-plans/secret-protection-test-plan.md` for the reference implementation.

## Frontend Component Test Infrastructure

Some complex components using React Query + MSW in the Vitest environment require workaround test files (`*.simple.test.tsx`, `*.minimal.test.tsx`). These cover core rendering assertions. Full CRUD coverage for affected components is provided by E2E tests. This is an infrastructure limitation, not an implementation defect.

## Content-Type-Aware Rendering Testing

Changes that introduce content-type detection, HTML rendering, or content sanitization require:

**Pre-test checklist:**
1. DOMPurify is listed as an explicit dependency in `package.json`
2. `ContentRenderer` component implements a defensive null-check on DOMPurify before use
3. `dangerouslySetInnerHTML` is ONLY used with DOMPurify-sanitized output, never with raw/untrusted content
4. The detection regex (`containsHtmlTags`) requires `<` immediately followed by an ASCII letter — comparison operators (`< 5`, `> 10`) must not trigger false positives

**Frontend component tests must:**
- Cover all mode × content-type combinations (auto/chat × html/markdown/plain/null)
- Validate XSS sanitization: script tags, event handler attributes, and other XSS vectors stripped by DOMPurify
- Verify comparison operators are NOT misidentified as HTML tags
- Test the maximize/restore flow end-to-end: open dialog, verify content identity, close via all mechanisms (Escape, close button, backdrop)
- Ensure keyboard accessibility throughout the maximize flow (Tab navigation, focus trapping)
- Confirm regression: existing markdown, plain-text, and typed output rendering unchanged

**Security assertions:**
- At least one test must assert that `<script>` tags are stripped from rendered HTML output
- At least one test must assert that event handler attributes (`onclick`, `onerror`, etc.) are stripped
- At least one test must assert that `<` followed by a space or digit is NOT detected as HTML

Refer to `agent-response-rendering-test-plan.md` for module-specific coverage and test file references.

## Real-Time Stream (SSE / Server Push) Testing

Changes that introduce a server-sent event (SSE) stream — a live push channel with automatic polling fallback (e.g. the Agent Runtime Monitor topology stream, `GET /agents/runtime/topology/stream`) — require:

**Pre-test checklist:**
1. The stream endpoint authenticates via query-param JWT (browser `EventSource` cannot set an `Authorization` header); missing/expired/invalid tokens are rejected **before any event**
2. The stream enforces the **same permission** as the equivalent REST endpoint (the stream must never be a permission bypass)
3. A content-derived projection hash gates emission — identical projections produce **no** data events, only heartbeats on a fixed keepalive interval
4. Data event payloads deserialise to the **same response shape** as the REST endpoint (no push/pull field drift)

**Backend integration tests must:**
- Drive the projection through the controller twice (unchanged → changed) rather than sleeping on real intervals — inject or patch the change-detection/heartbeat clock
- Assert auth rejection happens before any event (never a 200 followed by an error event)
- Assert permission parity, heartbeat delivery on unchanged state, prompt data emission on change, and clean cancellation of the server-side generator on client disconnect (no leaked subscribers)
- Verify the streamed population/fields match the REST endpoint for the same principal

**E2E tests must cover:**
- A mocked stream (intercept the endpoint via `page.route()` or a Playwright raw-response mock) that emits a mid-test event carrying one additional execution
- Assert the new tile appears with **no polling request** by counting `GET` REST requests via the route handler — never by absence-of-visibility timing alone
- The fallback variant (abort the stream → REST polling resumes) and the recovery variant (stream unblocked → polling stops and the pushed update still lands)
- Give the mocked stream a distinctive test execution ID (e.g. `sess-stream-live-<ts>`) so the "new tile appears" assertion is unambiguous

**Frontend component tests must:**
- Verify a pushed stream payload lands in the query cache immediately (no polling request while the stream is healthy)
- Verify stream error activates the polling fallback, recovery stops polling and resyncs the cache, and unmount closes the `EventSource` and stops the fallback poller (no orphan connections or timers)
- Verify reconnect backoff for flapping connections (jittered, bounded — no stacked pollers/`EventSource`s) and that auth failures are terminal at the transport level

Refer to `agent-runtime-monitor-test-plan.md` for module-specific coverage and test file references.

## Multi-Tenancy Testing Practices

Practices introduced by the `multi-tenant-support` change, applicable to any future change touching tenant scoping or platform-wide data:

- **Systematic entity-isolation sweep with registry-completeness guard**: instead of hand-picking entities to test, enumerate EVERY SQLAlchemy model via `Base.registry` and classify each as tenant-scoped or tenant-agnostic. Every tenant-scoped model gets a parametrized row-level cross-tenant probe (scoped `select` sees only own row; `get` of a foreign id returns None/404 semantics). Every tenant-agnostic model MUST appear in an explicit `TENANT_AGNOSTIC_REGISTRY` with a documented strategy (e.g. membership-join for `PlatformUser`, parent-inherited scope for join/child tables). A newly added model without `tenant_id` fails the suite until consciously registered — an unclassified entity can never ship silently. Reference: `backend/tests/test_tenant_isolation_sweep.py`.
- **Negative-first isolation assertions**: every cross-tenant access attempt must (a) fail closed with 404/403 exposing no foreign data and (b) write a security-relevant audit event visible via the platform audit API. Assert both, never just the status code.
- **Real-backend gated E2E convention**: each security-critical domain gets at least one `test.describe('Real Backend Integration - ...')` spec with no `page.route()` mocking that hits the live stack and **skips honestly** when the backend or `E2E_REAL_BACKEND_TOKEN` is unavailable; it must fail loudly on signs of unapplied migrations (e.g. a 500 from a tenant endpoint). Naming follows `*.real-backend.spec.ts`. Reference: `e2e/tests/multi-tenant-isolation.real-backend.spec.ts`, `e2e/tests/self-serve-signup.real-backend.spec.ts`.
- **Environmental-failure classification**: when a suite run reports failures, distinguish real defects from environmental contamination — e.g. stale dev services reachable during the run convert service-dependent skips into live calls against outdated binaries. Re-run with the dependent service URLs unreachable to restore skip semantics before declaring pass/fail (documented in the multi-tenancy Phase 10 verification).
- **Default-off canary ordering**: for changes behind a platform-mode switch, run the switch-off regression suite FIRST (canary), then the feature suites, then the gated real-backend variants last.

### Strict Tenant Isolation

Multi-tenancy isolation is a **first-class testing dimension** for every change that touches tenant-scoped data or internal service traffic — not an afterthought. Practices introduced by the `strict-tenant-isolation` change, on top of the base practices above:

- **Dual-mode matrix is mandatory**: every critical isolation scenario is run twice — multi-tenancy enabled (strict per-tenant) and disabled (everything resolves to the root tenant, behavior unchanged byte-for-byte).
- **Identical names across tenants**: negative tests must use the *same* wire names (`server____tool`, `agent____<slug>`, data type slugs, recipient group names) in tenants A and B — identical names maximize collision surface and prove `(tenant, name)`-qualified resolution; different names alone prove nothing.
- **Fail-closed internal endpoints**: every `/api/v1/internal/*` data-plane router must reject missing/invalid/stale/tampered/mismatched signed `X-Internal-Tenant-*` headers with 401 *before any handler or DB access*; when multi-tenancy is disabled, headerless internal calls bind the root tenant instead of failing. A structural test asserts every data-plane router enforces `require_internal_tenant_context`.
- **Real-migration-chain replay**: tenant isolation changes run the real Alembic chain from scratch on `parthenon_test` (not just ORM metadata), verifying `information_schema` NOT NULL / unique constraints and negative DB-level inserts, plus upgrade-twice idempotency and downgrade→replay. Reference: `backend/tests/db/test_tenant_adoption_migration.py`.
- **DB-level stamping proof**: tenant stamping of writes (`save_data`, delegated jobs, tool sync) is asserted by querying the database directly, not just via API responses.
- **Forwarded-header hygiene**: AR resolves the tenant once per run and stamps signed headers on every downstream internal call; tests assert verbatim forwarding, no contextvar bleed between concurrent runs, and scheduler NULL-tenant hard-skip.
- **Backend-only changes still get real-backend coverage**: when a change has no UI surface, the E2E layer is N/A — the real-Alembic-chain integration suite replaces the real-backend E2E canary (it catches unapplied-migration failures the same way).

Refer to `test-plans/multi-tenancy-test-plan.md` for the full coverage map and test file references.

## Critical Quality Gates
- 100% pass rate required for all test layers before release
- All PRD acceptance criteria must be mapped to at least one test scenario
- Edge cases and failure modes must be covered in test plans
- For changes with DB schema changes: migration/schema invariants must be proven against real PostgreSQL, and at
  least one real-backend layer must pass before deployment — a Playwright `Real Backend Integration` block, or the
  direct-column real-database suite when the change has no UI surface

## Certificate-Based Authentication Testing

Changes involving certificate issuance, validation, or revocation require:

**Pre-test checklist:**
1. Alembic migration applied: `alembic upgrade head`; confirm tables `agent_instance_certificate`, `certificate_revocation_entry`, `certificate_validation_log`, `token_refresh_log` exist
2. CA initialized on Control Center startup (root CA cert present)
3. Test fixtures seed certificates via `CertificateAuthorityService`; do not use self-signed certs outside the CA chain

**Backend integration tests must:**
- Issue certificates via the CA service (not handcrafted PEM strings) to test real signature verification
- Cover all certificate states: valid, expired, revoked, unknown serial
- Verify `certificate_validation_log` entries after each validation
- Verify `token_refresh_log` entries after each refresh attempt
- Assert metadata endpoint response schema excludes identity token fields

**Security assertion (zero-trust):**
- At least one test must assert that `GET /agent/metadata` response does NOT contain `identity_token`, `access_token`, or `refresh_token` keys — this is a critical security invariant
- Failing this assertion is a blocking defect; deployment must be halted until resolved

## Test File Locations
- Backend: `backend/tests/`
- Frontend: `frontend/src/__tests__/`
- E2E: `e2e/tests/`
- MCP Demo App (standalone): `mcp-demo-app/tests/` — unit and integration tests for the demo MCP server; uses its own pytest configuration with mocked Keycloak identities
- SDK suites: `sdk/parthenon-python/test/` (pytest) and `sdk/parthenon-js/` — keep client SDKs in sync with the gateway contract (added by `third-party-agent-integration`)

## Agent Data Types & Typed Outputs

Changes involving the Agent Data Type registry, typed output persistence, schema validation, or the `query_result` system tool require:

**Pre-test checklist:**
1. Applied migrations verified: `agent_data_types` table, `agent_outputs` table with FKs, `AgentOutputValidationStatus` enum, `agent_types.output_data_type_id` column, `agent_jobs.output_id` column all exist
2. All 7 field types (string, number, boolean, date, datetime, enum, multi-line text) have corresponding validators in `SchemaValidationService`
3. Typed outputs are validated then persisted through `OutputService`; legacy untyped `ResultRecord` rows remain readable; intermediate saves use `save_data` and the final result comes from the completion flow

**Backend integration tests must:**
- Cover full CRUD lifecycle for data types: create, read, update, delete, duplicate detection, delete guard
- Validate all 7 field types individually and in combination
- Test the two-phase output persistence: validate then persist, with correct handling of both valid and invalid outputs
- Verify `query_result` system tool routing through Communication Hub to Control Center
- Confirm backward compatibility: existing untyped agent execution paths unchanged

**Frontend component tests must:**
- Verify `TypedOutputRenderer` handles all 7 field types with type-aware formatting
- Verify `OutputTypeResultTab` detects typed vs untyped outputs and renders accordingly
- Test `DataTypeFormDialog` field editor: add, remove, configure fields; validation errors

**E2E tests must cover:**
- Full CRUD lifecycle on Data Types page with mocked API
- Agent Outputs Query page: filter bar, dynamic columns, CSV export, detail drawer
- Typed execution flow: agent management badge, detail dialog data type name, execution log typed rendering

Refer to individual test plans for module-specific coverage and test file references.

## Agent I/O Contracts — Result Envelope & Cross-Surface Consistency

A single **Agent Result Envelope** (status, declared result type, payload, contract metadata, validation status, error) is now produced on every execution path — LLM, fully-scripted, delegated, conversational, failed/terminated — and consumed by every result surface. The registry **data type** is the single input and output contract. This changes the bar for any change that touches results, data types, agent-type configuration, scripts, decision tools or third-party delivery:

- **Assertion-first on observable outcomes.** A passing test must name the envelope field value, the rendered artefact, the HTTP status/field error, or the database row that proves the claim. "The dialog renders" is not acceptable evidence for contract behaviour.
- **Cross-surface agreement is mandatory.** Execution log, result repository, agent-outputs page, session-result API, CSV export and the third-party poll must report identical status, result type, payload content and validation status for the same session. Divergence is a defect even when each surface is individually "reasonable".
- **One content type per result.** Derived from the declared result type (`typed`/`json` → JSON, `markdown` → markdown, `text` → text). Classification follows the declaration, never the appearance of the payload.
- **No silent rewriting of stored values.** Legacy `auto`, legacy `typed` without a data type, historical sessions and typed outputs must stay byte-identical; normalisation happens on read. Tests compare stored values before and after and expect equality.
- **Schema truth.** The canonical data-type definition is authoritative and `fields` is a regenerated projection. Tests assert round-trip fidelity, drift detection/repair direction, and that a source-view save and a guided save produce the same definition.
- **DB-change discipline applies.** When the change adds contract/envelope columns or child-reference tables, run the migration pre-test checklist, assert `information_schema`/enum/FK state against real PostgreSQL, and include at least one unmocked E2E variant. Consolidating these assertions into one migration suite is acceptable; skipping them is not.
- **Tenant scoping is behavioural.** A foreign data type/contract identifier is a reference error, never a null contract; internal snapshot/envelope endpoints fail closed without signed tenant headers.

Refer to `test-plans/agent-data-types-test-plan.md`, `test-plans/agent-runtime-test-plan.md`, `test-plans/agent-engine-test-plan.md`, `test-plans/optimizer-test-plan.md`, `test-plans/sandboxed-scripting-test-plan.md` and `test-plans/third-party-agent-integration-test-plan.md` for module-level coverage and verified test-file references.

## Dual-Identity Tool Security Testing

The MCP Demo App (`mcp-demo-app`) demonstrates per-tool dual-identity role gating:
- **Agent identity** (via `Authorization: Bearer` header) — validated against the agent Keycloak realm
- **User identity** (via `X-User-Identity` header) — validated against a separate user Keycloak realm or same realm (fallback)

Security assertions for dual-identity features:
- **Cross-realm rejection**: User JWT signed by agent realm's key must be rejected (and vice versa)
- **Identity isolation**: helloAgent tool must ignore user identity headers; helloUser must ignore agent identity headers — no cross-contamination between identity chains
- **Access-denied as success**: Tool access-denied responses must return HTTP 200 with `access_denied: true` in the JSON-RPC body, never HTTP 403/401 — prevents information leakage through HTTP status codes
- **No unnecessary validation**: User-only tools must not validate agent JWTs (and vice versa) — a missing agent JWT must not block a user-tool call when user JWT is present
- **Single-realm fallback**: When user realm is unconfigured, app must validate user JWT against agent realm and still enforce role gating

## API Key Authentication Testing

Changes involving API key management, external agent authentication, or the Communication Hub auth middleware require:

**Pre-test checklist:**
1. Alembic migration applied: confirm `api_keys` and `api_key_usage_logs` tables exist; `skills.updated_at` backfill has no NULL values; `status` enum contains `active` and `revoked`
2. API key endpoints map to resource types registered in both `backend/app/core/resource_types.py` and `frontend/src/constants/resourceTypes.ts`
3. Test data uses identifiable prefixes to ensure cleanup after test runs

**Backend integration tests must:**
- Cover full CRUD lifecycle: create (one-time clear-text return), read (list with status filter), update (revoke), delete (not supported; keys are revoked, not deleted)
- Verify key hash stored as SHA-256, never plaintext
- Verify unique constraint: one active key per identity-role pair (409 on duplicate)
- Validate the internal `/internal/auth/validate-api-key` endpoint rejects all callers except Communication Hub (mTLS service certificate enforcement)
- Cover all key states: active, revoked; verify revoked keys are immediately unusable
- Verify `ApiKeyUsageLog` entries for validate, load_skills, and tool_call actions
- Verify `load_skills` returns `updated_at` on every skill; `since` parameter correctly filters

**Security invariances:**
- External agents MUST NEVER receive the identity token in any response — at least one test must assert the absence of `identity_token`, `access_token`, and `refresh_token` in external-facing API responses
- Key value MUST NEVER appear in any log, audit entry, or API response outside the one-time creation display
- Failed authentication attempts must be logged with `success=false` for security monitoring
- Rate limiting must be enforced on the auth endpoint to prevent brute-force attacks

**Frontend component tests must:**
- Verify clear-text key displayed once at creation with copy mechanism; never retrievable after dialog close
- Verify dialog error handling follows the Dialog Error Handling Standard: `dialogError` state, try-catch wrapping, error clearance on open/close
- Verify list auto-refreshes after create and revoke without manual page reload
- Verify status filter dropdown contains all/active/revoked options and applies correct filtering
- Verify revoked items show "revoked" status chip; no re-activation possible

**E2E tests must cover:**
- Full admin workflow: key list rendering → create dialog (identity + role selection, name input, form validation) → one-time key display → revoke dialog (confirmation with key name/identity/role) → status filter interaction
- Real-backend integration tests: endpoint auth checks verify GET/POST require authentication; health endpoint confirms schema migration applied
- No regression: all existing agent management, role management, MCP hub pages continue to render correctly

Refer to `api-key-mcp-hub-test-plan.md` for module-specific coverage and test file references.

## Service Segregation Security Requirements

Changes that touch internal service boundaries must include:
- Backend integration assertions for allowlist partitioning by caller type (`agent_runtime` vs `communication_hub`)
- Deny-by-default validation for non-allowlisted internal endpoints before handler execution
- Fail-closed behavior checks when certificate revocation status cannot be validated
- Structured deny-event validation including caller type, endpoint, method, reason, and timestamp
- At least one real-backend E2E suite validating internal endpoint wiring and browser API/WS-only boundaries

## Dashboard Operational Metrics Testing

Changes involving the dashboard operational metrics (stat cards, time-sensitive metrics, permission-aware cards) require:

**Pre-test checklist:**
1. Dashboard route (`/`) has NO `require_permission()` decorator — any authenticated user receives 200
2. All ten metric cards map to correct module-action pairs from `ResourceTypeManifest`
3. Human Interventions card uses `view` action (not `read`) per manifest

**Backend tests must:**
- Verify `DashboardMetricsService.aggregate_metrics()` returns correct counts vs. direct `SELECT COUNT(*)` queries
- Cover all four result states per domain: normal (count returned), permission-denied (flag=true, count=0), empty (count=0, flag=false), and individual query failure (count=0, other domains unaffected)
- Verify single domain query failure does not crash entire endpoint — remaining domains continue to aggregate
- Test date range boundary inclusivity (records at window edges included)
- Verify snapshot counts ignore date range changes — only `time_sensitive` counts affected

**Frontend tests must:**
- Verify all four visual states per card: normal, zero ("0" displayed), loading (skeleton), permission-denied (dashed border, lock icon, reduced opacity)
- Verify `DateRangePicker` presets trigger re-fetch but only for time-sensitive cards (snapshot cards remain static)
- Verify `permission_flags` boolean interpretation is correct (`true` = denied, NOT `true` = allowed)
- Verify IdP status section retained below operational metrics with all three cards

**E2E tests must cover:**
- Full dashboard load with all cards, date range switching, and IdP status section
- At least one real-backend test (no mocks) validating JSON response shape and real counts
- Permission-denied scenarios with mocked `permission_flags`

**Count semantics:** derived counts must exclude system-managed entities the user does not own —
the MCP Servers card counts only user-registered servers (never the `system` / `decision` / `cc`
built-ins), asserted with a built-ins-only workspace (0) and one user server plus built-ins (1).

Refer to `dashboard-test-plan.md` for module-specific coverage and test file references.

## Namespaced Resource Types & Migration Testing

Changes involving the `::`-delimited resource type system, policy authoring with namespaced identifiers, or the Alembic data migration require:

**Pre-test checklist:**
1. All registered resource types mirrored in both `backend/app/core/resource_types.py` (31 entries: 30 namespaced + the bare `agent`) and `frontend/src/constants/resourceTypes.ts`
2. Alembic migration generated and reviewed for correct mapping of 15 legacy values to the namespaced identifiers (17 at introduction; the manifest has since grown)
3. All `require_permission()` call sites updated to use new `RT_*` constants

**Backend tests must:**
- Verify the manifest contains every registered resource type across its module groups (currently 31: `agent` 16, `integration` 3, `system` 5, `platform` 3, `tenant` 3, plus the bare `agent`)
- Test `::` delimiter parsing: correct splitting, flat-value rejection, three-layer rejection, empty-value rejection
- Test wildcard expansion: `agent::*` → 16 concrete submodules, `*::*` → all 30 namespaced types
- Verify permission engine `_match_module()` uses manifest-aware expansion (not string prefix matching)
- Test batch save endpoint (`PUT /api/v1/user-roles/{id}/policies/batch`) for atomicity: single invalid policy rejects entire batch

**Migration tests must:**
- Verify `information_schema` confirms column types unchanged (`varchar(100)`)
- Verify no legacy flat values remain in `policy_statements.module` or `policy_resources.resource_type`
- Test consolidation groups (5→`system::permissions`, 2→`agent::trails`) with pre-seeded data — verify no data loss, no duplicates
- Test alembic downgrade restores flat values for the 15 legacy types

**Frontend tests must:**
- Verify `AddStatementDialog` dropdown groups options by module (Agents, Integrations, System)
- Verify `freeSolo` autocomplete accepts wildcards and predefined manifest values
- Verify `RolePolicyDialog` Form↔JSON view toggle preserves all changes bidirectionally (round-trip fidelity)
- Verify unsaved changes guard: Cancel/Escape/backdrop click → confirmation dialog when changes exist

Refer to `namespace-resource-types-test-plan.md` for module-specific coverage and test file references.

## OIDC Integration & Auth Pipeline Testing

Changes involving the three-tier auth pipeline (super admin → OIDC user → OIDC agent → public), database-backed identity provider configuration, or the super admin credential bootstrap require:

**Pre-test checklist:**
1. `super_admin_credentials` table exists; `identity_provider_configs` has `provider_scope`, `issuer_url`, `encrypted_client_secret` columns; removed columns (`realm_name`, `audience`, setup tracking fields) are absent
2. `provider_scope` enum has unique constraint (only one config per scope)
3. Alembic migration applied; `alembic current` shows latest revision

**Backend tests must:**
- Verify super admin credential validation uses bcrypt with timing-safe comparison
- Verify super admin `is_enabled` flag is checked at validation time (not just issue time) — disabled super admin tokens rejected even if still within expiry
- Verify guard rail: cannot disable super admin if no enabled OIDC provider exists
- Verify three-tier pipeline branches: super admin path, OIDC user path, OIDC agent path, public path, mixed states
- Verify client secret encryption at rest (DB stores ciphertext, not plaintext)
- Verify provider registry hot-reloads from DB on config change without service restart
- Verify identity.yaml → DB migration: field mapping correct, idempotent, database takes precedence after migration

**Frontend tests must:**
- Verify login page three-state rendering: super admin only (form), OIDC only (button), both (button + toggle)
- Verify identity provider config form: separate user/agent entries, field validation, enable toggle
- Verify test connection and test login modals without affecting active provider state

**Security invariants:**
- At least one test must assert that super admin credentials are never hardcoded in source code
- At least one test must assert that client secret is never returned in plaintext from any API response
- At least one test must assert that agent tokens are NOT validated against user provider (and vice versa)

Refer to `refine-oidc-integration-test-plan.md` for module-specific coverage and test file references.

## Platform Email & Account Lifecycle Testing

Changes that add a platform-owned outbound mail path, email verification, or password reset/change
for platform-issued accounts require:

**Pre-test checklist:**
1. `alembic current` equals the newest revision; `upgrade head` applied (platform email tables,
   `platform_users.email_status`/`email_verified_at`, `password_reset_requests`, credential columns,
   enum members)
2. Downgrade one revision then `upgrade head` round-trips on a scratch database
3. Pre-existing `platform_users` rows are backfilled `verified` with `email_verified_at` populated
4. The new secret-registry locations resolve through `secret_registry.require()` (platform scope =
   null tenant id)
5. `/start-app` healthy before E2E; a 500 on a platform-email route is almost always an unapplied
   migration or route ordering

**Non-negotiable test rules:**
- **No real email.** Every layer stubs the provider boundary (SMTP/SendGrid/Resend provider contract
  or an outbound double). The one real-backend E2E uses a local capture mailbox/stub provider so the
  real HTTP + migrated-database path is exercised without outbound mail.
- **Hard gate, not advisory.** A self-serve registration returns no access token and no session; an
  `unverified` account cannot sign in. Assert the *absence* of any token/session artifact on every
  registration, resend and confirm response — not only the failure branches.
- **Refuse before write.** A closed registration gate is asserted with zero rows created (account,
  tenant, membership, verification request).
- **One availability resolver.** The operator card and the visitor-facing gate are read from the same
  deployment state and must agree.
- **Redaction on the real row.** The persisted delivery record is inspected directly (no body, link,
  token or credential), not through a mock.
- **Enumeration checks are byte-identical.** Known, unknown and silently throttled addresses must
  produce the same status, body and next step.

**Backend tests must:** cover provider-family validation, credential preserve/patch, availability
precedence (including the equal-timestamp failure tie-break and disabled short-circuit), dispatcher
typed outcomes with no row into tenant notification tables, token digest determinism and purpose
separation, TTL/supersede/single-use, throttle derivation, `credential_version` invalidation, and
admission/gate decisions.

**Frontend tests must:** assert the four availability states, no credential echo, React Query
invalidation after each dialog (no manual reload), no token written to memory/local/session storage
on any verification path, and distinct honest copy per result state (success / expired / used /
superseded / missing token / not-configured).

Refer to `platform-email-and-account-lifecycle-test-plan.md` for module-specific coverage and test
file references.

## Production-Ready Configuration Testing

Changes involving startup dependency validation, environment-variable-based configuration resolution, or the consolidated setup tool require:

**Pre-test checklist:**
1. Control Center starts without Keycloak admin credentials (`KEYCLOAK_ADMIN` and `KEYCLOAK_ADMIN_PASSWORD` absent from environment)
2. All three backend services (CC, AR, CH) validate dependencies at startup and fail-fast with clear errors
3. Setup tool supports `--output json` for machine-parseable verification

**Backend tests must:**
- Verify Control Center `Settings` class does not load Keycloak admin credentials at runtime
- Verify `_initialize_agent_realm()` is NOT called during CC startup (only setup tool calls it)
- Verify PostgreSQL, OIDC, and Redis validation at startup: reachable → pass; unreachable → logged error + non-zero exit
- Verify Agent Runtime and Communication Hub validate Control Center reachability before certificate bootstrap
- Verify retry logic: transient failures within retry windows do not cause startup failure
- Verify configuration source logging: every connection logs source (env, yaml, or default); credentials redacted

**Setup tool tests must:**
- Verify all sub-commands (`identity`, `database`, `certificates`, `dev`, `verify`) are idempotent (run twice → "skipped" for all)
- Verify structured output: `created` / `skipped` / `error` indicators
- Verify credentials never appear in log output, error messages, or JSON output

Refer to `production-ready-configuration-test-plan.md` for module-specific coverage and test file references.

## Sandboxed Scripting & LLM Mocking

Agent-execution tests must not depend on real LLM APIs. A deterministic mock layer (`backend/app/services/agents/llm_mock_provider.py` — `MockChatModel`, a LangChain `BaseChatModel` subclass selected by `LangChainModelFactory` when `LLM_MOCK_MODE` is active; production default **off**) makes the full agent loop and script paths testable with zero LLM connectivity and zero cost.

**Requirements for agent-execution tests:**
- Run under the mock layer (scripted or replay mode) — no provider flakiness. CI sets `LLM_MOCK_MODE: off` as the production-safe default; test harnesses activate it explicitly.
- Determinism is itself tested: identical inputs + identical mock scripts → identical runs.
- Record/replay round-trips persist `LLMMockRecording` rows through the CC internal API (`/internal/llm-mock/recordings`, mTLS-only; AR never touches the DB); a missing `recording_key` in replay fails with a clear typed error.
- Model-backed (semantic-bridge) script steps route through the mock layer in mock mode — zero-LLM coverage for scripts with LLM bridge steps.
- Prompts sent to the mocked LLM are deterministically assertable (content + structure).
- Zero-LLM E2E: `e2e/tests/agent-zero-llm-execution.spec.ts` runs a full agent execution with the mock provider in the CI `e2e-test` job; backend end-to-end coverage in `backend/tests/e2e/test_agent_execution_e2e.py`.
- The same mock-aware path feeds the script generate→test→refine loop (repair generator receives the sandbox capability contract).

Refer to `sandboxed-scripting-test-plan.md` for module-specific coverage and test file references.

### Conversational Turn Durability — Restart, Failover & Exactly-Once Verification

Durable-state behaviour cannot be proven by a single-process test, so these changes add four required
patterns:

**1. Three-way state agreement.** A pause/resume scenario must assert agreement between (a) the
durable record (`state`, `outcome`, `write_applied`), (b) the derived/interaction state that drives
the UI (e.g. `ConversationActivity.state` + `active_resume_id`), and (c) what the operator actually
sees. Asserting only an HTTP status is insufficient — divergence between the three is the defect
class this pattern exists for. The same rule applies to activity state: "shown as waiting" must
equal "actually answerable".

**2. Restart / failover as first-class cases.** Backend end-to-end suites simulate discard-and-resume
(two store/instance objects, a second simulated runtime instance, claim lease expiry) so
instance-independence is proven in-process and deterministically; genuine process restarts of each
service are recorded as **manual drills** with log evidence (see
`test-plans/resumable-turn-test-plan.md`) because real process lifecycle is not reliably automatable
in CI. Failover assertions must show the lifecycle state is unchanged by lease expiry.

**3. Exactly-once as a testable invariant.** Duplicate delivery must be generated deliberately at
every layer — repeated HTTP call, re-delivered WebSocket frame, concurrent submissions and a retry
after instance change — and each test asserts exactly one execution, one applied write and one
outcome record. Idempotency keys/markers are verified to commit atomically with the write (rollback
clears them), and a retry after a *failed* commit must still perform the write (no false
"already applied").

**4. Durable payload hygiene.** Any persisted resume/checkpoint payload is content-scanned for
credential-shaped material, and the byte cap is asserted by pushing an oversized payload.

Refer to `resumable-turn-test-plan.md` (durable pause/resume) and
`conversation-intervention-test-plan.md` §8 (persisted activity state) for module coverage.

### Live verification of streaming & intervention flows

Some behaviours cannot be proven in-process: WebSocket keepalives, whole-turn watchdogs, client
reconnect/re-merge, approval round-trips and end-session cancellation all depend on the real
CC → CH → AR hop and the real socket. The established pattern (introduced by
`control-center-chatbot`) is a **live verification run** rather than a mocked test:

- Run the real stack (frontend dev server + CC + CH + AR) with the LLM mock enabled in
  `scripted`/`delay`/`hang` mode; drive it through the Vite-proxied WebSocket exactly as the
  browser would (`scripts/fix-*-live*.cjs` style harnesses), never through a direct service call.
- `LLM_MOCK_DELAY_SECONDS` (slow model) and `LLM_MOCK_HANG=1` (never-returning model) are the
  supported fault-injection knobs; a deterministic scripted reply (`tmp/*-scripted*.json`) makes
  the turn's tool-selection and final text assertable.
- Assert the transport facts the unit layer cannot: heartbeat cadence, socket survival past the
  idle boundary, terminal status events, exactly-once persistence of the error turn, prompt
  cancellation on end-session, and that an approval actually performs the real write (verify the
  created resource afterwards through the REST API).
- Live runs are **evidence, not a substitute** for the deterministic suites: they complement the
  unit/integration tests and are recorded with an explicit PASSED marker in the fix log. They are
  not wired into CI (they need a live stack and a seeded tenant), so a skipped live run is never
  reported as a pass.
