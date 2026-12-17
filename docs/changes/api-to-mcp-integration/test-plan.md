# Test Plan: API-to-MCP Integration

**Change**: `api-to-mcp-integration`
**Date**: 2026-12-16
**Status**: Implemented — automated tests added for all layers; execution/final verification pending
**Scope**: `has_db_changes: true`, `has_ui_changes: true`, `has_architecture_changes: true`
**Sources**: [`prd.md`](prd.md) · [`tech-spec.md`](tech-spec.md) · [`data-model.md`](data-model.md) · [`implementation-plan.md`](implementation-plan.md) · [`architecture.md`](architecture.md)

---

## 1. Test Strategy

This change turns the existing MCP tool-server registry into a **shared tool registry** for two sources (`kind=mcp` and `kind=api`), projects curated OpenAPI operations into ordinary `McpTool` rows, executes them through a new Control Center REST executor behind the unchanged internal proxy, and reuses the session/credential, permission, skill-binding, lazy-dispatch, Communication Hub, and Control Center Assistant paths. The risk is therefore not only new code but **regression at every reused seam** plus **secret/tenant boundary violations** in a new outbound-call path.

Two approved capabilities carry their own explicit risk: a **persisted full operation catalogue with in-place exposure toggling** (exposure must change availability without a re-import or a new version while preserving stable tool rows, permission grants and skill bindings) and a **version-based upgrade/activation/rollback model** (a saved newer specification must never affect agents until the administrator explicitly activates a version; only one version is active, and rollback must restore availability without losing grants, bindings or sessions).

Testing is **assertion-first on observable outcomes**: a passing test names the stored row/column, the HTTP status and structured error, the projected tool field, the catalogue/CH response, the decrypted-vs-redacted log check, or the rendered UI state. Tests that only assert a component renders are not acceptable.

### Database-change obligation (CRITICAL)

`.change.yaml` declares `has_db_changes: true`. Therefore:

1. **Real schema verification** — backend migration/schema tests query the real migrated Postgres database (`information_schema`, enum labels, nullability/defaults, unique constraints, FK cascade) and include **negative constraint tests** (attempt the violating insert/update and assert rejection). This includes the version model: `ApiIntegrationVersion` snapshot/status/`base_url`/traceability fields, `ApiIntegrationProfile.active_version_id`, version-scoped operations with simplified sync status, and the version-status/parse/sync-status enums (no import-review or change-set entity).
2. **Real-backend data backfill** — prove pre-existing MCP servers read as `kind=mcp` and non-draft after `alembic upgrade head`, that any pre-existing API integration data retains coherent defaults (a valid active version pointer or none, exposure flags, pending/active/inactive sync status), and that no existing row/data is lost.
3. **Migration round-trip** — `alembic downgrade -1` then `alembic upgrade head` succeeds on a database containing existing MCP data.
4. **Pre-test checklist** — before running backend or real-backend E2E tests, confirm `python -m alembic current` equals the new head revision; if not, run `python -m alembic upgrade head` and restart backend services. The backend test fixture must apply migrations before the suite runs.
5. **At least one real-backend E2E** — `e2e/tests/api-integrations.real-backend.spec.ts` must hit the live backend (no `page.route()` mocks), labelled `test.describe('Real Backend Integration - api integrations')`, exercising create → initial import (version 1) → curation/exposure toggle → session → activate version 1 → upload newer spec → compare/save version 2 (active unchanged) → decline activation → activate version 2 → verify availability → rollback to version 1 → verify restoration against the migrated database. Mocked E2E passing is not sufficient.

### Test layers

| Layer | Framework | Location | Covers | Bar |
|---|---|---|---|---|
| Backend unit (pure logic) | pytest | `backend/tests/unit/`, `backend/tests/services/` | OpenAPI importer parsing/validation/schema conversion/key derivation/tool-name dedup/full catalogue & stable identity facts/`base_url` snapshot, changed-operation classification helpers, resource manifest, cc naming, assistant parity metadata, `_apply_read_schemas` `get_fields` (`test_operation`), picker-independent model helpers | 100% pass; every structured error/warning asserted |
| Backend service / DB | pytest + test DB | `backend/tests/services/` | Curator/projector lifecycle, activation gate, initial version-1 catalogue, in-place curation, stable tool projection/repoint, version compare/save-only-when-changed/activation/rollback/traceability, API session service, REST executor (mocked HTTP/vault, active-version base URL), model constraints | 100% pass against migrated test DB |
| Backend DB / migration | pytest + real Postgres | `backend/tests/db/`, `backend/tests/services/test_api_integration_models.py` | `information_schema` assertions, enum labels (version status, parse, sync status without `removed`), defaults, unique constraints, negative inserts, version entity/fields and active pointer, backfill, downgrade/upgrade | 100% pass against real Postgres; skip reported, never silent |
| Backend API / integration | pytest + in-process app + test DB | `backend/tests/api/v1/`, `backend/tests/integration/` | API routes (incl. version list/compare/save/operations/activate/discard), permission gating, tenant isolation, internal proxy dispatch, tenant-slug isolation, management parity end-to-end | 100% pass |
| Communication Hub | pytest | `backend/tests/communication_hub/` | MCP protocol `tools/list`/`tools/call` exposure of active-version exposed API tools; inactive/draft/disabled/absent hidden; re-enable/rollback restored; transport-only no credentials | 100% pass |
| Frontend unit / component | Vitest + RTL | `frontend/src/__tests__/` | List with active-version indicator, wizard (read-only snapshot + Upgrade entry, in-place curation), operation catalogue & versions dialog, concise upgrade screen, activation/help dialogs, sessions manager, hooks/invalidation, resource manifest mirror, navigation, Skill tool picker model + dialog incl. unavailable bound tools, SkillEditor integration; on-demand help popovers (`HelpPopover`/`VersionHelpDialog`) open moved copy and close | 100% pass; run with JSON reporter |
| E2E mocked | Playwright | `e2e/tests/` | List/wizard/sessions/catalogue toggling/version list/upgrade→save→activation prompt/rollback/discard/delete/permission flows and skill tool picker over `page.route()` mocks, opening help popovers where moved copy is asserted | 100% pass |
| E2E real backend | Playwright | `e2e/tests/api-integrations.real-backend.spec.ts` | Unmocked create → import version 1 → toggle → session → activate → upload newer spec → save version 2 → decline → activate → rollback to version 1 → verify catalogue/availability on migrated DB | 100% pass when stack/token provided; skip reported |
| Manual / exploratory | — | — | Live external API call per auth mode, unreachable API, rejected credentials, large catalogue picker, reopened draft, concurrent curation/activation, rollback with changed base URL | Operator sign-off recorded in test report |

### Test data and isolation rules

- Identifiable prefixes: `e2e-apiint-<timestamp>`, `e2e-apislug-<timestamp>`, `e2e-version-<timestamp>`, `test-mcp-<timestamp>`; every write scenario cleans up (delete integration/session or roll back) and cleanup is asserted.
- Two tenants required for every isolation scenario: root tenant plus a second tenant created by fixture; cross-tenant assertions use the second tenant's identifiers against the first tenant's session.
- No test asserts a stored secret value in plaintext; any assertion on credentials checks the configured indicator and redaction, not a rendered value.
- Existing MCP Hub, skill dispatch, management-tool and CH suites are regression gates; their asserted semantics must not change.

---

## 2. Coverage Areas

### 2.1 Database migration & schema

| Area | Why critical | What tests must prove |
|---|---|---|
| New tables & enums | Foundation for the entire module; missing/incorrect migration yields 500s at runtime | `api_integration_profiles`, `api_integration_versions`, `api_operations` exist with expected columns, enums (version status, spec source format, parse status, http method, sync status), FKs and cascade behaviour via `information_schema`; no `ApiSpecImport`/`ApiOperationChange` tables |
| `McpServer` discriminator & `draft` status | Shared registry identity; wrong default breaks existing MCP servers | `kind` enum has `mcp`/`api`, non-null default `mcp`; `status` contains `draft`; pre-existing rows read `kind=mcp` and non-draft after migration; tool-server `base_url` is a mirror column only |
| `McpTool.api_operation_id` | Stable projection link without altering MCP tools | Column exists, nullable, unique; MCP tools have `NULL`; `server_id` remains mandatory; one row per integration+identity across versions |
| Constraints & negative tests | Data integrity and per-tenant uniqueness | Duplicate `operation_key` within one version rejected; duplicate `version_number` per profile rejected; duplicate `tool_name` per tenant rejected; duplicate `api_operation_id` rejected; duplicate session name per server rejected; cross-profile FK behaviour verified; at most one default session enforced |
| Backfill & round-trip | Upgrade must not damage existing data | Existing MCP dataset unchanged; downgrade then upgrade succeeds; no data loss; pre-existing API data reads with coherent defaults (active pointer or none, exposure flag, pending/active/inactive sync status) |
| Secret location | No second secret model may appear | No new secret column/location; API session credentials stay in the existing protected `McpSession` envelope; profiles/versions/operations/change summaries carry no credential material |
| Tenant inheritance | Fail-closed tenancy | Profile/versions/operations have no own tenant column and resolve through the tool server; projected tool `tenant_id` equals owning server `tenant_id` |
| Version entity & active pointer | The version model is the upgrade/rollback foundation | `ApiIntegrationVersion` carries `version_number` (monotonic unique per profile), status (`draft\|active\|inactive`), spec metadata, authoritative `base_url` snapshot, nullable `source_url` (migration `57c25f6b3639` adds/drops it), source document, hash, parse status/warnings, `base_version_id`, display-only `change_summary`, creator/created-at and activator/activated-at; `active_version_id` nullable and at most one version per profile is active; version-scoped operations use sync status `pending\|active\|inactive` (no `removed`) |
| Version constraints (negative) | Invalid version state must not be storable | Duplicate version number per profile, duplicate operation key within a version, invalid active-version pointer, or persisted `invalid` parse status rejected; operations/versions per version are version-scoped and cascade on profile delete; no per-change resolution columns exist |

### 2.2 OpenAPI 3.x importer

| Area | Why critical | What tests must prove |
|---|---|---|
| JSON + YAML parsing | Both required inputs; YAML is the common real-world format | Valid OpenAPI 3.x documents in both formats parse to the same operation catalogue and metadata (including `spec_title` from `info.title` and `spec_version` from `info.version`, falling back to the OpenAPI protocol version); content hash computed |
| Version/structure validation | Unsupported inputs must be rejected with actionable errors, never partially applied | Swagger 2.0 rejected; unsupported version rejected naming allowed versions; malformed JSON/YAML rejected with field/path; missing `info`/`paths` rejected |
| Schema conversion | Tool arguments depend on it; wrong conversion breaks agent calls | Path/query/header/cookie parameters and request body convert to one JSON schema (required, types, enums, descriptions, nested body, `additionalProperties` policy); response schema view derived from selected success response |
| Key & tool-name derivation | Naming collision silently shadows tools | `operation_key` from `operationId` else normalised method/path; deterministic dedup within integration; `tool_name` is `<slug>____<operation>` (four underscores) unique per tenant across MCP and API tools |
| Credential hygiene & warnings | Specs may embed credentials or odd metadata | Credential-bearing server URL rejected or stripped with no plaintext credential in stored source document; non-blocking warnings (missing operation id, multiple servers) returned; status reflects valid-with-warnings |
| Specification URL fetch & saved source | Admins should import/upgrade from a hosted spec URL and re-retrieve later | `POST /api-integrations/spec-fetch` accepts an absolute http/https URL without embedded credentials, refuses redirects with an actionable error, bounds timeout (20s) and size (5MB), returns content + detected format; invalid/credentialed/non-http URLs return structured errors; `source_url` saved in version summary/detail and inherited across upgrades unless replaced (content-verified upgrade keeps saved URL); failed fetch creates no version and leaves active version untouched |

### 2.3 Curator & projector lifecycle

> Note: for an integration that already has an active version, a newer specification is handled only through the version flow (§2.12): compare against the active version, save a non-active new version when something changed, then activate with confirmation. Direct re-import replacement is not offered once a version exists, and curation edits never create a version.

| Area | Why critical | What tests must prove |
|---|---|---|
| Subset selection | Only chosen operations should be exposed | Selection toggles persist; unselected operations remain curation-only; counts update |
| Effective description precedence | Agent relies on the authored description | Curated description wins when non-empty, otherwise API description, otherwise the operation summary; effective description returned and projected (backend `effective_description`/`_effective_description` and frontend helpers/normalizer agree) |
| Activation gate | Draft must expose nothing until every prerequisite holds | Every failure path (no version, no exposed operation, empty effective description, no usable/configured session, invalid/reserved slug, tenant-wide tool-name collision) returns structured error, leaves draft, projects no tools |
| Projection on activation/rollback | Registry visibility & permissions depend on it | One stable `McpTool` per integration+operation identity with name, effective description, input schema, `api_operation_id` repointed to the target version's operation, tenant stamp; selected operations active, absent/unselected deactivated; server becomes active; first activation timestamp set; operations sync status matches |
| Deactivation/reactivation | Must hide without destroying grants/bindings | Deactivate hides tools (`is_active=false`, operations inactive, server inactive) while preserving `ToolPermission`, `SkillToolBinding`, role-session rows; reactivation projects the active version's enabled operations only |
| Versioned upgrade (see §2.12) | Real specs evolve; no silent change or description loss | A newer spec is compared with the active version, saved only as a non-active version when something changed, and never affects agents until activation; matching operations carry forward exposure/curated descriptions; added operations default unexposed; invalid specs create no version |
| Deletion & slug reuse | Proves true deletion, frees namespace | Delete removes profile/versions/operations/projected tools/grants/bindings/sessions/credentials; slug immediately reusable by a new integration |
| Draft re-open & wizard stage | Staged flow requirement | Derived stage reflects aggregate state; persisted work survives reopen; active edit does not reactivate or change status |
| MCP isolation | Existing MCP behaviour must be untouched | MCP rows never `draft`; MCP Hub server routes exclude/404 `kind=api`; MCP sync/proxy/session flows unchanged |

### 2.4 Sessions & secrets

| Area | Why critical | What tests must prove |
|---|---|---|
| Multiple named sessions | PRD core requirement; per-environment credentials | Multiple sessions with distinct names allowed; duplicate name per server rejected |
| Supported auth subset | Unsupported auth would fail silently at call time | `api_key`, `bearer_token`, `basic_auth`, `none` accepted; `oauth2`/`passthrough` rejected on create/update for `kind=api` |
| Auth detail validation | Activation must not succeed with unusable session | `api_key` secret required plus preset config (default `bearer`/`as_bearer: true` sending `Authorization: Bearer <key>`, `x_api_key` header, `query` parameter name, or `advanced` header name + `value_template` that must be non-empty and contain `{api_key}`); bearer token required; basic username+password required; `none` requires no secret; missing required details rejected or block activation with structured message |
| Default-session rules | Runtime resolution depends on it | One default per server; sole session treated as default; setting a new default clears the old; deleting default requires another default when sessions remain; count/default indicators update immediately |
| Configured indicators & omission/rotation | Secret protection guarantee | Responses/serializers expose configured indicator only (never value/ciphertext); omitting secret on update preserves stored value; rotating updates the same session row without duplication |
| `credential_config` hygiene | Non-secret metadata must stay non-secret | Only carrier/scheme/template metadata stored there (e.g. `{in,name}`, `{in:'header', name:'Authorization', as_bearer:true}`, optional `prefix`, and non-secret `value_template` that must contain the `{api_key}` placeholder — empty/missing-placeholder templates rejected); secret exists only in encrypted envelope; no plaintext/ciphertext in spec/URL/response/log |
| Session deletion | Credentials must not linger | Deleting session deletes protected credentials and updates indicators/count |
| Role-bound reuse | Agent parity path | `AgentRoleMcpSession` resolves for `kind=api` server; role-bound session preferred over default at call time |
| Active toggle | Hide without deleting | Inactive session is not resolved for calls while its credentials remain stored |

### 2.5 REST executor & dispatch

| Area | Why critical | What tests must prove |
|---|---|---|
| Kind-based dispatch | Single proxy contract, two backends | `kind=mcp` takes existing engine path (existing tests green); `kind=api` takes REST executor; wire request/response contract unchanged |
| Shared pre-execution | Fail-closed validation & tenant scoping before any network call | Canonical name resolution tenant-scoped; inactive/draft/disabled/absent-in-active-version tools rejected; input validated against schema; unknown tool rejected |
| Request building | Correct outbound call shape | Method + path-template substitution; query/header/cookie parameters; JSON body; nested body fields; base URL joined with operation path |
| Auth application | Credential must be applied per session config | Each of the four auth modes applied correctly from non-secret config + decrypted secret; API-key `as_bearer` sends `Authorization: Bearer <api_key>` (with optional `prefix`) instead of a literal carrier/header name; API-key `value_template` renders `{api_key}` into the configured header/query/cookie key and value for full custom header control; `none` sends no auth material |
| Session resolution & decryption boundary | Secret protection is CRITICAL | Role/identity-bound session preferred, then default, then sole active session; missing session/credential yields structured error; decryption happens only in CC at call time; secret appears in no result/error/log line (capture-assert absence) |
| Result/error mapping & timeout | Agent-facing consistency | 2xx maps to standard tool result; HTTP error status, transport failure, timeout, rejected credential map to existing tool-error semantics with readable non-secret message; bounded timeout enforced |
| Tenant isolation | Tenant boundary must hold on new route | Tool and session/credential resolved in calling tenant; cross-tenant tool id/name not resolvable; internal proxy fails closed without signed tenant headers and service certificate |
| Tool test & catalogue | Admin/registry reuse | Tool test executes API tools through shared dispatch; `GET /mcp/tools` includes projected tools with owner kind/status, preserving paging/sorting and cc visibility |
| Operation test (any version) | Administrators must validate configuration before activating a version; testing must not change live behaviour | `POST /api-integrations/{id}/versions/{version_id}/operations/test` executes the specified version's operation through `RestExecutor.execute_operation` using that version's `base_url` snapshot and the integration's shared sessions: works for draft, active and historical versions, requires no activation or exposure, leaves tools/active version unchanged; unknown operation key returns 404; input validation failure returns `success=false` with a readable error; version-mismatched operation rejected; no credential/ciphertext in `result`/`error`/`raw_response` |
| No secret to AR/CH | Service segregation | CH receives results only; no credential crosses to AR/CH; structural segregation assertions remain valid |

### 2.6 Tool registry reuse, permissions, CH exposure

| Area | Why critical | What tests must prove |
|---|---|---|
| Canonical naming & slug collisions | Shared tenant namespace across both kinds | Reserved slugs (`system`, `decision`, `cc`) rejected; duplicate slug rejected across MCP and API; tool-name collision revalidated on slug/import |
| Permission grants | Same permission path as MCP | `ToolPermission` grants/denies projected tools by role; ungranted role denied; no tool-source branch in permission resolution |
| Skill binding & lazy loading | Unchanged mechanics requirement | Projected tools bind via `SkillToolBinding`; lazy descriptors list them via `load_skill`; `use_skill_tool` re-validates binding/membership/input and invokes through CH→CC |
| CH MCP protocol exposure | External clients must see active permitted API tools | `tools/list` lists active permitted API tools with canonical names; `tools/call` invokes and returns result; permission filtering per tenant; inactive/draft/disabled/absent hidden and rejected fail-closed |

### 2.7 Resource type manifests

| Area | Why critical | What tests must prove |
|---|---|---|
| Backend manifest registration | Missing registration causes 403 for everyone, including wildcard admins | `integration::api_integration` declared with `read`, `manage` and present in the `integration` module group; manifest validation test passes |
| Wildcards & policy selectors | Permission UX and containment | `integration::*` and `*::*` cover the new type; policy editor selector endpoints include it; `read` allows reads but not mutations (403); no-permission user denied module routes |
| Frontend mirror | Two manifests must not drift | Mirror test asserts frontend manifest/group membership/actions match backend exactly |

### 2.8 Control Center Assistant parity

| Area | Why critical | What tests must prove |
|---|---|---|
| Family registration | Parity is a top-priority rule | `cc____` create/update/list/get for `api_integration` and `api_session` registered with parity metadata mapped to `integration::api_integration`; no delete/revoke tool exists; schemas declare direct fields (`spec_source_url`, update-time `spec_content`/`spec_format`/`spec_source_url`, `slug` update rule, `candidate_spec_source_url`, `activate_integration`/`deactivate_integration`) and the read-only `test_operation` object via `_apply_read_schemas` `get_fields` |
| Form parity & preview/approve | Writes must match web forms and never surprise | Full field set preserved through CH→CC: create/update accept initial URL import, update-time initial spec import while no version exists, slug update while no spec/tools exist (backend enforces immutability), upgrade save with `candidate_spec_content` or `candidate_spec_source_url`, curation entries and integration lifecycle flags; `SpecFetchError` returns structured errors; writes return canonical preview requiring approval; rejection/timeout writes nothing; applied-marker behaves as existing families; no automatic activation |
| Credential boundary | Assistant must never see or write secrets | Serializers emit indicators only; credential fields not accepted by assistant create/update; omission preserves stored secret; previews contain no secret/ciphertext; `credential_config` schema description documents presets (`as_bearer`/`prefix`, `X-API-Key`, query, cookie, `value_template` requiring `{api_key}`) without accepting values |
| Parent scope & validation | Sessions belong to an integration | `api_session` resolved by parent id or name within tenant; invalid/missing parent rejected; duplicate/reserved slug, bad auth type, malformed spec, invalid URL return structured actionable errors the assistant can correct; `test_operation` validates `operation_key`/`tool_input` and returns structured validation failures |
| Operation test diagnostic | Read-only assistant check must not change live behaviour | `get_api_integration` with `test_operation {version?, operation_key, session_id?, tool_input?}` resolves the requested/default version (active else latest), validates input and calls `RestExecutor.execute_operation` with shared sessions returning `test_result {success, result, error, version_id, version_number, operation_key}`; requires `read` permission, no approval, creates no version and leaves active/exposure state unchanged |
| Permission & tenant | Management runs as requesting user | Calls run under requesting user's permissions and tenant; lacking permission denied; cross-tenant ids not resolvable |
| Seeding & knowledge | New tenants must get tools automatically | Seeder provisions cc rows and bindings idempotently per tenant (re-run no duplicates); knowledge search returns API-integration facts covering source URLs, slug edit rule, `test_operation`, lifecycle flags and credential presets |

### 2.9 Frontend

| Area | Why critical | What tests must prove |
|---|---|---|
| Navigation & routes | New module entry must be distinct and permission-filtered | API Integrations item appears under Integrations, separate from MCP Hub, subject to permission; list/new/edit routes resolve |
| List page | Primary management surface | Summary counts, status chips, session count, exposed count, last updated, loading/empty/error states; delete dialog shows impact, confirms, refreshes list immediately without page reload; dialog errors follow project standard |
| Wizard | Staged setup is the core authoring flow | Stepper navigation preserves entered work; stage reachability derives from persisted state; reopen draft/active rehydrates; active edit saves without reactivation; validation and server errors shown inline; advancing (Next) persists in-place curation — there is no duplicate "Save curation" button; wizard page container has bottom clearance so action buttons do not overlap the fixed Control Center assistant FAB |
| Spec import & curation steps | Import rejection and description override drive quality | Invalid initial spec shows actionable error without losing work; valid shows metadata/warnings/full catalogue; Specification URL field + Load from URL fetches via `spec-fetch` and passes `source_url`; edit mode shows a read-only spec snapshot (incl. saved URL) with an Upgrade entry; curation provides search/select/schema view/description override/effective description/bulk select/clear and saves in place; description editing (field/helpers/missing hint) is hidden unless the operation is exposed; method/URL prominent with subtle summary and tool name only when exposed; description typing is held in row-local state and committed to the parent catalogue on blur (effective-description helper updates locally while typing; memoized rows avoid full-list re-renders per keystroke); summary stands in as description when API description is absent |
| Sessions manager | Credential UI must never leak secrets | API auth subset only; authentication method defaults to bearer token (bearer-first ordering) with a help popover explaining the methods; API-key `How the key is sent` preset selector defaults to `bearer` (`credential_config` `{in:'header', name:'Authorization', as_bearer:true}`) and offers `x_api_key` (`{in:'header', name:'X-API-Key'}`), `query` (editable parameter name, default `api_key`), and `advanced` (custom header name + header value template with `{api_key}`, rejecting templates without it); existing configs read back into the matching preset; default/active/configured indicators; blank secret preserves stored value; rotation updates same session; delete/default handling; no secret rendered; standard dialog error display |
| Dynamic schema form | Tool input schemas may use unions/`anyOf`/untyped fields; dropping fields breaks required inputs | `DynamicSchemaForm` does not drop properties lacking an explicit primitive `type`; array/object/union (`type: [...]`), `anyOf`/`oneOf`/`allOf` and untyped properties render a JSON text fallback with required markers (e.g. Resend `/emails` required `to` field); `integer` renders as a number input; form↔raw JSON switching in test dialogs preserves values |
| Operation test dialog | Admins need to try an operation without activating a version | "Test tool" action on a catalogue row opens the test dialog; sessions are fetched from `/api-integrations/{id}/sessions` with the default/sole active session preselected; typed or raw JSON input with form↔raw JSON sync; `OperationSchemaPreview` available for the tested operation; title/tool-name hidden when the operation is not exposed; on completion a separate `Test result` dialog shows a success Alert + read-only formatted JSON or a failure Alert with the error message (HTTP/API exceptions also surfaced there; no inline result block); dialog errors standard; test works for draft/active/historical versions and never renders credentials; the MCP Hub `TestMcpToolDialog` is API-aware (API session endpoint/label, no passthrough), syncs form↔raw JSON, offers a "View schema" toggle and opens the same dedicated `Test result` dialog (success/failure/invalid JSON) |
| Concise upgrade screen | Admins need a clear, safe upgrade flow | Source panel supports paste/upload or Specification URL + Load from URL preselecting the saved `source_url`; source explanatory copy lives in a `HelpPopover`; compare shows only changed operations; a zero-change compare stays on the source step showing `No changes — no new version was created` without entering the candidate editor or calling save; candidate operations hide description editing on unexposed rows and keep schema preview; save creates a version only when changed; activation prompt (Activate/Not now); collision/invalid/no-change errors; help dialog behind help icon (draft item included); source/`footerHint`/`descHint` removed |
| Review/finish | Activation gate must be visible | Summary, Save as Draft, Activate with structured prerequisite errors staying draft, Save Changes active, deactivate/reactivate status update |
| Hooks/invalidation | Stale lists/hidden tools are a recurring bug class | Mutations invalidate list/detail/operations/sessions plus shared tool/server catalogue keys after activate/deactivate/delete/import |
| i18n & dialog standards | Project conventions (Critical) | All new visible strings use `t()`; dialogs use error-state + `PermissionDeniedAlert` first in content, cleared on open/close |
| Skill tool picker | PRD optimization requirements | Search name+description; owner display-name filter + clear; grouping with display name/kind/active-inactive badge and selected-of-total; visible selection count; description reveal only when present and never toggles selection; group bulk select/clear respecting locked entries; large-catalogue paging stability; cc entries pinned read-only; existing SkillEditor semantics preserved; title help popover carries moved subtitle/descriptions/generate/cc/noMatch copy |
| On-demand UI help | Project convention (CRITICAL — reduce UI noise) | Touched API Integrations and skill-picker surfaces render no default explanatory subtitle paragraphs, long helper texts or info Alerts; moved copy lives behind `HelpPopover` (`?` icon with tooltip/aria-label) or `VersionHelpDialog`; only short labels/placeholders/status chips/validation errors/blocking warnings remain inline; help opens on click and closes (Escape/close), tests open help before asserting moved copy; all help copy via `t()` |

### 2.10 Operations, failure visibility & security

| Area | Why critical | What tests must prove |
|---|---|---|
| Outbound observability/logging | Operators must diagnose failures without secrets | Call attempts/outcomes logged/traced; log capture contains no credential/secret/ciphertext; existing log-redaction suite extended |
| Failure visibility | Unreachable API vs rejected credential vs timeout must be distinguishable | Structured, distinguishable errors returned to tool result and tool-test surface; messages readable and non-secret |
| Secret audit | Compliance requirement | No plaintext/ciphertext credential in API responses, list/detail, assistant previews, logs, or non-envelope DB columns |
| Service segregation | Top-priority rule | Only CC touches DB and external APIs; AR/CH gain no DB access; internal endpoints fail closed (401) without signed headers |

### 2.11 Persisted operation catalogue & in-place exposure toggling

| Area | Why critical | What tests must prove |
|---|---|---|
| Full catalogue persistence per version | The entire API must stay available for later curation; only a subset is exposed | A version's import persists every operation (exposed and unexposed); unexposed operations remain stored/visible and distinguishable; old versions keep their own rows; catalogue survives navigation, reopen and restart |
| Toggle without re-import or new version | PRD capability: exposure is independent of import and versioning | Enable/disable any stored operation with no spec upload and **no new version**; `is_selected` changes and derived exposed count updates immediately; version number/status unchanged |
| Active-version immediacy | Availability must be correct for skills, agents, picker and MCP clients | Enabling on the active version creates/reactivates the stable tool row immediately (visible in catalogue, picker, CH `tools/list`, callable); disabling hides/unavailable it immediately and rejects direct calls fail-closed; tool name/identity unchanged |
| Grants & bindings preserved | Reconfiguration must never be required after a temporary disable | Disabling preserves the tool row, `ToolPermission` grants and `SkillToolBinding` rows; re-enabling restores availability and existing bindings/grants work without change |
| Draft/inactive-version semantics | Nothing may be exposed before that version is active; selection still persists | Toggling a draft/inactive version persists its curation with no agent-facing effect; activation of that version later projects only its enabled operations; view-only inactive versions reject edits |
| Absence semantics (no removed status) | Absence from a version must not corrupt other versions or persisted configuration | An operation absent/unselected in the active version is hidden/unavailable; its stable tool row, grants and bindings remain stored and are restored when a version containing it is activated; no `removed` sync status exists |
| Tenant isolation & errors | Toggle must not cross tenants or mutate unknown rows | Other-tenant, unknown, or view-only operation ids return 404/conflict; no cross-tenant state change |
| Picker/availability reflection | Skill authors must see unavailable bound tools without losing bindings | Operations disabled/absent in the active version are not selectable catalogue options; bound references remain visible checked-disabled/unavailable; re-enable or activation of a version containing them restores selectable state |
| Assistant parity | Conversational curation follows the write confirmation rule | Assistant proposes exposure/description changes for a version with canonical preview/approval; rejection/timeout writes nothing; no new version is created; no auto-apply; permission/tenant scoped |
| Catalogue & versions UI | Primary admin surface for catalogue/toggling/version inspection | Full catalogue of the selected version incl. unexposed, All/Exposed/Not exposed filter, search, per-row toggle with immediate counts/availability messaging, exposed/hidden distinction, binding count, prominent method chip + bold monospace URL, subtle summary, tool name only on exposed rows, no separate availability text label (status chip remains), and `OperationSchemaPreview` ("View schema") on every row; version list with status/counts/created/activated and View/Activate; view-only banner for inactive versions; help icon for explanations; labels translated |
| Operation identity stability | Naming collisions silently shadow tools | `tool_name` derived from stable identity is immutable across versions; duplicate tool name within tenant rejected on save/activation (including retained older tool rows); an identity change is a new row/name, not an in-place rename |

### 2.12 Version lifecycle, upgrade, activation & rollback

| Area | Why critical | What tests must prove |
|---|---|---|
| Version 1 & version snapshots | The version is the durable snapshot; initial setup must not expose tools | Initial valid import creates version 1 (`draft`) with full catalogue unexposed, spec metadata, authoritative `base_url`, nullable saved `source_url` (when imported/fetched from a URL), creator/created-at; invalid import creates no version; integration remains draft until activation |
| Operation URL import & saved source URL | Admins should import/upgrade from hosted specs and re-retrieve later | Initial import, compare and save accept `source_url` (content optional); the resolved URL is saved on the version and returned in summary/detail; upgrades inherit the saved URL unless a new URL is supplied and a content-verified upgrade keeps it; invalid/non-http/credentialed URL or fetch failure returns structured errors, creates no version, and leaves active state untouched |
| Concise changed-operation comparison | Upgrade UX must show only what changed, with no review workflow | Compare against the **active version** by stable identity returns only added/removed/modified operations with changed-fact labels; unchanged operations are not listed and create no rows; no version is created by compare; a zero-change compare is a no-op keeping the upgrade screen on the source step with `No changes — no new version was created` (no candidate editor, no save call) |
| Candidate defaults & copy-forward | Curation must survive into a new version | Matching operations carry forward `is_selected` and `curated_description` while adopting new spec facts; added operations default unexposed; modified operations keep the curated description unless edited in the candidate; effective description falls back to summary when API description is absent |
| Save-only-when-changed | Routine work must not create version churn; no silent creation | Save creates a new non-active `draft` version only when the specification or candidate curation actually changed, with next `version_number`, `base_version_id`, `change_summary`, creator, and inherited/saved `source_url`; identical save returns "No changes" and creates nothing; invalid spec creates nothing; tenant-wide tool-name collision blocks save with an actionable error; active version/tools/agents untouched |
| Activation confirmation | Nothing may cut over without deliberate confirmation | After saving a changed version the user is prompted Activate / Not now; declining leaves the new version saved as draft and the current active version serving unchanged; no automatic/background activation |
| Explicit activation & rollback | The only cutover must be correct in both directions | Activating any version demotes the previous active to inactive, promotes the target with activator/activated-at, updates `active_version_id`, and enforces exactly one active version; activating an older version is a rollback |
| Stable projection & preserved configuration | Version switching must not lose access configuration | Activation repoints/updates one stable tool row per identity (api_operation_id to target operation, description/input schema), activates selected, deactivates absent/unselected, and preserves rows/grants/bindings; rollback restores prior availability; no duplicate tool rows |
| `base_url` authority & mirror | Outbound calls must use the active version's target, not stale data | REST executor uses the active version's `base_url` snapshot as call target; activation/rollback updates the shared tool-server display mirror; a deliberate mirror/snapshot mismatch proves the mirror is never used for calls |
| Sessions shared, not versioned | Credentials must not be switched or duplicated by versions | Sessions/credentials are integration-level and unchanged by upgrade/activation/rollback; calls under any active version use the same resolved session; omission/rotation/default rules unchanged |
| Traceability | Compliance requires who created/activated what and when | Each version records creator/created-at and activator/activated-at; version list ordered with status/counts; changes and rollbacks are auditable and retained until deletion |
| Draft/inactive integration upgrade | Upgrades must work without prematurely exposing tools | Saving/activating versions on a draft integration persists catalogue/versions but exposes no tools until the integration is activated; version list lets the user activate version 1 or later |
| Edit-wizard guard | Editing must not bypass versioning | Edit mode shows the specification as a read-only snapshot with an Upgrade entry (routes to the version flow); basic-info/curation saves update the current editable version in place and never replace the spec or create a version |
| Assistant parity | Conversational upgrade/activation must follow confirmation rules | Compare/save/activate/discard via the assistant with canonical preview/approval; rejection/timeout writes nothing; no auto-activation and no per-change approval; no-change/invalid/collision structured errors; save/activation retry idempotent (applied marker); permission/tenant scoped |
| Frontend conciseness & help | UI must stay simple while still explainable | Upgrade screen shows only current version, candidate source (incl. saved Specification URL), changed-operations list and normal operation controls; a zero-change compare stays on the source step showing `No changes — no new version was created` without entering the operations editor or saving; complex explanations (versioning, rollback, binding preservation, "changed") live only behind help icons/dialogs; activation prompt, version list activation/rollback, no-change/invalid/collision messages, discard and traceability display; unexposed rows simplify to non-editable summaries with schema preview; tool name shown only on exposed operations; state survives save/edit and reopen |
| Real-backend version flow | Migration + full lifecycle must work on a real DB | Unmocked create → import v1 → curate/toggle → activate v1 → upload newer → save v2 → decline (active unchanged) → activate v2 → verify availability → rollback v1 → verify restoration, with cleanup |

---

## 3. Critical Scenarios

All scenarios are WHEN/THEN; no implementation steps. Scenario IDs are referenced in §5.

### A. Database migration & schema (S1–S8)

- **S1 — New schema exists.** **WHEN** the migration is applied to a real database, **THEN** the new integration profile, version and version-scoped operation tables exist with the declared columns, enum types, foreign keys and cascade rules as observable via `information_schema`, all enum labels match the data model, and no import-review/change-set table exists.
- **S2 — Existing MCP rows read as MCP.** **WHEN** a database with pre-existing MCP servers/sessions/tools is migrated, **THEN** every existing server reads `kind=mcp` with its prior non-draft status, and no existing row or field is altered or dropped.
- **S3 — Stable tool projection link.** **WHEN** the migrated schema is inspected, **THEN** the projected-tool link column is nullable and unique, existing MCP tools have no link value, and the tool's server reference remains mandatory.
- **S4 — Negative constraint enforcement.** **WHEN** a writer attempts a duplicate operation key within one version, a duplicate version number for one integration, a duplicate tool name within one tenant, a duplicate projected-tool link, or a duplicate session name on one server, **THEN** the database rejects the write and no partial row remains.
- **S5 — Singleton invariants.** **WHEN** two versions are marked active for one integration, an active version disagrees with the profile's active-version pointer, or two sessions are marked default on one server, **THEN** the system prevents the invalid state and leaves exactly one active/default pointer.
- **S6 — Migration round-trip.** **WHEN** the migration is downgraded one step and upgraded again on a database with existing MCP data, **THEN** both operations succeed and the existing MCP data is intact after re-upgrade.
- **S7 — Secret footprint unchanged.** **WHEN** the migrated schema and secret registry are inspected, **THEN** no new secret column or secret location was introduced for API integrations and API session credentials remain covered by the existing protected session-credential envelope.
- **S8 — Tenant inheritance.** **WHEN** an integration profile, version, operation or projected tool is inspected, **THEN** profile/versions/operations carry no own tenant column and resolve tenancy through the owning tool server, and each projected tool's tenant stamp equals its owning server's tenant.

### B. OpenAPI importer (S9–S17)

- **S9 — JSON spec import.** **WHEN** a valid OpenAPI 3.x JSON document is imported, **THEN** its title/version metadata (`spec_title` from `info.title`, `spec_version` from `info.version`, falling back to the OpenAPI protocol version when absent), operation list and content hash are returned with no errors and the document parses without warnings.
- **S10 — YAML spec import.** **WHEN** an equivalent OpenAPI 3.x YAML document is imported, **THEN** it produces the same operation catalogue and metadata as the JSON form.
- **S11 — Swagger 2.0 rejection.** **WHEN** a Swagger 2.0 document is imported or uploaded as an upgrade, **THEN** the request is rejected with a structured, actionable message naming the unsupported version, and the existing active version, its catalogue and curations are unchanged.
- **S12 — Unsupported / unversioned spec.** **WHEN** a specification declares an unsupported version (e.g. 4.0) or omits the OpenAPI version, **THEN** the import is rejected and the message lists the accepted 3.x versions; a supported 3.x version is accepted.
- **S13 — Malformed structure.** **WHEN** the submitted content is malformed JSON/YAML or lacks required `info` or `paths`, **THEN** the import is rejected with a field/path-specific error and no version is persisted.
- **S14 — Parameter/body schema conversion.** **WHEN** an operation declares path, query, header and cookie parameters plus a nested request body, **THEN** the derived input schema contains those fields with correct required flags, types, enums, descriptions and nesting policy, and a read-only response schema is derived from the selected success response.
- **S15 — Operation key derivation.** **WHEN** operations are extracted with and without `operationId`, **THEN** keys use the operation id when present and a normalised method/path key otherwise, and collisions are de-duplicated predictably within the integration.
- **S16 — Tool name derivation & dedup.** **WHEN** tool names are derived for the integration slug, **THEN** each name uses the `<slug>____<operation>` convention with four underscores and is de-duplicated both within the integration and against every existing tenant tool (MCP and API).
- **S17 — Credential-bearing URL & warnings.** **WHEN** a spec has a server URL embedding credentials or lacks an operation id / declares multiple servers, **THEN** the credential-bearing URL is rejected or stripped so no plaintext credential survives in the stored document, and non-blocking warnings are returned while the import status reflects valid-with-warnings.

### C. Curator & projector lifecycle (S18–S27)

- **S18 — Draft exposes nothing.** **WHEN** an integration is created as draft (even with a valid spec and selected operations), **THEN** no projected tool rows are active, and the tool catalogue, skill picker, skill dispatch and external MCP catalogue show none of its operations.
- **S19 — Curation & effective description.** **WHEN** an administrator selects a subset and supplies a curated description, **THEN** the returned effective descriptions use the curated text where present and API text otherwise, counts update, and unselected operations remain visible only in the curation surface.
- **S20 — Activation gate rejections.** **WHEN** activation is attempted with no valid current spec, no selected operation, a selected operation with empty effective description, no active usable session with required auth details, or an invalid/reserved slug, **THEN** each case returns a structured error naming the failing prerequisite, the integration stays draft, and no tool is projected.
- **S21 — Activation projects tools.** **WHEN** prerequisites hold and activation succeeds, **THEN** the server becomes active, each selected operation projects one active tool with its canonical name, effective description, input schema, projection link and tenant stamp, operations become active, and the first activation timestamp is set.
- **S22 — Deactivate & reactivate.** **WHEN** the integration is deactivated,**THEN** its tools become hidden and unavailable without deleting the tools, role grants, skill bindings or role-session rows; **WHEN** reactivated, **THEN** exactly the currently selected operations become active again.
- **S23 — Newer spec produces a concise version comparison only.** **WHEN** an updated spec is submitted for an existing integration, **THEN** it is compared with the active version and returns only added/removed/modified operations (unchanged excluded), no version is created by the comparison, and the active version's catalogue, projected tools and runtime calls remain in force.
- **S24 — Invalid upgrade candidate is non-destructive.** **WHEN** an invalid or unsupported spec is submitted for an integration that already has a version, **THEN** the failure is rejected with structured errors, no version is persisted, the active version/catalogue/curations are untouched, and projected tools remain as they were.
- **S25 — Delete & slug reuse.** **WHEN** an integration is deleted, **THEN** its profile, versions, version-scoped operations, projected tools, grants, bindings, sessions and protected credentials are removed and its slug can immediately be used by a newly created integration; **WHEN** that new integration is created with the same slug, **THEN** creation succeeds.
- **S26 — Wizard stage & reopen.** **WHEN** an integration is at various completion states, **THEN** the derived wizard stage reflects missing version/selection/session/readiness, and reopening a draft or active integration rehydrates persisted versions, operation catalogue, descriptions and sessions without data loss.
- **S27 — MCP Hub untouched.** **WHEN** MCP Hub server routes and session routes are called with an API-kind server id, **THEN** they treat it as not found; **WHEN** existing MCP sync, proxy and session flows run, **THEN** they behave unchanged and never mark an MCP server draft.

### D. Sessions & secrets (S28–S37)

- **S28 — Multiple named sessions.** **WHEN** two sessions with distinct names and auth methods are created on one integration, **THEN** both persist and appear in the session list; **WHEN** a duplicate name is submitted, **THEN** it is rejected.
- **S29 — Unsupported auth types.** **WHEN** a session is created or updated with OAuth2 or passthrough for an API integration, **THEN** the request is rejected with a clear message on both the REST and assistant paths.
- **S30 — Required auth details.** **WHEN** a session is saved missing the details its auth type requires (e.g. API-key value or an advanced `value_template` lacking `{api_key}`, bearer token, or basic username/password), **THEN** the save is rejected with field-level errors, or the session is flagged unusable and blocks activation with a structured message.
- **S31 — Default session rules.** **WHEN** a single session exists, **THEN** it is treated as default; **WHEN** a new default is designated, **THEN** the previous default is cleared; **WHEN** the default is deleted while other sessions remain, **THEN** the system requires/prompts another default and updates counts and indicators immediately.
- **S32 — Configured indicators only.** **WHEN** sessions are created or listed, **THEN** the response exposes only a configured/not-configured indicator and never the credential value or ciphertext.
- **S33 — Omission preserves, rotation updates same row.** **WHEN** a session is updated with the secret field omitted or blank, **THEN** the stored secret is preserved; **WHEN** a new secret is supplied, **THEN** the same session row is updated (no duplicate) and the configured indicator remains true.
- **S34 — Session deletion cleans credentials.** **WHEN** a session is deleted, **THEN** its protected credentials are deleted, and the session count and default indicator reflect the change.
- **S35 — Non-secret config hygiene.** **WHEN** an API-key session is stored, **THEN** only non-secret carrier metadata (header/query name, scheme) is in the config field, the secret exists only in the protected envelope, and no plaintext or ciphertext credential appears in the spec document, base URL, or any response.
- **S36 — Role-bound session reuse.** **WHEN** a role is bound to an API integration session, **THEN** calls for that role resolve the bound session ahead of the integration default.
- **S37 — Inactive session.** **WHEN** a session is marked inactive, **THEN** call-time resolution skips it while its stored credentials are retained.

### E. REST executor & dispatch (S38–S48)

- **S38 — Kind-based dispatch.** **WHEN** the internal tool proxy receives a call for an MCP-owned tool, **THEN** it takes the existing MCP engine path unchanged; **WHEN** it receives a call for an API-owned tool, **THEN** it dispatches to the REST executor with the same wire contract.
- **S39 — Shared pre-execution fail-closed.** **WHEN** a call targets an unknown tool, a tool disabled/absent in the active version, a draft/inactive integration tool, or arguments violating the tool's input schema, **THEN** the call is rejected before any outbound HTTP request is made, with tenant-scoped resolution.
- **S40 — Request building.** **WHEN** an operation with path parameters, query/header/cookie parameters and a JSON body is invoked, **THEN** the outbound request uses the correct method, substituted path, query string, headers, cookies and JSON body joined to the integration base URL.
- **S41 — Auth modes applied.** **WHEN** an API tool is invoked under each session auth mode, **THEN** API-key is placed in the configured header or query carrier (and an advanced `value_template` renders `{api_key}` into the configured header/query/cookie key and value), bearer token becomes the authorization header, basic auth sends credentials in the basic scheme, and no-auth sends none of these.
- **S42 — Session resolution order.** **WHEN** no role-bound session applies, **THEN** the default session is used, falling back to the sole active session; **WHEN** no session or required credential is available, **THEN** a structured non-secret error is returned.
- **S43 — Call-time decryption & no leakage.** **WHEN** the executor makes an outbound call, **THEN** the credential is decrypted only inside Control Center at call time, and the result, error text, and captured log output contain no secret material or ciphertext.
- **S44 — Response & error mapping.** **WHEN** the external API returns a success response, **THEN** it maps to the standard tool result; **WHEN** it returns an HTTP error, times out, is unreachable, or rejects credentials, **THEN** it maps to tool-error semantics with a readable non-secret message and bounded timeout.
- **S45 — Tenant isolation on call path.** **WHEN** a tenant calls a tool or supplies a tool/session identifier belonging to another tenant, **THEN** resolution fails as not-found/denied within the calling tenant; **WHEN** the internal proxy is called without valid signed tenant headers or service certificate, **THEN** it fails closed.
- **S46 — Tool test endpoint.** **WHEN** an administrator runs the shared tool-test route for a projected API tool, **THEN** it executes through the shared dispatch path and returns the executor result or structured error.
- **S47 — Catalogue owner metadata.** **WHEN** the shared tool catalogue is listed, **THEN** projected API tools appear alongside MCP tools with owner kind `api` and the owner server's status, preserving paging/sorting and cc visibility rules.
- **S48 — No secrets to AR/CH.** **WHEN** a tool call traverses agent runtime and Communication Hub, **THEN** they receive only tool arguments and results, hold no credentials or keys, and structural segregation checks continue to pass.

### F. Tool registry reuse, permissions & CH exposure (S49–S53)

- **S49 — Shared naming namespace.** **WHEN** an integration slug collides with an MCP server slug in the same tenant, uses a reserved slug, or produces a colliding tool name, **THEN** it is rejected with a clear message; the same slug in a different tenant is allowed.
- **S50 — Permission grants.** **WHEN** a role is granted a projected tool and another role is not, **THEN** only the granted role can resolve/call it; permission resolution contains no tool-source-specific branch.
- **S51 — Skill binding & lazy dispatch.** **WHEN** a skill binds a projected API tool and an agent runs, **THEN** the tool descriptor loads via the lazy skill path and invocation re-validates skill binding, tool membership and input schema before dispatching.
- **S52 — CH MCP protocol exposure.** **WHEN** an external MCP client lists tools and calls an active permitted API tool through Communication Hub, **THEN** `tools/list` includes the canonical name and `tools/call` dispatches through CC and returns the result, filtered per tenant and permission.
- **S53 — Hidden states.** **WHEN** an API integration is draft, inactive, or an operation is disabled/absent in the active version, **THEN** its tools are absent from `tools/list` and any direct call is rejected fail-closed while stored rows/grants/bindings remain.

### G. Resource type manifests (S54–S56)

- **S54 — Backend manifest.** **WHEN** the backend resource manifest and module groups are loaded, **THEN** `integration::api_integration` exists with actions `read` and `manage` and is listed in the integration module group; manifest validation tests pass.
- **S55 — Wildcard & gating.** **WHEN** a policy grants `integration::*` or `*::*`, **THEN** it covers the new type; **WHEN** a user has only `read`, **THEN** reads succeed and mutations return 403; **WHEN** a user lacks the type, **THEN** module routes return 403; policy selector endpoints include the new type.
- **S56 — Frontend mirror parity.** **WHEN** the frontend resource-type manifest mirror test runs, **THEN** the frontend entry, actions and module-group membership exactly match the backend manifest.

### H. Control Center Assistant parity (S57–S63)

- **S57 — Family registration & no delete.** **WHEN** the assistant tool registry is inspected, **THEN** create/update/list/get tools exist for both `api_integration` and `api_session` under the `cc____` namespace, parity metadata maps them to `integration::api_integration`, and no delete/revoke tool exists for either family.
- **S58 — Integration parity, preview & approval.** **WHEN** the assistant creates or updates an integration with the full form field set (name, slug, description, base URL, spec import, curation, activation where applicable), **THEN** the operation is presented as the canonical preview requiring approval, approved writes persist at parity with the form path, and rejection or timeout writes nothing.
- **S59 — Session parity & parent scope.** **WHEN** the assistant creates or updates a session for an integration identified by id or name within the calling tenant, **THEN** only supported auth fields, non-secret config and default/active flags are accepted, the parent is resolved by id-or-name, and indicators are returned.
- **S60 — Assistant credential boundary.** **WHEN** the assistant lists, gets, creates or updates sessions/integrations, **THEN** no credential value or ciphertext appears in any response or preview, credential fields are not accepted for writes, and omitting a secret preserves the stored value.
- **S61 — Structured validation errors.** **WHEN** the assistant supplies invalid input (duplicate/reserved slug, unsupported auth type, malformed spec, invalid base URL, missing parent), **THEN** the response is a structured, actionable validation error the assistant can correct on retry and nothing is written.
- **S62 — Permission & tenant scoping.** **WHEN** the assistant manages API integrations, **THEN** it runs under the requesting user's permissions and tenant; lacking permission is denied and cross-tenant identifiers are not resolvable.
- **S63 — Seeding & knowledge.** **WHEN** the assistant seeder runs (including a repeat run) per tenant, **THEN** the new cc tool rows and management-skill bindings exist exactly once and knowledge search returns API-integration usage facts.

### I. Frontend (S64–S82)

- **S64 — Navigation & routes.** **WHEN** a permitted user opens the app, **THEN** API Integrations appears under the Integrations group distinct from MCP Hub; **WHEN** a user lacks permission, **THEN** the entry is not shown; the list/new/edit routes render protected pages.
- **S65 — List page.** **WHEN** the list page loads with integrations, **THEN** summary counts, status chips (draft/active/inactive), session count, exposed tool count and last-updated render, and loading/empty/error states work.
- **S66 — Delete dialog & refresh.** **WHEN** the user deletes an integration and confirms, **THEN** the dialog shows the impact warning, deletion succeeds, and the list refreshes immediately without a page reload; **WHEN** deletion fails with a permission error, **THEN** the error appears first in the dialog content and clears on open/close.
- **S67 — Return from wizard refresh.** **WHEN** the user saves or activates in the wizard and returns to the list, **THEN** the list, exposed count and session count refresh automatically; updated tool-name validity is reflected.
- **S68 — Wizard stages & state.** **WHEN** the user navigates back/forward through wizard stages, **THEN** entered work is preserved; reachability derives from persisted state; reopening a draft or active integration pre-populates all steps; saving an active integration does not change its status.
- **S69 — Basic-info validation.** **WHEN** invalid name/slug/URL or a reserved/duplicate slug is entered, **THEN** inline validation mirrors backend rules and the `<slug>____<operation>` tool-name preview is shown.
- **S70 — Initial spec import & upgrade routing.** **WHEN** an invalid spec is submitted for a new integration, **THEN** actionable errors appear and entered work is preserved; **WHEN** a valid spec is imported, **THEN** metadata, warnings and the full operation catalogue show and version 1 is created; **WHEN** the integration already has a version, **THEN** the step shows a read-only snapshot with an Upgrade entry instead of allowing direct replacement.
- **S71 — Operations curation.** **WHEN** the user searches, selects/deselects, reviews schema, edits a curated description, or uses bulk select/clear on the editable version, **THEN** selection count and effective description update immediately, operations absent from that version are not toggleable, and changes persist in place without creating a version.
- **S72 — Sessions manager.** **WHEN** the user creates/edits/deletes sessions, **THEN** only the API auth subset is offered, configured/default/active indicators show, a blank secret preserves the stored value, rotation updates the same session, default deletion handling works, and no credential value is ever rendered.
- **S73 — Dialog errors & i18n.** **WHEN** a dialog API call fails, **THEN** the project dialog error pattern displays the error first in dialog content and clears it on open/close; all new visible strings are translation-backed with no hardcoded text.
- **S74 — Review & finish.** **WHEN** activation prerequisites fail, **THEN** structured errors appear inline and the integration remains draft; **WHEN** prerequisites pass, **THEN** activation succeeds; Save as Draft, Save Changes (active), deactivate and reactivate work.
- **S75 — Query invalidation.** **WHEN** an integration is activated, deactivated, deleted, imported or curated, **THEN** integration list/detail/operations/sessions queries and the shared tool/server catalogue keys are invalidated so dependent surfaces refresh.
- **S76 — Picker search.** **WHEN** the picker search box receives a term, **THEN** tools are filtered by tool name and description, and clearing restores the full list.
- **S77 — Picker owner filter.** **WHEN** the user filters by an owning server/integration display name, **THEN** only that owner's tools show, inactive-owner metadata is available for the filter, and filters clear easily.
- **S78 — Picker grouping & counts.** **WHEN** the picker displays tools, **THEN** they are grouped by owner with display name, kind and active/inactive badge, per-group selected-of-total, and the total selection count updates immediately on toggle.
- **S79 — Description reveal.** **WHEN** a tool has a description and the user reveals it, **THEN** the selection state does not change and layout stays stable; **WHEN** a tool has no description, **THEN** no description affordance is shown.
- **S80 — Bulk actions & locked entries.** **WHEN** the user selects or clears a group, **THEN** it applies only to visible tools in that group and never toggles locked read-only entries; cc pinned entries remain visible, checked and disabled.
- **S81 — Large catalogue.** **WHEN** hundreds of tools are loaded, **THEN** the list pages stably, search/filter resets paging, group context is preserved, and selection counts remain correct across pages.
- **S82 — SkillEditor integration.** **WHEN** the picker is used inside Skill Editor, **THEN** selection changes only on explicit toggle/confirm (pending selection semantics preserved), locked cc entries stay read-only, and existing SkillEditor suites pass.

### J. Operations, failure visibility & security (S83–S87)

- **S83 — Outbound logging without secrets.** **WHEN** an API tool call is executed and logs are captured, **THEN** the attempt/outcome is observable in logs/traces and no credential or ciphertext appears in any log record.
- **S84 — Distinct failure visibility.** **WHEN** an external API is unreachable, returns a rejection, or times out, **THEN** the returned tool error/test result distinguishes the failure cause with a readable non-secret message.
- **S85 — Secret audit.** **WHEN** responses, previews, logs and database columns are inspected after a session is configured, **THEN** the credential exists only in the protected envelope and nowhere else in plaintext or ciphertext form.
- **S86 — Service segregation.** **WHEN** Agent Runtime and Communication Hub code paths are exercised and statically inspected, **THEN** neither accesses the database or external APIs nor decrypts credentials, and internal endpoints reject calls without signed tenant headers.
- **S87 — End-to-end tenant isolation.** **WHEN** tenant B lists, reads, updates or deletes tenant A's integration/operation/session, or attempts to resolve/grant/call tenant A's tools, **THEN** every attempt fails without revealing tenant A data, while per-tenant slug/tool-name uniqueness remains independent.

### K. Persisted operation catalogue & in-place exposure toggling (S88–S99)

- **S88 — Full catalogue persisted per version.** **WHEN** a valid specification is imported into a version, **THEN** every operation (exposed and unexposed) is persisted and returned in that version's catalogue with exposed/not-exposed distinction, no tool is projected before the version is active, and navigating away, reopening the integration, or restarting the service still returns the full catalogue for that version.
- **S89 — Curation edits are in place.** **WHEN** an administrator enables/disables operations or edits tool descriptions on a version, **THEN** that version's operation rows are updated directly, its exposed count/effective descriptions update, and **no new version is created** (version number/status unchanged).
- **S90 — Enable on active version.** **WHEN** an administrator enables a stored operation on the active version without uploading a spec, **THEN** `is_selected` becomes true, the exposed count updates immediately, and the operation's stable tool becomes visible and available in the catalogue, skill picker and external MCP `tools/list` and is callable through the shared dispatch path.
- **S91 — Disable on active version.** **WHEN** an administrator disables an exposed operation on the active version, **THEN** `is_selected` becomes false, the exposed count updates immediately, the tool is hidden from the catalogue/picker/MCP `tools/list`, and any direct call fails closed; the tool row is retained.
- **S92 — Grants and bindings survive toggle.** **WHEN** an exposed operation with role permission grants and skill bindings is disabled and then re-enabled, **THEN** the stable tool row identity/name is unchanged across toggles, the grant and binding rows remain present while disabled, and after re-enable the previously granted role and bound skill can invoke the tool again without reconfiguration.
- **S93 — Draft/inactive-version toggling.** **WHEN** an operation is toggled on a draft or inactive version, **THEN** that version's curation persists and the catalogue reflects it while no tool becomes visible or callable; when that version later becomes active, exactly its enabled operations are projected and its unselected operations remain hidden.
- **S94 — Absence semantics.** **WHEN** an operation is absent or unselected in the active version, **THEN** its tool is hidden/unavailable, its stable tool row, permission grants and skill bindings remain stored, and activating a version that contains the operation enabled (forward or rollback) restores availability without reconfiguration; no `removed` status exists.
- **S95 — Toggle tenant isolation & invalid targets.** **WHEN** a tenant attempts to toggle an operation that is unknown, belongs to another tenant, or belongs to a view-only inactive version, **THEN** the request fails as not-found/conflict with no state change; catalogue/version identifiers obey the same isolation.
- **S96 — Picker availability reflects active-version exposure.** **WHEN** an operation tool is disabled or absent in the active version while still bound to a skill, **THEN** it is not a selectable catalogue option but its existing binding is preserved and shown as a checked-disabled/unavailable reference; **WHEN** it is re-enabled or a version containing it is activated, **THEN** it becomes selectable again and the binding remains intact.
- **S97 — Assistant curation parity.** **WHEN** the Control Center Assistant proposes operation exposure/description changes for a version, **THEN** the change is presented as the canonical preview requiring approval; rejection/timeout writes nothing; no new version is created; no auto-apply exists; permission and tenant are the requesting user's.
- **S98 — Operation identity stability.** **WHEN** a version's operations derive tool names, **THEN** each stable identity keeps the same immutable `<slug>____<operation>` name across versions and duplicate names within the tenant (including retained rows from older identities) are rejected at save/activation with an actionable error rather than overwritten.
- **S99 — Catalogue & versions UI.** **WHEN** the administrator opens the operation catalogue dialog, **THEN** the selected version's full catalogue (including unexposed) renders with All/Exposed/Not exposed filters, search, prominent method chip + bold monospace URL, subtle summary, tool name only on exposed rows, schema preview ("View schema") on each row and binding count; toggles for an editable version update counts/availability immediately (active: available/unavailable; draft: not live yet); the redundant availability text label is absent (status chip remains); an inactive version shows a view-only banner with an Activate action; the version list shows status/counts/creator/created-at/activator/activated-at with View and Activate actions; help is available via an icon; and all labels are translation-backed.

### L. Version lifecycle, upgrade, activation & rollback (S100–S121)

- **S100 — Version 1 on initial setup.** **WHEN** a valid specification is imported into a new integration, **THEN** version 1 is created as `draft` with the full catalogue unexposed, spec metadata, authoritative `base_url` snapshot and creator/created-at, no version is active, and no tool is exposed until the integration/version is activated; an invalid import creates no version.
- **S101 — Compare against active version only.** **WHEN** a newer OpenAPI 3.x specification (JSON or YAML) is uploaded for an integration with an active version, **THEN** the comparison returns a concise changed-operations list of added/removed/modified operations with changed-fact labels, unchanged operations are not listed, no version is created, and the active version's catalogue, tools and runtime behaviour remain unchanged.
- **S102 — Stable-identity classification.** **WHEN** operations are compared, **THEN** an operation with an `operationId` whose path changed is reported as `modified` (path among the changed facts) with its tool name unchanged; a method/path change without an `operationId`, a renamed `operationId`, or a change in identifier presence is a new identity (reported as removed + added); unchanged operations are excluded.
- **S103 — Candidate defaults and copy-forward.** **WHEN** the candidate version's catalogue is prepared, **THEN** matching operations carry forward their exposure flag and curated description while adopting the new specification's facts, added operations default unexposed, and modified operations keep the curated description unless the administrator edits it in the candidate.
- **S104 — Invalid candidate creates no version.** **WHEN** the uploaded specification is malformed, an unsupported version, or Swagger 2.0, **THEN** structured actionable parse errors are returned, no version is persisted, and the active version, catalogue and tools are untouched.
- **S105 — No-change save creates nothing.** **WHEN** the candidate specification and curation are identical to the active version and the administrator saves, **THEN** a simple "No changes" result is returned, no version is created, and the version list is unchanged.
- **S106 — Save creates a non-active version only when changed.** **WHEN** the specification or candidate curation differs and save succeeds, **THEN** a new **draft, non-active** version is created with the next monotonic version number, `base_version_id`, display-only `change_summary` and creator/created-at, and the active version, tools and agent-visible behaviour remain unchanged.
- **S107 — Tool-name collision blocks save/activation.** **WHEN** an operation's derived tool name collides with another tool in the tenant (including a retained tool row from an older/different identity), **THEN** save/activation is blocked with an actionable conflict identifying the collision, nothing is overwritten or duplicated, and resolving the identity/spec allows the operation to proceed.
- **S108 — Activation prompt and decline.** **WHEN** a changed version has been saved, **THEN** the administrator is prompted to Activate or Not now; choosing Not now leaves the new version saved as draft while the current active version continues serving unchanged, and no tool availability changes.
- **S109 — Explicit activation and single active version.** **WHEN** activation of a version is confirmed, **THEN** the previously active version is demoted to inactive, the target becomes active with activator/activated-at recorded, the integration's active-version pointer updates, and exactly one active version remains; **WHEN** no confirmation is given, no activation occurs.
- **S110 — Activation projection.** **WHEN** a version becomes active, **THEN** each selected operation's stable tool row is created/reactivated and repointed to that version's operation with updated description/input schema, operations absent or unselected in that version are deactivated, operation sync statuses reflect the version, and skills/agents/picker/MCP catalogue immediately see the new availability.
- **S111 — Rollback.** **WHEN** an administrator activates an older version from the version list, **THEN** that version becomes active, its enabled operations become available again, operations absent/unselected in it are hidden, and its `base_url` becomes the call target and display mirror; no duplicate versions or tools are created.
- **S112 — Stable tool rows across versions.** **WHEN** versions are switched or rolled back, **THEN** each integration+operation identity continues to use one stable tool row (same id/name), tool rows are never duplicated per version, deactivated rows are retained, and returned operations reuse their existing row.
- **S113 — `base_url` authority and display mirror.** **WHEN** a call is made under the active version and the shared tool server's `base_url` mirror is deliberately different, **THEN** the outbound request targets the active version's `base_url` snapshot, never the mirror; activation/rollback updates the mirror to the newly active version's snapshot.
- **S114 — Sessions shared across versions.** **WHEN** a version is saved, activated, switched or rolled back, **THEN** integration-level sessions/credentials are unchanged (no duplication, rotation or default change), and calls under any active version resolve the same role-bound/default session rules and decrypted credential path.
- **S115 — Version traceability.** **WHEN** versions are listed or inspected, **THEN** each records creator/created-at and activator/activated-at (when activated), the list is ordered with status and operation/exposed counts, and previous activation/rollback history remains queryable until integration deletion.
- **S116 — Upgrade on draft/inactive integration.** **WHEN** a version is saved or activated for a draft/inactive integration, **THEN** versions and their catalogues persist and the version list allows activating version 1 or a later version, while no tool becomes agent-visible until the integration is active; edit/reopen preserves the version set.
- **S117 — Edit wizard cannot replace the specification.** **WHEN** an existing integration is edited, **THEN** its current version's specification is shown read-only with an Upgrade entry that routes to the version flow; basic-info and curation saves update the current editable version in place, never replace the spec, and never create a version.
- **S118 — Assistant version-flow parity.** **WHEN** the Control Center Assistant performs compare, upgrade save, activation or discard, **THEN** every write uses the canonical preview/approval confirmation, rejection/timeout writes nothing, no auto-activation or per-change approval exists, "No changes"/invalid/collision errors are structured, save/activation retries are idempotent via the applied marker, and actions run under the requesting user's permissions and tenant.
- **S119 — Version schema and migration.** **WHEN** the migrated schema is inspected, **THEN** `ApiIntegrationVersion` exists with version number/status/spec metadata/`base_url`/source document/hash/warnings/`base_version_id`/`change_summary`/creator and activator traceability, `ApiIntegrationProfile.active_version_id` exists, operations are version-scoped with sync status `pending\|active\|inactive` only, no `ApiSpecImport` or `ApiOperationChange` table exists, negative constraint tests fail invalid writes, pre-existing data retains coherent defaults, and downgrade/upgrade succeeds.
- **S120 — Concise upgrade, activation & help UI.** **WHEN** the administrator uses the upgrade/version screens, **THEN** the upgrade screen shows the current version, candidate source, changed-operations list and normal operation controls with no per-change approval; save surfaces "No changes"/invalid/collision states; after save an activation confirmation dialog offers Activate/Not now; the version list supports activating any version (rollback); complex explanations appear only via help icons/dialogs; and candidate/selection state survives save/edit and reopen.
- **S121 — Real-backend upgrade/activate/rollback flow.** **WHEN** the unmocked E2E test runs against the migrated backend, **THEN** it authenticates via `REAL_API_TOKEN` or a freshly registered/login tenant (falling back to the seeded dev account when self-service registration returns no token), creates an integration, imports version 1, curates/toggles and activates it, configures a session, uploads a newer spec (version `2.0.0` recorded in `spec_version` from `info.version`) and saves version 2 while confirming active behaviour is unchanged, declines activation, then activates version 2 and verifies availability/base-url mirror, then rolls back to version 1 and verifies restoration; cleanup removes the integration and confirms slug reuse.

### M. Operation test, auth guidance & curation ergonomics (S122–S127)

- **S122 — Operation test on any version without changing live behaviour.** **WHEN** an administrator tests an operation of a draft, active or historical version via `POST /api-integrations/{id}/versions/{version_id}/operations/test` (with optional `session_id` and `tool_input`), **THEN** the operation is executed through `RestExecutor.execute_operation` using that version's `base_url` snapshot and the integration's shared sessions, the response returns `{success, result, error, raw_response}`, and the active version, projected tools, exposure flags and version statuses are unchanged; no activation or exposure is required.
- **S123 — Operation test error, validation & secret boundary.** **WHEN** the requested `operation_key` does not exist in the version, **THEN** the route returns 404; **WHEN** `tool_input` fails schema validation, **THEN** the response is `success=false` with a readable validation error and no outbound call is made; **WHEN** the operation belongs to another version or the target is not an API integration, **THEN** it is rejected; no credential or ciphertext appears in `result`, `error` or `raw_response`, and a `read` permission is sufficient.
- **S124 — Test tool dialogs.** **WHEN** the administrator clicks the "Test tool" play button on a catalogue row, **THEN** the operation test dialog opens with the version's operation, active sessions from `/api-integrations/{id}/sessions` (default/sole session preselected), typed or raw JSON input, and the success payload or error shown in the dedicated `Test result` dialog (S138); **WHEN** the MCP Hub `TestMcpToolDialog` is opened for a projected API tool (`server_kind === 'api'`), **THEN** sessions come from the API integrations session endpoint, the picker is labelled as an API session, and passthrough/agent-identity selection is never offered; no credential value is rendered.
- **S125 — Session auth default & help.** **WHEN** the create-session dialog opens for an API integration, **THEN** the authentication method defaults to bearer token with options ordered bearer-first, a help popover next to the auth select explains each method (including the API-key presets), and choosing another auth type reveals its fields; API-key sessions additionally offer the `How the key is sent` preset selector defaulting to `bearer` (S139); all text is translation-backed.
- **S126 — Description editing local state & single save path.** **WHEN** the user types in an operation description field in the wizard curation step or the upgrade editor, **THEN** the text (and the effective-description helper) updates locally in that row without re-rendering the whole catalogue per keystroke, and the change is committed to the parent catalogue on blur; **THEN** the wizard shows no duplicate "Save curation" button and advancing (Next) persists the in-place curation.
- **S127 — Assistant FAB clearance.** **WHEN** the wizard or upgrade page is scrolled to its bottom actions, **THEN** the page container's bottom padding leaves the action buttons clear of the fixed Control Center assistant FAB so they remain clickable.

### N. Operation URL import, schema editing & upgrade no-op (S128–S137)

- **S128 — Spec fetch endpoint.** **WHEN** an administrator posts `{url}` to `POST /api-integrations/spec-fetch` with a valid absolute `http`/`https` URL, **THEN** the response returns `{content, source_url, source_format}` with the auto-detected JSON/YAML format and `read` permission is sufficient; **WHEN** the URL is relative, non-http(s), embeds credentials, exceeds the size cap, times out, redirects or returns an HTTP error, **THEN** a structured actionable `SpecFetchError` is returned and no version or state is created.
- **S129 — Initial import from source URL.** **WHEN** the initial specification import supplies `source_url` without `content`, **THEN** the document is fetched and version 1 is created with the resolved `source_url` stored and returned in version summary/detail; relative OpenAPI `servers[0].url` values (e.g. `/api`) are resolved against the fetched document URL (RFC 3986) and deep legitimate nested schemas (beyond 20 levels) are accepted; invalid fetch/content creates no version.
- **S130 — Saved source URL reused on upgrade.** **WHEN** an upgrade is compared/saved and a new `source_url` is supplied (or content is omitted in favour of the URL), **THEN** the spec is resolved from that URL and the new version records it; **WHEN** the upgrade supplies content without a new URL, **THEN** the saved `source_url` is inherited from the compared version; the upgrade UI preselects the active version's saved `source_url` (explanatory copy in the source help popover) and can "Load from URL" to retrieve the latest document.
- **S131 — Save persists inherited source URL.** **WHEN** a changed upgrade version is saved, **THEN** its `source_url` equals the newly supplied URL or is inherited from the base version, and version list/detail responses include it.
- **S132 — Identical-spec compare no-op.** **WHEN** the upgrade compare of a candidate matching the active version returns zero changed operations, **THEN** the upgrade screen stays on the source step, shows `No changes — no new version was created`, does not enter the operations-for-version-N editor, and does not call save; an identical-spec save also returns "No changes" and creates nothing.
- **S133 — Schema visibility in catalogue and test dialogs.** **WHEN** an administrator views the operation catalogue dialog, **THEN** every row offers `OperationSchemaPreview` ("View schema"); **WHEN** the test dialog opens for an operation, **THEN** it embeds the schema preview for the tested operation, hides the tool name/title when the operation is not exposed, and `TestMcpToolDialog` offers a "View schema" toggle for MCP/projected tools; no availability text label ("Available to skills & agents") appears on catalogue rows (the status chip remains).
- **S134 — Summary fallback description.** **WHEN** an operation's spec provides no `description` but has a `summary`, **THEN** the effective description and API description in API responses/UI use the summary (curated wins when non-empty, then API description, then summary), and the backend projector/version helpers and frontend operation normalizers/helpers agree.
- **S135 — DynamicSchemaForm required/untyped fields.** **WHEN** an input schema contains `anyOf`/`oneOf`/`allOf`, union types (`type: [...]`), array/object or untyped properties (e.g. Resend `/emails` required `to`), **THEN** the form renders a JSON fallback field with its required marker instead of dropping the property, and `integer` fields render as number inputs.
- **S136 — Unexposed-row simplification.** **WHEN** an operation is not exposed in the curation row (wizard or upgrade candidate editor), **THEN** description editing (TextField, helpers, spec-description/missing-description hints) is hidden while schema preview remains; when exposed, description editing is shown; method/URL are prominent, summary subtle, and the tool name appears only for exposed operations.
- **S137 — Form↔raw JSON sync in test dialogs.** **WHEN** the user switches from form input to raw JSON in `ApiOperationTestDialog` or `TestMcpToolDialog`, **THEN** the current form values are carried into the JSON; **WHEN** switching back with valid JSON, **THEN** the JSON is parsed back into the form fields (incomplete JSON keeps the last valid form data).

### O. Test result dialog & API-key send presets (S138–S139)

- **S138 — Dedicated test result dialog (success & failure visibility).** **WHEN** an administrator runs a test in `ApiOperationTestDialog` or `TestMcpToolDialog`, **THEN** the result opens in a separate dialog titled `Test result` instead of an inline block at the bottom of the test dialog; on success it shows a success Alert (`Tool invocation successful`) with the formatted result/raw_response in a read-only monospace field; on failure it shows an error Alert with the readable error message; **WHEN** the test request throws an HTTP/API exception, **THEN** the exception message is surfaced in that result dialog while the standard dialog error (`PermissionDeniedAlert`) is also shown in the test dialog; **WHEN** `TestMcpToolDialog` receives invalid raw JSON, **THEN** the validation error opens in the result dialog; no credential value is rendered.
- **S139 — API-key send presets (Bearer default, X-API-Key, query, advanced template).** **WHEN** creating or editing an `api_key` session, **THEN** a `How the key is sent` preset selector offers `bearer` (default), `x_api_key`, `query`, and `advanced`; `bearer` stores `credential_config = {in:'header', name:'Authorization', as_bearer:true}`; `x_api_key` stores `{in:'header', name:'X-API-Key'}`; `query` shows an editable parameter name (default `api_key`) and stores `{in:'query', name:'<query_param_name>'}`; `advanced` shows `Header name` + `Header value` template fields and stores `{in:'header', name:'<header_name>', value_template:'<template>'}` while rejecting a template without `{api_key}` (`advancedHeaderValueRequiresKey`); editing a session reads existing config back into the matching preset (`value_template`→advanced, `as_bearer`→bearer, `in=query`→query, `X-API-Key`→x_api_key, other custom header→advanced with `{api_key}`); **WHEN** the session is used, **THEN** the REST executor sends the preset's header/query value (Bearer honoring optional `prefix` for `as_bearer`; `value_template` substituting `{api_key}` into the configured header/query/cookie key and value) and never guesses.

### P. On-demand UI help & assistant parity fields (S140–S146)

- **S140 — Assistant URL import & upgrade source URL.** **WHEN** the Control Center Assistant creates an integration with `spec_source_url` (no `spec_content`), **THEN** the spec is fetched, version 1 stores and returns that `source_url`, and the `spec_import` sub-action reports the catalogue count; **WHEN** it updates with `candidate_spec_source_url`, **THEN** the candidate is fetched and saved on the new non-active version (inherited later unless replaced); **WHEN** the URL fetch fails, **THEN** `SpecFetchError` is surfaced as a structured error and nothing is created.
- **S141 — Assistant update-time spec import & slug update.** **WHEN** the assistant updates an integration that has no version yet with `spec_content`/`spec_format` or `spec_source_url`, **THEN** initial version 1 is imported at parity with the REST flow; **WHEN** it updates `slug` while no spec/tools exist, **THEN** the slug changes; **WHEN** a version/tool already exists, **THEN** the slug change is rejected (`slug_immutable` structured error) and nothing is overwritten.
- **S142 — Assistant integration lifecycle flags.** **WHEN** the assistant updates with `activate_integration: true`, **THEN** the integration is activated via its current version at parity with the UI action (prerequisites/collisions enforced, preview/approval first); **WHEN** it updates with `deactivate_integration: true`, **THEN** projected tools are hidden while versions/grants/bindings remain; **WHEN** both flags are supplied, **THEN** a structured validation error is returned and nothing is written; neither flag auto-activates on ordinary updates.
- **S143 — Assistant operation test diagnostic.** **WHEN** the assistant calls `get_api_integration` with `test_operation {version?, operation_key, session_id?, tool_input?}`, **THEN** the requested/default (active else latest) version's operation is executed via `RestExecutor.execute_operation` with shared sessions and the result includes `test_result {success, result, error, version_id, version_number, operation_key}`; **WHEN** `tool_input` fails schema validation, **THEN** `success=false` with a readable error and no outbound call; **WHEN** `operation_key` is missing/unknown, **THEN** a structured validation error is returned; the call requires `read` permission, needs no approval, and leaves versions/exposure/tools unchanged.
- **S144 — Assistant credential_config preset documentation & boundary.** **WHEN** the assistant inspects the family schemas, **THEN** the `api_session.credential_config` description documents Bearer (`as_bearer`/`prefix`), `X-API-Key`, query, cookie and `value_template` requiring `{api_key}`; **WHEN** it creates/updates sessions, **THEN** credential values are still not accepted/echoed and only configured indicators are returned.
- **S145 — On-demand help on API Integrations surfaces.** **WHEN** any touched API Integrations surface renders (list page, wizard header/basic info/spec import/review, operations curation toolbar/rows, catalogue dialog, upgrade source/operations, activation dialog, sessions panel/form), **THEN** explanatory subtitle paragraphs, long helper texts and non-blocking info Alerts are absent from the default DOM; the copy lives behind shared `HelpPopover` (`?` icon with tooltip/aria-label) or `VersionHelpDialog` (draft item included), opens on click and closes; operation description rows show only the live effective description when curated (no `descriptionHint`/long spec/missing prose), source subtitle/`footerHint`/`descHint` are gone, sessions empty text is "No sessions yet.", and all help copy is `t()`-backed.
- **S146 — On-demand help in sessions, skill picker and Skill Editor.** **WHEN** the session form opens, **THEN** its `formHelp` popover carries `formNote`/apiKey/bearer/basic/none/default hints and `apiKeyPresetHelp` explains all four presets; **WHEN** the skill tool picker opens, **THEN** its title `HelpPopover` carries `dialogSubtitle`/`descriptionsHint`/generate/cc/noMatch copy with inline Alerts/captions removed; **WHEN** the Skill Editor opens, **THEN** basic-info help (name/workflow hints) and generated-tool-reference help (hint) are behind `HelpPopover` icons; tests open the help control before asserting moved copy and close it afterward.

---

## 4. Edge Cases & Risks

| # | Edge case / risk | Expected behaviour | Why it matters |
|---|---|---|---|
| 1 | Migration applied on existing MCP dataset | Existing servers read `kind=mcp`, non-draft; no data loss; downgrade/upgrade round-trips | A default/enum mistake breaks all existing MCP Hub rows |
| 2 | Tool-name collision between new integration and existing MCP tool | Rejected/re-derived predictably; ambiguity never projected silently | Shared tenant namespace can shadow another tool |
| 3 | An upgraded version omits an operation that has grants/bindings | Activating that version hides the tool but keeps its row/grants/bindings; a later version containing it restores access (same tool identity unless the identity changed) | Silent deletion would destroy role/skill configuration |
| 4 | A new version changes the API description while a curated description exists | Curated description is carried forward unless edited in the candidate version | Explicit PRD guarantee: no silent loss of authored text |
| 5 | Invalid upgrade uploaded while a version is active | Active version/curations/tools untouched; no version created | Prevents outage from a bad pasted spec |
| 6 | Activation attempted with empty effective description | Rejected naming the operation; stays draft | Agents need meaningful descriptions |
| 7 | Session with only non-required fields / unusable auth config | Rejected or blocks activation with structured error | Otherwise call-time failures appear only in production |
| 8 | Credential omitted vs intentionally cleared on update | Omission preserves; rotation updates same row; no duplicate sessions | Common secret-handling regression |
| 9 | API-key preset misconfigured (wrong carrier, missing name, advanced template without `{api_key}`, or API expecting `Authorization: Bearer <key>`) | Validation error (`advancedHeaderValueRequiresKey` / structured server error); the `How the key is sent` presets store the canonical config (`Authorization`/`as_bearer`, `X-API-Key`, query param, or header name + `value_template`); executor never guesses | Requests would fail silently or leak key location |
| 10 | External API slow/unreachable | Bounded timeout; structured transport error; no credential in message | Prevents hung runs and secret leakage in stack traces |
| 11 | Partial projection failure during activation | Transactional outcome: either all selected tools active or none; stays draft | Half-projected integrations would confuse catalogue |
| 12 | Deactivation during in-flight calls | Existing grants/bindings preserved; subsequent calls fail-closed | Visibility gate must not corrupt configuration |
| 13 | Delete then recreate same slug | Slug immediately reusable; old grants/bindings gone with old tools | Proves true deletion |
| 14 | Two tenants use the same slug / tool name | Allowed and isolated; cross-tenant resolution impossible | Per-tenant uniqueness with containment |
| 15 | Assistant writes with credentials or previews | Credential fields rejected/ignored; previews indicators only | Assistant parity must not become secret exfiltration |
| 16 | Seeder re-run on same tenant | No duplicate cc rows/bindings | Idempotency across startups/tenants |
| 17 | Wizard reopen with partially completed stages | Persisted spec/operations/sessions rehydrate; stage derived correctly | Users must not lose work |
| 18 | Concurrent edits to curation while wizard open | Latest save wins/conflict surfaced cleanly; no silent overwrite of unrelated fields | Real operator behaviour |
| 19 | Very large OpenAPI spec / many operations | Import completes or returns bounded error; curation list remains usable | Large enterprise specs are expected |
| 20 | Very large tool catalogue in picker | Paging stable; selection preserved across pages; responsive UI | Explicit PRD requirement |
| 21 | Description toggle toggles selection by accident | Reveal never changes selection; no affordance when description absent | Explicit PRD requirement |
| 22 | Locked cc tools in picker bulk actions | Bulk action skips locked entries; they stay pinned checked-disabled | Prevents corrupting mandatory bindings |
| 23 | Resource type registered in backend only | Both manifests updated; mirror test fails otherwise | Missing registration yields 403 for all users incl. wildcard admins |
| 24 | Dialog API 403 | Error shown first in dialog content, cleared on reopen; not silent | Project dialog error standard |
| 25 | Log/telemetry leakage of decrypted credential | Log capture contains no secret; error text sanitized | Top-priority secret-protection rule |
| 26 | CH/AR attempting DB or external API access | Structural tests fail; no new DB deps added | Top-priority service-segregation rule |
| 27 | Draft integration with no active version | No tool is exposed; wizard/list show "Draft · no active version"; activation of version 1 remains the only cutover | Prevents implying live behaviour before any activation |
| 28 | Activation with zero exposed operations / empty description / no usable session | Activation refused with structured prerequisite errors naming the cause; integration/version stays non-active | Otherwise agents get unusable tools |
| 29 | Stale compare base (active version changes between compare and save) | Save re-validates against the current active version and reports a conflict/no-change result instead of creating a misleading version | Concurrent activity must not produce a wrong diff base |
| 30 | Concurrent activation by two administrators | Only one activation transition commits; the other returns a structured conflict or safely re-evaluates; exactly one active version remains | Active pointer must never fork |
| 31 | Activating an older version with a different `base_url` | Executor immediately targets the older version's `base_url` snapshot and the tool-server mirror updates; sessions/credentials unchanged | Rollback must switch the call target, not just tools |
| 32 | No spec change but candidate curation edited | Save creates a new version because curation changed; if neither spec nor curation changed, "No changes" creates nothing | Version creation rule must be precise, not spec-only |
| 33 | Tool-name collision with a retained older tool row | Save/activation blocked with actionable conflict; no overwrite/duplication; resolving identity/spec is required | Shared tenant namespace includes historical rows |
| 34 | Rollback to a version where an operation is absent/unselected | That tool is hidden/unavailable; its row/grants/bindings stay stored; activating a later version containing it restores availability | Absence semantics must not destroy configuration |
| 35 | Version list growth over time | Ordered versions retained for rollback/traceability until integration deletion; no automatic pruning that loses the active version | Operators need rollback history |
| 36 | Edit-save attempt to change the specification | Edit mode blocks it with a read-only snapshot and an Upgrade entry; basic-info/curation saves never replace the spec or create a version | Prevents bypassing versioning |
| 37 | Multiple saved draft versions awaiting activation | Any one can be activated; activating demotes the previous active and leaves other drafts intact; no automatic activation of the newest | Users must choose explicitly |
| 38 | Curation on an inactive version while active version serves | Inactive-version curation persists with no agent effect; active version/tools remain unchanged | Prevents cross-version bleed |
| 39 | Concurrent curation toggle and activation | Both are serialized; activation projects the target version's final curation; no half-projected state | Projection must be consistent with version data |
| 40 | Save/activation retried after confirmation | Applied-marker/idempotency prevents duplicate versions or repeated activation writes | Retried assistant/UI writes must be safe |
| 41 | Large specification upgrade (many operations) | Compare returns bounded changed-only data; save stays transactional; unchanged operations not listed; UI remains usable | Enterprise specs can be large |

---

## 5. Acceptance Criteria Checklist

Status legend: `[ ]` planned; tick when referenced scenarios pass in their layer.

### Create / Read / Update / Delete (API Integration)

- [ ] Create a new API integration with a unique-per-tenant slug and OpenAPI 3.x (JSON or YAML) spec — S9, S10, S16, S49
- [ ] Created integration appears in list with slug, status, operation count, session count — S21, S65
- [ ] List all accessible integrations; open one to view curated operations, descriptions, schemas, sessions — S65, S69, S71, S72
- [ ] Edit name/description and curated operations/descriptions; saved and reflected immediately — S19, S25, S71, S75
- [ ] Parent list refreshes after create/edit/delete dialog without page reload — S66, S67, S75
- [ ] Related counts and tool-name validity update automatically — S19, S67, S71, S75
- [ ] Delete with confirmation removes integration and updates counts — S25, S66
- [ ] Recreate with same slug after deletion succeeds — S25, S67
- [ ] Invalid specs rejected with clear actionable message — S11, S12, S13, S70
- [ ] Duplicate slugs within tenant rejected — S49, S61, S69
- [ ] Required fields and at least one exposed operation enforced before activation — S20, S69, S74

### Staged Setup Wizard

- [ ] Staged flow create → import → curate/describe → sessions → finish — S26, S64, S68
- [ ] Work preserved navigating back/forth; a newer specification creates a version and asks whether to activate rather than silently changing what agents see — S23, S68, S100, S108, S117
- [ ] Tools visible only after activation; draft exposes nothing — S18, S20, S53, S88, S93
- [ ] Draft can be reopened and completed later — S26, S68, S116

### Operation Catalogue Persistence & Toggling

- [ ] Importing a specification stores the full operation catalogue, not only the exposed subset — S88, S100
- [ ] Unexposed operations remain stored and visible, clearly distinguishable from exposed — S88, S99
- [ ] The full catalogue survives navigation away and reopening the integration — S88, S116
- [ ] Enable/disable any operation at any time without uploading or reloading the spec, and without creating a new version — S89, S90, S91, S99
- [ ] Toggling takes effect immediately: active enable makes the tool available; disable makes it unavailable — S90, S91, S92
- [ ] Disabling preserves skill bindings and permission grants; re-enabling restores prior state without reconfiguration — S92, S96
- [ ] Toggling works for draft, active and inactive versions; exposed count updates immediately — S89, S90, S93, S99

### API Integration Versions, Upgrade & Rollback

- [ ] A version is a saved snapshot of the specification plus its operation catalogue and curation — S100, S119
- [ ] At most one version is active; initial setup produces version 1 — S100, S109
- [ ] Opening an integration shows the active version's catalogue; the version list inspects/activates another version — S99, S115
- [ ] Enable/disable and description edits update the version in place and do not create a version; a new version is created only when an upgrade is saved and something changed — S89, S105, S106
- [ ] Administrator can upload a newer OpenAPI 3.x spec (JSON or YAML) for an existing integration — S101
- [ ] Compare shows a concise changed-operations list only (added/removed/modified); unchanged operations are not listed — S101, S102, S120
- [ ] The new version is adjusted with the normal operation controls (enable/disable, descriptions); no separate per-operation approval step — S103, S120
- [ ] Save creates a new version only if something changed; otherwise "No changes" and no version — S105, S106
- [ ] Invalid/unsupported specification rejected with a clear message, creates no version, leaves active version untouched — S104, S120
- [ ] After saving, activation confirmation is requested; nothing changes for agents until confirmed — S108, S109
- [ ] Declining keeps the new version saved but inactive and the current active version serving — S108
- [ ] Version list allows activating any version, including an earlier one (rollback) — S111, S115, S120
- [ ] Version list records creator and activator with timestamps for traceability — S110, S115, S119
- [ ] Activating a version makes its enabled operations available and hides operations absent/not enabled in it — S110, S111
- [ ] Skill bindings and permission grants are preserved across version switches and rollback — S94, S111, S112
- [ ] Authentication sessions belong to the integration, are shared across versions, and never change on switch — S114
- [ ] Administrator-authored descriptions are carried into a new version unless changed — S103
- [ ] Upgrade screen shows only the changed list plus normal controls; detailed explanations appear only via help icon/dialog — S99, S120
- [ ] No upgrade applied automatically/in background; no version activated without confirmation — S108, S109, S118
- [ ] Zero-change compare stays on the source step with `No changes — no new version was created` and never opens the candidate editor or saves — S132
- [ ] Saved source URL is prefilled on upgrade and inherited by new versions unless replaced — S130, S131

### Operation Curation & Descriptions

- [ ] Import all operations; choose subset; exposed count shown — S19, S71
- [ ] Review each selected operation's schema — S14, S71
- [ ] Supply description where none, or override API description; effective description shown to agents/picker — S19, S71
- [ ] Exposed tools follow `<slug>____<operation>` naming and appear in registry — S16, S21, S47, S52
- [ ] Description typing stays local to the row and commits on blur; no duplicate "Save curation" action (Next persists in place) — S126
- [ ] Description editing hidden on unexposed rows with schema preview retained; tool name shown only when exposed — S136
- [ ] Spec can be imported/upgraded from a Specification URL; saved `source_url` reused and inherited; invalid URL rejected cleanly — S128, S129, S130, S131
- [ ] Summary used as description when API description is absent — S134
- [ ] DynamicSchemaForm renders required union/`anyOf`/untyped fields (e.g. Resend `/emails` `to`) — S135
- [ ] Wizard and upgrade page bottom padding keeps actions clear of the assistant FAB — S127

### Operation Testing

- [ ] Any version's operation can be tested (draft, active, historical) without activating or exposing it, using the integration's shared sessions — S122
- [ ] Operation test returns `{success, result, error, raw_response}`; unknown operation 404, validation failure `success=false`, no secrets returned — S123
- [ ] Catalogue "Test tool" dialog selects a session (default/sole preselected) and shows result/error; MCP Hub test dialog is API-aware with no passthrough — S124
- [ ] Test results open in a dedicated `Test result` dialog (success Alert + read-only JSON; failure Alert with error; HTTP/API exceptions also shown there; invalid JSON in MCP dialog) with no inline result block — S138
- [ ] Catalogue rows and test dialog expose schema preview; catalogue rows omit the availability text label; test dialog hides tool name when unexposed — S133
- [ ] Form↔raw JSON switching preserves values in both test dialogs — S137

### Named Sessions & Authentication

- [ ] Multiple named sessions with API key / bearer / basic / none — S28, S41, S72
- [ ] Default designation; sole session treated as default — S31, S72
- [ ] Create dialog defaults to bearer with bearer-first ordering and an auth help popover; API-key `How the key is sent` selector defaults to `bearer` — S125
- [ ] API-key presets: `bearer` (`credential_config {in:'header', name:'Authorization', as_bearer:true}`, sending `Authorization: Bearer <key>`), `x_api_key` (`X-API-Key`), `query` (custom parameter name), and `advanced` (custom header key/value template with `{api_key}`, rejecting missing placeholder), with edit read-back — S139
- [ ] Edit rotates without duplicate; omission preserves secret — S33, S72
- [ ] Protected tenant secrets; no value/ciphertext returned, only configured indicator — S7, S32, S35, S60, S85
- [ ] Removing session / default change updates count and default indicator immediately — S31, S34, S72
- [ ] Activation fails with clear message when required auth details missing — S20, S30, S74

### Agent Parity

- [ ] API tools granted/permissioned like MCP tools; role/skill rules unchanged — S50, S51
- [ ] Agent invokes API tool through same path with no agent-side change — S38, S42, S43, S44, S51
- [ ] Skill binds API tools alongside MCP tools; same lazy loading rules — S51, S82
- [ ] Assistant sees API tools with same visibility as MCP tools — S52, S58

### Tool Selection Dialog (Skill Editor)

- [ ] All tools (MCP, API, platform) in one consistent picker — S78, S82
- [ ] Search by tool name and description — S76
- [ ] Filter by server/integration display name; clear filters — S77
- [ ] Grouped by owner with clear display names — S78
- [ ] Active/inactive (and unavailable) state indicated, reflecting the active version — S78, S96
- [ ] Selection count visible and updates immediately — S78
- [ ] Description reveal never toggles selection; hidden when no description — S79
- [ ] Usable/scannable with many tools (paging, stable layout) — S81

### Conversational Management (Control Center Assistant)

- [ ] Create/read/update integrations and sessions at form parity (credentials never echoed) — S57, S58, S59, S60
- [ ] Writes require preview-and-approval; rejection/timeout writes nothing — S58
- [ ] Deletion never exposed — S57
- [ ] Invalid input returns structured actionable validation errors — S61
- [ ] Operation toggling, upgrade save and version activation follow parity: every write (including saving a version and activating one) requires preview-and-approval; nothing is applied automatically and no version is activated without confirmation; no per-change approval workflow — S97, S108, S118
- [ ] Assistant supports URL-based initial import and upgrades (`spec_source_url`/`candidate_spec_source_url`), update-time initial import and slug edit while no version exists, and `activate_integration`/`deactivate_integration` lifecycle flags — S140, S141, S142
- [ ] `get_api_integration.test_operation` tries a version operation read-only (no approval) and returns `test_result`; validation failures are structured — S143
- [ ] `credential_config` schema documents the API-key presets while credential values stay UI-only and indicators only — S144
- [ ] Runs under requesting user's permissions and tenant — S62, S95, S97, S118

### On-demand UI Help

- [ ] API Integrations list, wizard, curation, catalogue, upgrade, activation and sessions surfaces keep explanatory copy behind `HelpPopover`/`VersionHelpDialog` (no inline subtitle paragraphs, long helperTexts or info Alerts); tests open help before asserting moved copy — S145, S146
- [ ] Operation rows show only the live effective description when curated; source/operations subtitles, `footerHint`, `descHint` and `descriptionHint` removed; sessions empty text is "No sessions yet." — S145
- [ ] Session form `formHelp`/`apiKeyPresetHelp`, skill picker title help and Skill Editor basic-info/generated-tool-reference help carry the moved copy via `t()` — S146

### Permissions, Isolation & Notifications

- [ ] Module gated by `integration::api_integration` with read/manage — S54, S55
- [ ] Permission appears in policy editor selectors; without it module inaccessible — S55, S56, S64
- [ ] Multi-tenancy: integrations/slugs/operations/sessions tenant-owned; uniqueness/resolution/grants tenant-contained — S8, S45, S49, S87
- [ ] API Integrations appears as new top-level item under Integrations, distinct from MCP Hub — S64
- [ ] Deactivating/removing makes tools unavailable going forward — S22, S53, S87

### Change-lifecycle DB obligations

- [ ] Migration applied and verified; backend tests run after `alembic upgrade head` — S1–S8, S119
- [ ] Schema verified via `information_schema`; negative constraint tests present — S1, S3, S4, S5, S119
- [ ] Existing MCP rows backfill to `kind=mcp` non-draft — S2, S6
- [ ] At least one unmocked real-backend E2E scenario passes (upgrade → save → activate → rollback) — §1, §6 (`api-integrations.real-backend.spec.ts`), S121
- [ ] No secrets in responses/logs/AR/CH; service segregation intact — S43, S48, S83, S85, S86

---

## 6. Test File References

Paths follow `easyspec-config.yaml` → `source.tests`. All files below were created or updated for this change.

### Backend

| File | Status | Focus |
|---|---|---|
| `backend/tests/services/_api_integration_helpers.py` | **New** (test support helper) | Shared fixtures/builders for API-integration tests: tenants, sample OpenAPI specs, integrations, versions and sessions (not collected by pytest) |
| `backend/tests/db/test_api_integration_migration.py` | **New** | S1, S2, S6, S7, S8, S119: `information_schema` columns/enums/FKs (incl. `ApiIntegrationVersion`, `active_version_id`, `source_url` migration `57c25f6b3639`, version-scoped operations), absence of import-review/change-set tables, existing-row backfill `kind=mcp`/non-draft, downgrade/upgrade round-trip, no new secret column |
| `backend/tests/services/test_api_integration_models.py` | **New** | S3, S4, S5, S119: defaults/enums, nullable/unique projection link, negative constraint inserts, singleton invariants (one active version agreeing with the active pointer, one default session), version/operation constraints and cascade behaviour |
| `backend/tests/unit/test_api_integration_importer.py` | **New** | S9–S17, S88, S102, S113: JSON/YAML, version/Swagger 2.0 rejection, malformed structure, full-catalogue extraction incl. unexposed, stable identity facts, `base_url` snapshot extraction, `spec_title`/`spec_version` (from `info.version` with OpenAPI protocol fallback), param/body schema conversion incl. `x-parthenon-routing`, key/tool-name derivation & dedup, credential URL strip, warnings |
| `backend/tests/unit/test_api_integration_spec_source.py` | **New** | S128: URL validation/no embedded credentials, format detection, fetch success, redirect rejection, HTTP error mapping, bounded timeout/size |
| `backend/tests/services/test_api_integration_projector.py` | **New** | S18–S27, S88, S93, S94, S110–S112, S116: version catalogue persistence (unexposed), draft exposes nothing, curation/effective description, activation gate failures, stable tool projection/repoint, activation/deactivation/rollback with preserved grants & bindings, base_url mirror, delete/slug reuse, wizard-stage derivation, editability |
| `backend/tests/services/test_api_integration_exposure.py` | **New** | S89–S98: in-place curation (no new version), active/draft/inactive version toggling, immediate availability, preserved grants/bindings and re-enable/activation restore, absence semantics, view-only rejection, derived counts |
| `backend/tests/services/test_api_integration_versions.py` | **New** | S100–S118, S130, S131, S134: initial version 1, changed-only comparison, stable-identity classification, copy-forward defaults/candidate curation, invalid/no-change paths, save-only-when-changed, saved `source_url` resolution/inheritance (`test_effective_description_falls_back_to_summary` covers curated → API description → summary), collision blocking, activation prompt/decline, explicit activation and single-active invariant, rollback, traceability, shared sessions, active-version `base_url` authority/mirror, discard |
| `backend/tests/services/test_api_integration_sessions.py` | **New** | S28–S37, S114: auth subset, auth detail validation, default rules, indicators, omission/rotation, deletion, credential-config hygiene (incl. `value_template` placeholder requirement in `test_credential_config_hygiene_allows_only_non_secret_metadata`), inactive toggle, shared across versions |
| `backend/tests/services/test_api_integration_rest_executor.py` | **New** | S40–S44, S83, S84, S113, S122, S123, S139: request building from the active version's `x-parthenon-routing` mapping, active-version `base_url` authority (mirror ignored), four auth modes incl. API-key `as_bearer` (`test_api_key_as_bearer_sets_authorization_header`) and advanced `value_template` custom header key/value rendering (`test_api_key_value_template_renders_custom_header_key_and_value`), session resolution order, call-time decryption, response/error mapping, timeout, no secret in results/errors/log capture; `execute_operation` tests a draft/unexposed operation against the version's `base_url` snapshot and rejects an operation from another version |
| `backend/tests/api/v1/test_api_integrations_routes.py` | **New** | S20, S24, S25, S28–S35, S49, S55, S62, S88–S99, S100–S118, S122–S124, S128–S131: routes, CRUD, initial import → version 1 (incl. `test_initial_import_can_fetch_from_source_url`), version list/compare/save/detail/operations update/activate/discard, saved `source_url` saved/reused for upgrade (`test_source_url_saved_and_reused_for_upgrade`), spec-fetch endpoint (`test_spec_fetch_endpoint`), operation test route (tries a version operation without activating), in-place curation, no-change/invalid/collision/view-only errors, permissions 403, duplicate/reserved slug, delete/slug reuse, cross-tenant 404/isolation |
| `backend/tests/api/v1/internal/test_mcp_proxy_api_dispatch.py` | **New** | S38, S39, S42, S45, S53, S91, S94, S111: kind-based dispatch branch, shared validation, inactive/draft/hidden/disabled/absent rejection, tenant scoping, fail-closed internal certificate |
| `backend/tests/api/v1/internal/test_api_integration_skill_dispatch.py` | **New** | S51, S92, S94, S96: lazy descriptors/invocation resolve projected API tools, binding/permission/input revalidation, hidden tools excluded while bindings preserved and restored on re-enable/rollback |
| `backend/tests/api/v1/test_api_integration_shared_catalogue.py` | **New** | S27, S46, S47, S50, S91: `GET /mcp/tools` owner metadata, hidden/disabled exclusion, tool test via shared dispatch, MCP Hub `kind=api` exclusion, permission grant/revoke |
| `backend/tests/communication_hub/test_api_integration_tool_exposure.py` | **New** | S48, S52, S53: CH catalogue/dispatch transparency, hidden/unpermitted API tools absent, secret-free error mapping |
| `backend/tests/unit/test_api_integration_management_parity.py` | **New/updated** | S57–S62, S97, S108, S118, S140–S144: new cc families, parity metadata, schema parity incl. `_apply_read_schemas` `get_fields` and `test_operation`, URL import/upgrade source URL (`test_assistant_url_spec_import_and_upgrade_source_url`), slug update/lifecycle flags/test_operation (`test_assistant_slug_update_lifecycle_flags_and_test_operation`), curation/version-save/activation sub-actions, preview/approval, no delete/auto-activation/per-change approval, credential indicators/boundary, structured validation errors, permission/tenant scoping |
| `backend/tests/services/test_assistant_seeder_api_integrations.py` | **New** | S63: cc rows/bindings seeded idempotently per tenant |
| `backend/tests/unit/test_assistant_knowledge_api_integrations.py` | **New/updated** | S63, S97, S118, S140–S144: API-integration/versioning/activation knowledge facts incl. source URLs, slug edit rule, `test_operation`, lifecycle flags and credential_config presets |
| `backend/tests/unit/test_resource_type_manifest.py` | **Updated** | S54, S55: integration group size, new type entry/submodule |
| `backend/tests/unit/test_management_mcp_tools.py` | **Updated** | S57: management family count/name/parent-scope coverage incl. `api_integration` and `api_session` |
| `backend/tests/unit/test_management_tool_permission_parity.py` | **Updated** | S57–S62: new families parity metadata/verbs mapped to `integration::api_integration` |
| `backend/tests/integration/test_namespace_permission_evaluation.py` | **Updated** | S54, S55: manifest/group counts incl. `integration::api_integration` |

### Frontend

| File | Status | Focus |
|---|---|---|
| `frontend/src/__tests__/_i18nTestHelper.ts` | **New** (test support helper) | Resolves `t()`/`hasTranslation` against the real English catalogue for component tests |
| `frontend/src/__tests__/ApiIntegrationsListPage.test.tsx` | **New/updated** | S64–S67, S99, S115, S145: list, counts/status chips, active-version/draft indicators, loading/empty/error, catalogue/sessions/upgrade actions, delete dialog impact + error display + refresh, deactivate/reactivate; page-title help popover reveals `subtitle`/`hint`/`emptyBody` and closes |
| `frontend/src/__tests__/ApiIntegrationWizard.test.tsx` | **New/updated** | S68–S71, S74, S88, S117, S126, S133, S134, S136, S145: stages/state preservation, validation, initial import errors/warnings (incl. Specification URL / Load from URL and saved URL snapshot), full-catalogue display/filters and in-place curation (description editing hidden on unexposed rows, blur commit, live effective description only when curated, no duplicate "Save curation" action), read-only edit-mode spec snapshot with Upgrade entry (no overwrite), sessions step, version-1 activation errors, edit-active save-in-place, deactivate, reopen; wizard/basic-info/spec-import/operations/review help popovers opened and closed |
| `frontend/src/__tests__/ApiSessionsPanel.test.tsx` | **New/updated** | S72, S73, S114, S125, S139, S145, S146 (20 tests): auth subset excludes oauth2/passthrough, default bearer + authentication help popover, indicators, omission preserves, rotation, default/delete handling (403 test uses bearer token), dialog permission error, no secret rendered; API-key preset selector covering the default Bearer preset, `X-API-Key` preset, advanced custom header key/value, advanced missing-placeholder rejection, and query preset with custom parameter name; sessions/form/preset help popovers reveal moved notes and close; empty text "No sessions yet." |
| `frontend/src/__tests__/ApiOperationCatalogueDialog.test.tsx` | **New/updated** | S99, S124, S133, S137, S138, S145: full catalogue of selected version incl. unexposed, All/Exposed/Not exposed filter + search, per-row in-place toggle immediate counts/availability, active vs draft messaging (draft Alert title-only), schema preview per row ("View schema"), no availability text label, tool name only on exposed rows, view-only inactive-version banner + Activate action, versions table (status/counts/creator/activator traceability/View/Activate), upgrade navigation, help icon/dialog incl. draft item, "Test tool" dialog flow (session fetch/selection, typed/raw JSON sync, schema preview, hidden tool name when unexposed) with the result shown in the dedicated `Test result` dialog for both success and failure |
| `frontend/src/__tests__/TestMcpToolDialog.test.tsx` | **Existing** | S124, S138: existing MCP passthrough/non-passthrough session-picker tests remain green alongside the shared `Test result` dialog (result dialog is additive; inline result block removed) |
| `frontend/src/__tests__/ApiSpecUpgradePage.test.tsx` | **New/updated** | S108, S113, S120, S130, S132, S136, S145: current active version display, saved source URL prefilled + Load from URL, invalid spec rejection with no candidate state, concise changed-only list with fact labels/counts (no unchanged), zero-change compare staying on source step with `No changes — no new version was created` (no candidate editor/save), normal operation controls (added unexposed, filters/search/bulk/description only on exposed rows), save creates version only when changed, collision/invalid errors, activation prompt Activate/Not now, decline leaves active unchanged, activation dialog content (zero-exposed warning, preserved bindings/sessions, activation note behind help popover), help dialog content and concise-page check; source help popover and moved copy |
| `frontend/src/__tests__/DynamicSchemaForm.test.tsx` | **New** | S135: `anyOf`/union/required field rendering (e.g. Resend `/emails` `to`), untyped/array/object JSON fallback fields, `integer` number input |
| `frontend/src/__tests__/skillToolPickerModel.test.ts` | **New** | S76–S81, S96: owner metadata/grouping/filter/search/paging/bulk-select helpers, locked-entry and unavailable-reference handling reflecting the active version |
| `frontend/src/__tests__/SkillToolPickerDialog.test.tsx` | **New/updated** | S76–S82, S96, S146: search, owner filter, grouping/badges, counts, description toggle without selection change, bulk select/clear, locked cc entries, paging, unavailable bound references not selectable but preserved, availability refresh after activation/rollback; title help popover carries moved subtitle/descriptions/generate/cc/noMatch copy |
| `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` | **Updated** | S56: frontend/backend manifest parity incl. new type + group |
| `frontend/src/__tests__/AppShell.test.tsx` | **Updated** | S64: API Integrations nav item under Integrations and nested upgrade-route selection |
| `frontend/src/__tests__/SkillEditor.fixes.test.tsx` | **Updated** | S82, S146: picker filter label updates and basic-info/generated-tool-reference help popovers |
| `frontend/src/__tests__/SkillEditor.singleSurface.test.tsx` | **Updated** | S82, S96: unavailable bound API tool kept checked-disabled in the picker |
| `frontend/src/__tests__/SkillEditor.toolHelp.test.tsx` | **Updated** | S82, S146: picker tool row/description toggle selection semantics and help popovers |

### E2E

| File | Status | Focus |
|---|---|---|
| `e2e/tests/_apiIntegrationsMock.ts` | **New** (test support helper) | Stateful in-memory mock of the API integration REST surface (CRUD, import, `POST /api-integrations/spec-fetch`, exposure, compare/save, activation/rollback, sessions, `POST .../operations/test`) used by mocked Playwright specs |
| `e2e/tests/api-integrations.spec.ts` | **New/updated** | S64–S99, S120, S124, S132, S133, S138, S145: mocked flows incl. list/counts/indicators, permission denial, create → initial import → curate → sessions → activate, in-place catalogue toggling with preserved bindings, testing an operation from the catalogue with a session and asserting the result in the `Test result` dialog, upgrade compare (changed-only) → save new version → Not now → activate → rollback, invalid specification rejected and no-change upgrade creates nothing (`No changes — no new version was created` stays on source step), edit active in place (no spec change), delete impact/refresh/error; help popovers opened where moved copy is asserted |
| `e2e/tests/api-integrations.real-backend.spec.ts` | **New** (DB-change obligation) | S121: `Real Backend Integration - api integrations` — unmocked create → import version 1 → toggle exposure → configure session → activate v1 → upload newer spec → compare → save v2 (`spec_version` from `info.version`, active unchanged) → decline → activate v2 → verify availability/base-url mirror → rollback to v1 → verify restoration/stable tool identity → cleanup/slug reuse; auth via `REAL_API_TOKEN` or fresh-tenant registration with seeded dev-account fallback |
| `e2e/tests/skill-tool-picker.spec.ts` | **New/updated** | S76–S82, S96, S146: search/filter/grouping/description toggle/bulk selection/unavailable bound tools/availability after activation; help popover assertions where moved copy is checked |

### Pre-test execution note

Before running any backend suite or the real-backend E2E spec: `cd backend && python -m alembic current` must show the new migration head; otherwise run `python -m alembic upgrade head` and restart backend services. Frontend tests use the JSON reporter (`npx vitest run --reporter=json --outputFile=vitest_results.json`).
