# Implementation Plan: api-to-mcp-integration

## Overview

Implement the **API Integrations** module on the shared MCP tool-server registry: generalise `McpServer` with a source-kind discriminator (`mcp | api`) and `draft` status, add the API-integration profile, ordered **version** snapshots and version-scoped full operation catalogue, and reuse the existing session, tool, permission and binding rows. Backend work covers the OpenAPI importer, in-place curation and exposure toggling, version create/compare/activate/rollback with stable tool projection, a Control Center REST executor using the active version's base URL, permission-gated API routes, and Control Center Assistant parity (direct URL import/upgrade, update-time spec import, slug edit rule, lifecycle flags and a read-only `test_operation` diagnostic). Frontend work covers the API Integrations list, operation catalogue and version list, concise upgrade screen with activation/rollback and help dialogs, staged setup wizard, session manager, permission manifests/routing/navigation, plus the Skill Editor tool picker optimisation; explanatory copy on these surfaces is on-demand behind shared `HelpPopover` (`?`) icons or `VersionHelpDialog`.

## Task Checklist

### Phase 1 — Database & Models
- [x] 1.1 — Extend shared tool-server model with `kind`, `draft` status, and stable projected-tool link
- [x] 1.2 — Create API integration profile, version, and version-scoped operation models
- [x] 1.3 — Generate, review, and apply Alembic migration

### Phase 2 — Backend Domain Services
- [x] 2.1 — Build OpenAPI 3.x importer and validator with full catalogue extraction
- [x] 2.2 — Build curator/projector with version catalogue, in-place curation, stable tool projection, and activation/rollback
- [x] 2.3 — Build version service with changed-only comparison, save-only-when-changed, activation/rollback, and traceability
- [x] 2.4 — Build operation exposure toggle service for in-place curation
- [x] 2.5 — Build API integration registry/lifecycle service
- [x] 2.6 — Build Control Center REST executor using the active version base URL
- [x] 2.7 — Add kind-based dispatch branch to the internal tool proxy
- [x] 2.8 — Share owner metadata and version-aware visibility in the tool catalogue

### Phase 3 — Backend API Routes & Resource Types
- [x] 3.1 — Register `integration::api_integration` in backend resource-type manifest
- [x] 3.2 — Add API integration, version, curation, and session Pydantic schemas
- [x] 3.3 — Add API integration API session service (API auth subset)
- [x] 3.4 — Add API integration core routers (CRUD, initial import, integration lifecycle, sessions) and mount them
- [x] 3.5 — Add version routers (list, compare, save, detail, operations update, activate, discard)

### Phase 4 — Control Center Assistant Parity & Seeding
- [x] 4.1 — Register `api_integration` and child `api_session` families with version/curation parity fields
- [x] 4.2 — Implement management-tool dispatch including curation, upgrade save, and version activation
- [x] 4.3 — Seed new `cc____` rows and add assistant knowledge facts
- [x] 4.4 — Enforce preview/approval safeguards for toggling, upgrade save, and version activation

### Phase 5 — Backend Tests
- [x] 5.1 — Schema and migration tests
- [x] 5.2 — OpenAPI importer/validator unit tests
- [x] 5.3 — Curator/projector and in-place curation tests
- [x] 5.4 — Version service creation, comparison, and copy-forward tests
- [x] 5.5 — Activation, decline, rollback, traceability, base URL, and collision tests
- [x] 5.6 — REST executor and dispatch branch tests
- [x] 5.7 — API route, permission, and tenant isolation tests
- [x] 5.8 — Assistant parity and seeder tests
- [x] 5.9 — Shared catalogue, skill dispatch, and Communication Hub exposure tests

### Phase 6 — Frontend Module
- [x] 6.1 — Update frontend resource-type manifest and shared types
- [x] 6.2 — Add API integration/version hooks and i18n keys
- [x] 6.3 — Add routes and Integrations navigation entry
- [x] 6.4 — Build API Integrations list page, version indicator, and delete dialog
- [x] 6.5 — Build wizard shell, stage persistence, and basic-info step
- [x] 6.6 — Update wizard spec-import step to read-only snapshot with Upgrade entry and curation step to version catalogue
- [x] 6.7 — Build sessions manager and sessions wizard step
- [x] 6.8 — Build review/finish step with version-1 activation and edit-in-place flows
- [x] 6.9 — Build operation catalogue and versions dialog with filters, in-place toggling, version list, and rollback actions
- [x] 6.10 — Build concise upgrade screen with source upload/compare, changed-operations list, and normal operation controls
- [x] 6.11 — Build version activation confirmation dialog and help dialogs

### Phase 7 — Skill Tool Picker Optimisation
- [x] 7.1 — Add tool-catalogue owner and active-version availability metadata to the picker data model
- [x] 7.2 — Build optimised tool picker component and pure model helpers
- [x] 7.3 — Integrate picker into Skill Editor preserving locked cc behaviour
- [x] 7.4 — Add picker i18n keys and large-catalogue paging
- [x] 7.5 — Reflect active-version availability and preserve unavailable bound tools in the picker

### Phase 8 — Frontend Tests & E2E
- [x] 8.1 — List page tests and manifest/nav test updates
- [x] 8.2 — Wizard component tests
- [x] 8.3 — Sessions manager tests
- [x] 8.4 — Tool picker tests and Skill Editor test updates
- [x] 8.5 — Catalogue and versions UI tests
- [x] 8.6 — Upgrade screen, activation prompt, and help dialog tests
- [x] 8.7 — Playwright E2E tests including a real-backend upgrade/activate/rollback flow

### Phase 9 — Final Verification & Documentation
- [x] 9.1 — Run full verification sweep (backend, frontend, migrations, syntax)
- [x] 9.2 — Final consistency review and developer handoff

## Phase 1 — Database & Models

### Task 1.1 — Extend shared tool-server model with `kind`, `draft` status, and stable projected-tool link

Update `backend/app/db/models/mcp_hub.py`:

- Add `McpServerKind` enum (`mcp | api`) and `kind` column on `McpServer` defaulting to `mcp` (existing rows read as `mcp`).
- Extend `McpServerStatus` with `draft` (`draft | active | inactive | error`); MCP servers never use `draft`.
- Add one-to-one `McpServer.profile` relationship (string-resolved to avoid circular import) for `ApiIntegrationProfile`.
- Add optional `McpTool.api_operation_id` (unique one-to-one; nullable; points at the operation row in the **active version** of the owning integration, re-pointed on activation, cleared when absent; unset for MCP tools) plus relationship; keep `server_id` mandatory.
- Document that `McpTool` rows are stable per integration + operation identity across versions, that `McpSession` is structurally unchanged and shared across versions, and that for `kind=api` the tool server's `base_url` is a display mirror only (call target is the active version's snapshot).

**Done when:** models import cleanly, `McpSession`/`ToolPermission` fields are unchanged, and `kind`/`status`/`api_operation_id` columns are visible to Alembic autogenerate.

### Task 1.2 — Create API integration profile, version, and version-scoped operation models

Create `backend/app/db/models/api_integration.py` (new):

- `ApiIntegrationProfile` — one-to-one with a `kind=api` tool server (`tool_server_id` unique FK, cascade delete); `active_version_id` (optional FK to the single active version), `activated_at`, timestamps. No own tenant column, no denormalized spec metadata (read from active version).
- `ApiIntegrationVersion` — profile FK; `version_number` (monotonic, unique per profile; initial setup produces version 1), `ApiVersionStatus` (`draft | active | inactive`), `ApiSpecSourceFormat` (`json | yaml`), `spec_title` (from `info.title`), `spec_version` (from `info.version`, falling back to the OpenAPI protocol version), `base_url` (authoritative call target snapshot), `source_document` (JSON), `content_hash`, `ApiSpecParseStatus` (`valid | valid_with_warnings`; `invalid` is validator-only and never persisted), `parse_errors` (empty for stored versions), `warnings`, `base_version_id` (optional compared version), `change_summary` (display-only changed operation keys and added/removed/modified/unchanged counts), `created_by_id`, `created_at`, `activated_by_id`, `activated_at`.
- `ApiOperation` — version-scoped (`api_integration_version_id` FK, cascade delete, unique `(version, operation_key)`), stable `operation_key` (operationId else normalized method + path), optional `operation_id`, `HttpMethod`, `path`, `summary`, `api_description`, `curated_description`, `input_schema` (carries HTTP routing metadata under the JSON-Schema extension key `x-parthenon-routing` plus per-property `x-in`/`x-param-name`; no separate routing column), `response_schema`, `tool_name` (derived from stable identity, immutable for that identity, unique per tenant), `is_selected` (exposure flag), `ApiOperationSyncStatus` (`pending | active | inactive` — no `removed`), timestamps.
- Version snapshot + version-scoped operations only (no separate import/review entities).
- Import new models/enums in `backend/app/db/models/__init__.py`.

**Done when:** autogenerate detects the three tables, all enums and unique constraints; no new secret column or secret-registry entry is introduced.

### Task 1.3 — Generate, review, and apply Alembic migration

- Run `alembic revision --autogenerate` from `backend/` after applying 1.1 and 1.2.
- Review the generated file for enum handling conventions (use `postgresql.ENUM(..., create_type=False)`), existing rows defaulting to `kind = mcp` and non-draft status, nullable `active_version_id`/`base_version_id`, correct unique constraints and reversible `downgrade()`.
- Apply with `alembic upgrade head`, verify `alembic current`, and confirm downgrade/upgrade round-trip locally.
- Note in the change that pre-test runs must execute `alembic upgrade head` (`.change.yaml` already has `has_db_changes: true`).

**Done when:** migration applies cleanly on an existing MCP dataset with all pre-existing servers reading as `kind=mcp`, and `alembic downgrade -1` then upgrade succeeds.

## Phase 2 — Backend Domain Services

### Task 2.1 — Build OpenAPI 3.x importer and validator with full catalogue extraction

Create `backend/app/services/api_integration/openapi_importer.py` (new):

- Detect JSON vs YAML (YAML via existing PyYAML availability) and parse into structured `ParsedSpec`; reject malformed documents, Swagger 2.x and unsupported versions with structured `OpenApiImportError` errors (field/path + actionable message). Invalid specs are validator-level failures only — callers must never persist a version from them. Capture `spec_title` from `info.title` (defaulting to `Untitled API` with a `missing_title` warning) and `spec_version` from `info.version`, falling back to the OpenAPI protocol version (`openapi`) only when `info.version` is absent.
- Validate required OpenAPI 3.x structure (`info`, `paths`, operations) and extract `ParsedOperation` entries for **every** operation (selected or not): stable identity (`operation_key`) from `operationId` when present else normalized method + path, optional `operation_id`, method, path, summary, API description, parameters, request body, response schema facts, and per-operation fact fingerprint used for change comparison.
- Convert path/query/header/cookie parameters and request body into a single agent-facing JSON Schema (required fields, types, enums, descriptions, nested body handling, `additionalProperties` policy); produce a read-only response-schema view from the selected success response. Store HTTP routing metadata (method, path template, parameter locations/names, request-body mode/content type) inside `input_schema` under the extension key `x-parthenon-routing` (`ROUTING_METADATA_KEY`), with per-property `x-in`/`x-param-name` markers; `operation_facts`/`diff_operation_facts` read from that metadata.
- Derive `tool_name` as `<slug>____<operation>` from the stable identity using existing naming helpers, de-duplicating predictably within the integration; expose the per-operation facts used by the version service's changed-operations comparison.
- Extract the specification's server `base_url` snapshot (reject/strip credential-bearing URLs), compute `content_hash`, and emit non-blocking warnings (e.g. missing operation identifier, multiple servers) in structured `warnings` / `valid_with_warnings`.
- Add `backend/app/services/api_integration/spec_source.py` (`SpecFetchError`, `FetchedSpec`, `normalize_spec_url`, `detect_spec_format`, `fetch_spec_from_url`): fetch hosted OpenAPI documents from absolute `http`/`https` URLs with no embedded credentials (reusing `sanitize_base_url`), refuse redirects with an actionable error, enforce a bounded 20s timeout and 5MB maximum, and return content + detected JSON/YAML format for initial import/upgrade.
- Pure service (no DB writes) returning parsed spec + full operation list + warnings + errors.

**Done when:** importer unit tests cover JSON/YAML, version rejection, malformed input, full-catalogue extraction, parameter/body conversion, stable operation-key derivation and tool-name de-duplication, and URL fetch validation/format detection/redirect/HTTP error paths; service performs no I/O beyond parsing/fetching.

### Task 2.2 — Build curator/projector with version catalogue, in-place curation, stable tool projection, and activation/rollback

Create `backend/app/services/api_integration/projector.py` (new):

- `persist_version_catalogue` — persist all imported operations (unexposed by default, or copied forward curation for upgrades) under a version; no tool projection for non-active versions.
- `update_version_curation` — apply enable/disable (`is_selected`) and `curated_description` edits **in place** on a version's operations (never creates a version); return derived exposed counts and effective descriptions. For the active version, immediately project/unproject the stable tool row; for draft/inactive versions, update catalogue only (no agent-facing effect until activation).
- `validate_activation_prerequisites` — valid version (valid/valid_with_warnings) with at least one exposed operation with non-empty effective description (`effective_description` falls back curated → API description → summary), integration active/activating with at least one active usable session (required auth details configured), slug namespace validity, and no tenant-wide tool-name collision; raise structured `ActivationPrerequisiteError`.
- `activate_version_projection` — project target version V: for each V operation find (by `tool_name`) or create one stable `McpTool` row (tenant from server, `name` = tool name, `original_name` = operation key, `description` = effective description, `input_schema` = schema, `api_operation_id` = V's operation), set `is_active` true iff `is_selected`; deactivate existing integration tools absent from V or unselected in V (`is_active=false`), clearing `api_operation_id` when absent; preserve tool rows, permission grants and skill bindings; set V operations `sync_status=active` (selected) / `inactive` (unselected) and other versions' operations `pending`/`inactive`; update the shared tool server's `base_url` display mirror to V's snapshot and set tool-server status active when activating the integration.
- `deactivate_integration_projection` — hide all visible tools (`is_active=false`) without deleting rows/grants/bindings; set active operation `sync_status=inactive` and server status `inactive`.
- `rollback` uses the same `activate_version_projection` for the older version (re-enables its selected operations, hides others, updates base_url mirror).
- `delete_projection` — remove projected tools (cascading grants/bindings via existing FKs) and leave the slug free for reuse; profile/versions/operations are removed by cascade.
- Draft (`McpServer.status=draft`) exposes nothing: version 1 catalogue/curation persists but no active tool rows until activation.

**Done when:** service tests cover version catalogue persistence, in-place curation, stable tool projection/repoint, activation/deactivation/rollback with preserved grants/bindings, base_url mirror update, and deletion cleanup.

### Task 2.3 — Build version service with changed-only comparison, save-only-when-changed, activation/rollback, and traceability

Create `backend/app/services/api_integration/versions.py` (new):

- `create_initial_version` — on initial spec import create version 1 as `draft` with full catalogue (all operations unexposed), spec snapshot, `base_url`, `created_by_id`/`created_at`; invalid spec creates no version; validate tenant-wide tool-name uniqueness before persisting.
- `compare_candidate` — validate/parse a candidate spec and compare it against the **active version** (falling back to the latest version when no version is active yet) by stable identity (operationId else method + path): return a concise changed-operations list (`added`, `removed`, `modified` with changed fact labels: path/method/parameters/request body/response schema/summary/API description) and counts; unchanged operations are excluded. Build candidate catalogue defaults: matching operations carry forward `is_selected` and `curated_description` while adopting new facts; added operations default unexposed; modified operations keep `curated_description` unless the admin edits it (optional candidate curation overrides are applied to the compare result/save). No version is created.
- `_resolve_spec_input` — accept pasted/uploaded content or fetch from a supplied `source_url` (content optional when a URL is supplied); persist the resolved `source_url` on initial import and upgrades, inheriting the compared version's saved `source_url` unless a new URL is supplied, and keeping the saved URL for content-verified upgrades. `_effective_description` applies curated → API description → summary.
- `save_upgrade_version` — from a candidate spec + candidate curation: create a new `draft` (non-active) version **only if something actually changed** relative to the active version (spec/operation facts or candidate curation differences such as exposure/description edits); record `base_version_id`, `change_summary`, `version_number` (next monotonic), resolved/inherited `source_url`, `created_by_id`/`created_at`. If nothing changed return a `VersionSaveResult` with `changed=false` ("No changes") and create nothing. Invalid spec creates no version. Tenant-wide tool-name collision blocks save with an actionable `VersionConflictError` (no overwrite). Active version, tools and agents remain untouched.
- `list_versions` / `get_version` — ordered versions with status, operation/exposed counts, created/activated traceability, spec metadata, `base_version_id`, `change_summary`; version detail with full operation catalogue and editable flag (active version and latest draft editable; other inactive versions view-only).
- `update_version_operations` — in-place curation via the projector (enable/disable + description; never creates a version); reject writes on view-only inactive versions.
- `activate_version` — explicit activation (also used for rollback by activating an older version): validate prerequisites/collision, demote previously active version to `inactive`, set target `active` with `activated_by_id`/`activated_at`, set profile `active_version_id`, run projection and base_url mirror update, mark integration active if needed. Never automatic/background.
- `discard_version` — optional removal of a non-active unactivated draft version (keeps at least the active version); cannot discard the active version.
- Exceptions `VersionValidationError`, `VersionConflictError`; result dataclass `VersionSaveResult`.

**Done when:** tests cover initial version, compare changed-only list, save-only-when-changed, no-change/invalid paths, copy-forward of curation/descriptions, added operations unexposed, assign-next version number, activation/decline/rollback, traceability fields, collision blocking, and tenant scoping.

### Task 2.4 — Build operation exposure toggle service for in-place curation

Create `backend/app/services/api_integration/exposure.py` (new):

- `set_exposure` — set `ApiOperation.is_selected` (and optionally `curated_description`) on a version's operation **in place** without creating a version; delegate to the projector's active-version projection when the version is the active version, and persist catalogue-only when the version is draft/inactive.
- Active version: enabling creates/reactivates the stable shared tool row immediately; disabling hides it (`is_active=false`) while keeping the row, permission grants and skill bindings, so re-enabling restores prior state.
- Draft/inactive version: selection persists but no tool becomes available; activation of that version later projects enabled operations.
- Reject toggles on view-only disabled/inactive versions or other-tenant operations with structured `OperationExposureError`; return derived exposed counts and availability state.
- No `removed` state: operations absent from a version simply have no row in that version; old versions retain their own catalogue.

**Done when:** tests cover active/draft/inactive in-place toggling, immediate availability on active version, preserved grants/bindings, re-enable restoration, and rejection of view-only edits.

### Task 2.5 — Build API integration registry/lifecycle service

Create `backend/app/services/api_integration/service.py` (new):

- `ApiIntegrationService` with tenant-scoped methods: create draft (unique-per-tenant slug across both kinds, reserved-prefix rejection, base URL validation without embedded credentials, name/slug pattern), list summaries (status, active version number/status, version count, exposed/catalogue counts, session count, last updated), get detail (profile/status, active version metadata/catalogue or requested version, versions summary, sessions indicators, derived wizard stage), update basic info, delete (delegates projection cleanup → shared tool server delete cascades sessions/credentials/tools/versions/operations).
- Initial import delegates to version service creating version 1; no direct spec replacement elsewhere. Version/curation/activation operations delegate to the version/exposure services.
- Integration activation (`activate_integration`) activates the draft integration with the current editable version (typically version 1) via the version service; deactivation hides tools; structured validation/conflict errors as service exceptions.

**Done when:** service exposes the full CRUD/initial-import/version-delegation/curation/activate/deactivate surface used by routes and assistant handlers, with all queries filtered by resolved tenant.

### Task 2.6 — Build Control Center REST executor using the active version base URL

Create `backend/app/services/api_integration/rest_executor.py` (new):

- `RestExecutor.execute` resolves the tool's active operation row (`tool.api_operation_id` → active version operation) and the owning integration's **active version**, using the active version's `base_url` snapshot as the authoritative call target (never the shared tool server's display mirror). Builds the outbound HTTP request from the operation mapping stored in `operation.input_schema["x-parthenon-routing"]` (`method`, `path` template with path-parameter substitution, query/header/cookie parameters, JSON request body; best-effort fallback when legacy metadata is absent) and tool arguments matching the input schema.
- Resolves the integration-level session via shared rules (role/identity-bound session when present, otherwise the server default session with sole-active-session fallback); sessions/credentials are shared across versions and never switched by version changes. Decrypts credentials only at call time via existing protected session-credential functions and vault context; credentials never leave Control Center, are never logged, and never appear in results.
- Applies supported authentication: `api_key` (carrier/preset from non-secret `credential_config`, including `as_bearer` and rendering `value_template` with `{api_key}` into the configured header/query/cookie key and value), `bearer_token`, `basic_auth`, `none`; rejects unsupported auth types for API sessions.
- Calls the external API with the project's existing outbound HTTP/SSL conventions and a bounded timeout; maps success responses to the standard tool result shape and HTTP/transport/credential failures to existing tool-error semantics (no secret material in error text). Returns structured errors for missing operation/session/credential, unreachable API, and rejected credentials.

**Done when:** executor tests cover all four auth methods, request mapping, response/error mapping, call-time decryption, active-version base URL authority (ignoring tool-server mirror), and assert no credential appears in results or errors.

### Task 2.7 — Add kind-based dispatch branch to the internal tool proxy

Create `backend/app/services/mcp/tool_dispatch.py` (new) and update `backend/app/api/v1/internal/mcp_proxy.py`:

- `ToolDispatchService.execute_tool` owns the shared pre-execution path: canonical tool-name resolution with tenant-scoped lookup, `is_active` and owning-server `active` gating (hidden/disabled/absent operations resolve no callable tool), input validation via `validate_mcp_tool_input`, role/identity resolution (agent type → role), and session resolution.
- Session resolution keeps the existing MCP role-mapped lookup unchanged and adds default/sole-session fallback for API-kind servers consistent with the existing default-session rule.
- Dispatch by owning tool server `kind`: `mcp` → existing `McpProxyEngine` path (OAuth refresh, passthrough, JSON-RPC unchanged); `api` → `RestExecutor`.
- `proxy_mcp_tool` keeps its wire contract (`McpProxyRequest`/`McpProxyResponse`, service certificate + signed tenant headers, 404/422/502 mappings) and delegates to the dispatch service; passthrough/JWT handling stays MCP-only.

**Done when:** MCP calls follow the unchanged path (existing proxy tests pass), active API tools execute through the REST executor, and unknown/inactive/draft/disabled tools are rejected fail-closed.

### Task 2.8 — Share owner metadata and version-aware visibility in the tool catalogue

- Extend `McpToolRead` (`backend/app/schemas/mcp_hub.py`) with owner metadata derived from the owning server: `server_kind`, `server_status`, and operation-availability indicator applicable to the active version.
- Extend `McpServerRead` with `kind`; update `backend/app/api/v1/mcp_hub.py` so MCP Hub server routes list/read/update/delete/sync/sessions treat `kind=api` rows as not found (helper guard), while shared tool routes (`list_all_tools`, tool permissions, tool skills, tool test) work for projected tools.
- Update `list_all_tools` and `get_mcp_tool` to surface visible projected API tools with owner metadata, preserving paging/sorting and cc visibility rules; disabled/absent operations stay out of the browsable catalogue while rows/bindings remain.
- Update tool test endpoint (`test_mcp_tool`) to execute through the shared dispatch path so visible API tools can be tested by administrators.
- Verify `SkillsDispatchRouter` descriptors and permission resolution reuse projected rows without a kind branch; `AgentPermissionManager` filters `McpTool.is_active` (hidden/deactivated tools resolve no callable tool) and preserves already-canonical `<slug>____<operation>` API tool names instead of rebuilding them from `original_name`.

**Done when:** tool catalogue responses include owner kind/status/availability, MCP Hub server endpoints never expose API integrations, and visible projected API tools appear alongside MCP tools in the existing catalogue endpoints.

## Phase 3 — Backend API Routes & Resource Types

### Task 3.1 — Register `integration::api_integration` in backend resource-type manifest

- Add `RT_INTEGRATION_API_INTEGRATION = "integration::api_integration"` to `backend/app/core/resource_types.py`.
- Add manifest entry with actions `read`, `manage`; add to `MODULE_GROUPS["integration"]`.
- Update `backend/tests/unit/test_resource_type_manifest.py` expectations (integration group size and new entry) as part of the same change.

**Done when:** manifest validation tests pass and `integration::*` wildcard covers the new type; fail-closed authorization accepts it.

### Task 3.2 — Add API integration, version, curation, and session Pydantic schemas

Create `backend/app/schemas/api_integration.py` (new):

- Create/update/read/summary/detail models for integrations (profile info, status, slug, base_url display mirror, active version summary, version count, exposed/catalogue/session counts, derived wizard stage, timestamps).
- Initial spec import request/response models (content or file upload payload, format, optional `source_url` with content optional when supplied, structured errors/warnings, full operation preview, created version 1 metadata) plus `ApiSpecFetchRequest`/`ApiSpecFetchResponse` (`{url}` → `{content, source_url, source_format}`).
- Version models: version read/summary (version number, status, spec title/version/base_url, `source_url`, parse status/errors/warnings, `base_version_id`, `change_summary`, created/activated traceability, counts), candidate compare request/response (content or `source_url`; candidate spec metadata + changed-operations list + counts + candidate catalogue defaults), save-version request (content or `source_url`, `changed`/created version result or "No changes"), version detail with full operation catalogue and editable flag, version operations update request/result (in-place `is_selected` and `curated_description` changes + availability/counts), version activation response (active/demoted versions, traceability) and discard response.
- Operation read/curation models (method, path, summary, api/curated/effective description, schemas, `is_selected`, `sync_status` pending/active/inactive, tool name, availability/editable flags).
- Session create/update/read models restricted to the API auth subset (`api_key`, `bearer_token`, `basic_auth`, `none`), non-secret `credential_config`, write-only credentials, `credentials_configured` indicator, default/active flags; reject `oauth2`/`passthrough`.
- Activation/deactivation response models with structured validation error payloads.

**Done when:** schemas enforce strong typing and auth-subset validation; version payloads carry no credentials; secret fields are write-only and never serialized.

### Task 3.3 — Add API integration API session service (API auth subset)

Create `backend/app/services/api_integration/sessions.py` (new):

- Tenant- and server-scoped session list/create/update/delete for `kind=api` tool servers, reusing `McpSession`, existing default-session rule (`_resolve_default_session`/`_clear_other_defaults` semantics), configured-indicator derivation and omission-preserves-stored-secret behaviour.
- Sessions are integration-level and shared across versions; never versioned or switched by version changes.
- Encrypt credentials with the existing `encrypt_session_credentials` path (protected `mcp_sessions.encrypted_credentials` envelope), store only non-secret metadata (carrier/scheme and an optional `value_template` that must be non-empty and contain the `{api_key}` placeholder) in `credential_config`, and delete protected credentials with the session.
- Validate required auth details per auth type (needed for activation usability) and prevent duplicate names per server; only default/sole-session rules apply.
- Session deletion/default changes return updated counts/indicators.

**Done when:** tests confirm no credential or ciphertext in responses, omission preserves the stored secret, rotation updates the same row, and invalid auth types are rejected.

### Task 3.4 — Add API integration core routers (CRUD, initial import, integration lifecycle, sessions) and mount them

Create `backend/app/api/v1/api_integrations.py` (new) and update `backend/app/api/v1/__init__.py`:

- Routers under `/api-integrations` with the core endpoints listed in `tech-spec.md` §API Changes: integration CRUD, spec URL fetch (`POST /api-integrations/spec-fetch`, `read`), initial spec import (creates version 1, accepts content or `source_url`), integration activate/deactivate, sessions sub-resource.
- Gate all routes with `require_permission(RT_INTEGRATION_API_INTEGRATION, ...)`: reads with `read`, mutations (create/update/delete/initial import/sessions/activate/deactivate) with `manage`.
- All handlers resolve tenant from request context and pass it to the service layer; structured 4xx payloads for validation/conflict/prerequisite errors; delete returns no content; missing/other-tenant ids return 404.
- Mount the routers in `backend/app/api/v1/__init__.py` beside `McpServerRouter`/`McpSessionRouter`.

**Done when:** core routes appear in the OpenAPI schema, permission checks are enforced, and tenant-scoped access is verified by API tests.

### Task 3.5 — Add version routers (list, compare, save, detail, operations update, activate, discard)

Extend `backend/app/api/v1/api_integrations.py`:

- `GET /api-integrations/{id}/versions` — list versions with status/counts/created/activated traceability and change summary.
- `POST /api-integrations/{id}/versions/compare` — validate candidate spec (`content`/`spec_content` or `source_url`, content optional when URL supplied) and compare to active version; returns concise changed-operations list (added/removed/modified only) + candidate catalogue defaults; creates nothing; invalid specs return structured errors.
- `POST /api-integrations/{id}/versions` — save upgrade from candidate spec (`content` or `source_url`, curated `source_url` inherited unless replaced) + curation: creates a non-active draft version only when something changed (returns version + change summary + saved `source_url`) or a "No changes" result; invalid specs create nothing; collisions return actionable conflict; active version untouched.
- `GET /api-integrations/{id}/versions/{version_id}` — version detail with full operation catalogue, metadata (incl. `source_url`), traceability and editable flag.
- `PUT /api-integrations/{id}/versions/{version_id}/operations` — in-place curation/exposure (enable/disable + tool descriptions); active version projects immediately, draft/inactive persists curation only, view-only versions rejected; no new version created.
- `POST /api-integrations/{id}/versions/{version_id}/activate` — explicit confirmation activation (forward or rollback by activating older version); demotes previous active, updates pointer/projection/base_url mirror, records activator/timestamp; blocks on collision/prerequisites.
- `POST /api-integrations/{id}/versions/{version_id}/discard` — optional discard of an unactivated non-active draft version; active version cannot be discarded.
- All version routes gated `read` (list/detail/compare) or `manage` (save/update/activate/discard) and tenant-scoped; every activation requires explicit request (no automatic/background activation).

**Done when:** version routes support the full compare→save→curate→activate/rollback lifecycle, invalid/no-change/collision paths return structured responses, and only explicit activation changes what is live.

## Phase 4 — Control Center Assistant Parity & Seeding

### Task 4.1 — Register `api_integration` and child `api_session` families with version/curation parity fields

Update `backend/app/services/agents/system_tool_registry.py`:

- Add `_PARENT_API_INTEGRATION = _ParentScope(family="api_integration", reference_fields=("integration_id", "integration"))`.
- Register `api_integration` (`api_integrations`, `RT_INTEGRATION_API_INTEGRATION`, create/update/list/get; no delete/revoke verb) and child `api_session` (`api_sessions`, `RT_INTEGRATION_API_INTEGRATION`, create/update/list/get, parent scope) in `_MANAGEMENT_RESOURCES`.
- Declare full-field-parity schemas: integration fields (name, slug with update-allowed rule while no spec/tools exist, description, initial spec `spec_content`/`spec_format`/`spec_source_url`, update-time initial import), operation curation entries (version id/number + operation key + exposure + curated description), upgrade save fields (candidate spec content or `candidate_spec_source_url` + optional curation), integration lifecycle flags (`activate_integration`/`deactivate_integration`) and version activation/discard actions; session fields (name, description, auth_type subset, `credential_config` whose schema description documents the API-key presets, default/active flags; credential values explicitly not accepted/echoed, configured indicator only).
- `get_api_integration` read schema includes the version list (status/counts/traceability/change summary), active version metadata and catalogue so the assistant can inspect before proposing version activation, plus a read-only `test_operation` object (`version?`, `operation_key`, `session_id?`, `tool_input?`) declared via `get_fields`/`_apply_read_schemas` returning `test_result`. Document rules: new version only when changed, invalid/no-change create nothing, no automatic activation, no per-operation approval workflow.
- Ensure parity metadata maps both families to `integration::api_integration` with write/read actions aligned to REST routes and read_action `read`.

**Done when:** registry exposes `cc____create/update/list/get_api_integration` and `cc____create/update/list/get_api_session`, parity tests pass, and no deletion verb is registered.

### Task 4.2 — Implement management-tool dispatch including curation, upgrade save, and version activation

Update `backend/app/api/v1/internal/management_tools.py`:

- Add `api_integrations` and `api_sessions` to `_SINGULAR_TO_PLURAL`, `_MODELS`, `_SERIALIZERS`, allowed create/update fields, eager-load options, and import-resolution maps.
- Implement serializers `_serialize_api_integration` (incl. active version/version list/availability) and `_serialize_api_session` (configured indicators only, never credentials/ciphertext), plus `_serialize_api_version` for version read/catalogue data; create/update builders (`_create_new_family`/`_apply_new_family_update`) delegate to the registry/session/version/exposure services so behaviour matches REST routes, accepting update-time spec import, slug edit before any version/tool, `candidate_spec_source_url` and lifecycle flags and surfacing `SpecFetchError` as structured errors.
- Handle structured sub-actions in update: operation curation (`PUT`-equivalent exposure/description updates via the exposure/version services), upgrade save (candidate spec content or `candidate_spec_source_url` → new non-active version only when changed; "No changes" response; collision/invalid errors) and version activation/discard via the version service. `_handle_api_integrations` single reads accept `test_operation` through `_test_api_operation_for_assistant` (validates input, calls `RestExecutor.execute_operation`, returns `test_result`; read permission, no approval). No per-change approval fields; no accept-all.
- Enforce parent-scope resolution for `api_session` (integration id-or-name within calling tenant), structured validation errors the assistant can correct, and write confirmation through existing preview/approval and applied-marker mechanisms; no delete path exists.

**Done when:** dispatch handles create/update/list/get for both families in-tenant under the requesting user's permissions, including curation/upgrade save/activation sub-actions, and existing management-tool tests still pass.

### Task 4.3 — Seed new `cc____` rows and add assistant knowledge facts

- Verify `AssistantSeeder._ensure_management_tool_rows` provisions the two new families' tools under the per-tenant `cc` server with deterministic ids and that management-skill bindings include them; extend seeding code only if bindings are enumerated explicitly.
- Add API-integration usage facts to `backend/app/services/agents/assistant_knowledge.py` (create/import full catalogue incl. `spec_source_url`/`candidate_spec_source_url` and saved URL inheritance, slug edit rule before any version/tool exists, exposure toggling in place without a new version, upgrade saves a new non-active version only when changed, activation is the only cutover, rollback by activating an older version, bindings/grants preserved, sessions shared, `credential_config` API-key presets with UI-only credential values, `test_operation` read diagnostic, `activate_integration`/`deactivate_integration` lifecycle flags, preview-and-approve with no automatic activation, configured indicators, no deletion, stable tool naming `<slug>____<operation>`).

**Done when:** running the seeder idempotently creates the new cc rows per tenant with no duplicates on re-run, and knowledge search returns the new API-integration facts.

### Task 4.4 — Enforce preview/approval safeguards for toggling, upgrade save, and version activation

- Ensure operation toggles, upgrade saves and version activation/discard travel through the canonical preview + approval intervention as write actions; the preview must enumerate the operation changes, new-version summary (or "No changes") and, for activation, the version being activated, exposed counts and preserved bindings/sessions note.
- Reject/omit automatic activation, background apply and any accept-all or per-change approval shortcuts; an invalid spec, unchanged save or view-only edit returns structured errors.
- Ensure the applied-marker/idempotency path covers version save and activation so a retried confirmed write does not create duplicate versions or re-activate twice.
- Add dispatch/registry guard tests for these constraints (also listed in Phase 5).

**Done when:** no conversational curation/save/activation executes without preview/approval, there is no auto-activation path, and retries are idempotent.

## Phase 5 — Backend Tests

### Task 5.1 — Schema and migration tests

- Verify new tables/columns/enums (`ApiIntegrationVersion` snapshot/status/base_url/`source_url` (migration `57c25f6b3639`)/traceability fields, `ApiIntegrationProfile.active_version_id`, version-scoped `ApiOperation` with simplified sync status), `kind` default for existing servers, optional unique `api_operation_id`, unique `(version, operation_key)` and `version_number` per profile, session name per server, and reversible migration.
- Add negative constraint tests (duplicate operation key in a version, duplicate version number, cross-profile FK behaviour) against the real test database; confirm `alembic upgrade head` in fixtures.
- Implemented in `backend/tests/db/test_api_integration_migration.py` and `backend/tests/services/test_api_integration_models.py` (shared builders in `backend/tests/services/_api_integration_helpers.py`).

**Done when:** tests pass against the migrated test database and prove data-model constraints take effect.

### Task 5.2 — OpenAPI importer/validator unit tests

- Cover JSON and YAML parsing, OpenAPI 3.x version acceptance/rejection (including Swagger 2.0), malformed spec errors, credential-bearing server URL handling, `base_url` snapshot extraction, `spec_title`/`spec_version` snapshot semantics (`info.version` with OpenAPI protocol fallback, missing-title warning), parameter locations (path/query/header/cookie) and request-body schema conversion including the `x-parthenon-routing` extension, full-catalogue extraction (unexposed operations included), stable operation-key derivation, tool-name de-duplication and slug collision handling, warnings/valid_with_warnings.
- Also cover `spec_source` URL validation (absolute http/https, no embedded credentials), format detection, fetch success, redirect rejection and HTTP error mapping.
- Implemented in `backend/tests/unit/test_api_integration_importer.py` and `backend/tests/unit/test_api_integration_spec_source.py`.

**Done when:** importer and spec-source tests cover success, warning and failure paths with structured error assertions and prove invalid input is rejected without producing a persistable version.

### Task 5.3 — Curator/projector and in-place curation tests

- Cover version catalogue persistence (full, unexposed by default, copied curation on upgrade), in-place enable/disable and description edits updating the version without creating a new version, active-version immediate projection/unprojection with preserved grants/skill bindings, draft/inactive version curation-only edits, re-enable restoration, stable tool row reuse/repoint across versions, activation/deactivation/rollback projection, base_url display mirror update, delete cleanup and slug reuse.
- Implemented in `backend/tests/services/test_api_integration_projector.py` and `backend/tests/services/test_api_integration_exposure.py`.

**Done when:** lifecycle and curation transitions are tested asynchronously against the test DB, including grants/bindings persistence and stable tool ids.

### Task 5.4 — Version service creation, comparison, and copy-forward tests

- Cover initial version 1 creation, candidate comparison against active version (falling back to the latest version when none active) by stable identity (operationId path change = modified; method/path change without operationId or renamed operationId = added + removed/new tool name; unchanged excluded from list), concise changed-operations labels/counts, save creates non-active draft version only when changed, no-change returns "No changes" and creates nothing, invalid spec creates no version and leaves active untouched, copy-forward of exposure and curated descriptions, added operations unexposed, modified descriptions preserved unless edited in candidate curation, saved `source_url` resolution/inheritance, effective description summary fallback (`test_effective_description_falls_back_to_summary`), next monotonic version numbering, `base_version_id` and `change_summary` recording.
- Implemented in `backend/tests/services/test_api_integration_versions.py`.

**Done when:** all version-creation/comparison/no-change/invalid/copy-forward cases are tested, including transaction rollback on failure.

### Task 5.5 — Activation, decline, rollback, traceability, base URL, and collision tests

- Cover explicit activation demoting the previous active version and promoting the target, declining activation leaving the new draft version saved while the current active version keeps serving, rollback by activating an older version with tool visibility restored and bindings/grants/sessions unchanged, creator/activator timestamps, active-version base_url authoritative for projection mirror, tenant-wide tool-name collision blocking save and activation with actionable error (no overwrite), view-only inactive version edits rejected.
- Implemented in `backend/tests/services/test_api_integration_versions.py`, `backend/tests/services/test_api_integration_projector.py` and `backend/tests/services/test_api_integration_exposure.py`.

**Done when:** activation/decline/rollback/collision/audit cases are tested and prove only explicit activation changes live tools.

### Task 5.6 — REST executor and dispatch branch tests

- Test request building from the active version's operation mapping (`input_schema["x-parthenon-routing"]`: method, path parameter substitution, query/header/cookie/body mapping) and active-version `base_url` authority when the tool-server mirror differs; all four auth modes (including an `api_key` session with `credential_config` `as_bearer: true`, which sends `Authorization: Bearer <api_key>` honoring optional `prefix` instead of a literal carrier/header name, and an `api_key` session with `value_template` rendering a custom header key and value); integration-level session resolution (role-bound and default/sole fallback) unaffected by version switches; call-time decryption with mocked vault/HTTP; response/error mapping; no credential leak in results/errors/log capture.
- Test `RestExecutor.execute_operation` for the operation-test workflow: a draft/unexposed operation executes against its own version's `base_url` snapshot using shared sessions, and an operation from another version is rejected (version mismatch).
- Test internal proxy dispatch selects MCP engine for `kind=mcp` and REST executor for `kind=api`, preserves validation and tenant scoping, and rejects inactive/draft/disabled/absent tools.
- Implemented in `backend/tests/services/test_api_integration_rest_executor.py` and `backend/tests/api/v1/internal/test_mcp_proxy_api_dispatch.py`.

**Done when:** tests verify both branches, active-version base URL precedence, and secret boundary; existing MCP proxy tests remain green.

### Task 5.7 — API route, permission, and tenant isolation tests

- Cover integration CRUD, initial import → version 1 (full catalogue persisted incl. unexposed), initial import fetching from `source_url`, invalid initial import, version list/compare/save/detail/operations update/operations test/activate/discard, no-change response, saved `source_url` saved and reused for upgrade, `POST /api-integrations/spec-fetch` endpoint, invalid version upload, view-only update rejection, collision errors, session CRUD (sessions shared across versions, omission-preserve, configured-only responses), integration activate/deactivate, permission 403s for `read`/`manage`, duplicate/reserved slug errors, delete failure→reuse slug, and cross-tenant 404/isolation for integrations/versions/operations/imports. The operation-test route case proves a version operation can be tried without activating it.
- Implemented in `backend/tests/api/v1/test_api_integrations_routes.py`.

**Done when:** route tests cover all endpoints and every mutation is tenant-scoped.

### Task 5.8 — Assistant parity and seeder tests

- Verify new families register expected cc tool names, parity metadata and preview/approval write behaviour, curation/upgrade-save/version-activation sub-actions, URL import and upgrade source URL (`spec_source_url`/`candidate_spec_source_url` + `SpecFetchError`), update-time spec import/slug update/lifecycle flags, `get_api_integration.test_operation` success and validation error, structured validation/conflict/no-change errors, no delete verb, no automatic activation, credentials not writable/echoed (`credential_config` presets documented), tenant/permission scoping, and seeder idempotency (including cc rows and skill bindings).
- Implemented in `backend/tests/unit/test_api_integration_management_parity.py`, `backend/tests/services/test_assistant_seeder_api_integrations.py`, `backend/tests/unit/test_assistant_knowledge_api_integrations.py`, with updated expectations in `backend/tests/unit/test_management_mcp_tools.py`, `backend/tests/unit/test_management_tool_permission_parity.py` and `backend/tests/unit/test_resource_type_manifest.py` / `backend/tests/integration/test_namespace_permission_evaluation.py`.

**Done when:** parity and seeder suites pass and assert the secret/echo and no-auto-activation boundaries.

### Task 5.9 — Shared catalogue, skill dispatch, and Communication Hub exposure tests

- Verify projected tools appear in `GET /mcp/tools` with owner kind/status, can be bound to skills and granted via `ToolPermission`, resolve through `SkillsDispatchRouter` lazy descriptors, and are listed/callable by the Communication Hub MCP catalog/bridge path (`tools/list`, dispatch → internal proxy); operations disabled/absent in the active version are not listed or callable while rows/grants/bindings remain preserved and re-enable or rollback restores them.
- Confirm MCP Hub server endpoints exclude `kind=api` rows.
- Implemented in `backend/tests/api/v1/test_api_integration_shared_catalogue.py`, `backend/tests/api/v1/internal/test_api_integration_skill_dispatch.py` and `backend/tests/communication_hub/test_api_integration_tool_exposure.py`.

**Done when:** shared-path regression tests pass and CH remains transport-only with no credential access.

## Phase 6 — Frontend Module

### Task 6.1 — Update frontend resource-type manifest and shared types

- Add `integration::api_integration` (actions `read`, `manage`) to `RESOURCE_TYPE_MANIFEST` and the `integrations` group in `frontend/src/constants/resourceTypes.ts`.
- Extend `frontend/src/types/index.ts`: `McpServerStatus` add `draft`; `McpServer` add `kind`; `McpTool` add owner `server_kind`/`server_status`/availability metadata; add version types (`ApiIntegrationVersion`, `ApiVersionStatus`, version summary/traceability/change summary), version-scoped operation catalogue types (effective description, exposure, sync status pending/active/inactive, availability/editable), compare/save result types, session subset and curation types.
- Mirror backend naming exactly; keep existing types compatible.

**Done when:** TypeScript typecheck passes and the frontend mirror matches backend manifest; existing manifest mirror test updated.

### Task 6.2 — Add API integration/version hooks and i18n keys

- Create `frontend/src/hooks/useApiIntegrations.ts` (new) with list/detail/operations/sessions queries and create/update/delete/initial-import/lifecycle/session mutations plus version operations: version list/detail query, compare candidate mutation, save upgrade version mutation, update version operations mutation (in-place curation/exposure, plus single-toggle convenience mutation), activate version mutation, discard draft version mutation, `useFetchSpecFromUrl` (`POST /api-integrations/spec-fetch` → `ApiSpecFetchResult`), with `sourceUrl` support on import/compare/save sending `source_url`. Use `apiClient`, TanStack Query keys `['api-integrations', ...]`, and invalidation of list/detail/versions/operations/sessions plus shared `['mcp','tools']`/servers keys after curation/activation/rollback/delete.
- Add `apiIntegrations.*` translation block (including catalogue filters, exposure notices, version list/statuses, spec source URL labels (`apiIntegrations.specSource.*`), upgrade source/compare/changed list/save/no-change/activation prompt, help dialog content, errors) and `nav.apiIntegrations` to `frontend/src/i18n/locales/en.json`; no hardcoded strings.

**Done when:** hooks compile and mutations invalidate dependent queries; i18n keys cover every new visible string.

### Task 6.3 — Add routes and Integrations navigation entry

- Add protected routes in `frontend/src/app/AppRouter.tsx`: `/api-integrations`, `/api-integrations/new`, `/api-integrations/:integrationId/edit`, `/api-integrations/:integrationId/upgrade` (concise upgrade screen).
- Add **API Integrations** nav child (`nav.apiIntegrations`) under the `integrations` group in `frontend/src/app/AppShell.tsx`, keeping MCP Hub separate and existing nav order otherwise unchanged.
- Update AppShell test nav-key expectations if required by existing assertions.

**Done when:** routes and sidebar entry render and route to the new pages; existing AppShell tests pass.

### Task 6.4 — Build API Integrations list page, version indicator, and delete dialog

Create `frontend/src/pages/api-integrations/ApiIntegrationsListPage.tsx` (new):

- Summary header (counts of integrations/active/draft), table with Name, Status chip, active version indicator (e.g. "Version 2 active" / "Draft · no active version"), Sessions count, Exposed tools (catalogue count), Last updated, row actions: Open/Edit, **Operations & versions**, **Upgrade specification**, Manage Sessions, Delete.
- Create/edit navigation to wizard, catalogue/upgrade navigation; delete confirmation dialog showing impact (exposed tools/sessions removal, slug reuse) with the dialog error-handling standard (`PermissionDeniedAlert` first, error cleared on open/close).
- Refresh list immediately after delete/return from catalogue or upgrade (query invalidation).
- Styled with MUI consistent with MCP Hub pages.

**Done when:** list renders from the hook with active-version indicator, empty/loading/error states work, actions navigate correctly, and delete refreshes counts without page reload; explanatory subtitle/hint/empty copy lives behind the page-title `HelpPopover`.

### Task 6.5 — Build wizard shell, stage persistence, and basic-info step

Create `frontend/src/pages/api-integrations/ApiIntegrationWizard.tsx` (new):

- Shared wizard container with prototype stepper (Basic info, Import specification, Select operations, Configure sessions, Review & finish), step reachability derived from persisted backend state for existing integrations and local validation for new ones; back/forward preserves entered work.
- Create draft on leaving basic info / first save; re-open draft or active integration pre-populates all steps, operating on the current editable version; active integrations support "Save Changes" updating the current version in place without creating a version.
- Basic-info step: name, slug (auto-suggest until touched), description, slug preview (`<slug>____<operation>`), client-side validation matching backend rules (pattern, reserved slugs, duplicate), inline server errors.
- All text via `t()`; page/dialog error handling standard. Header/basic-info/review explanatory copy (subtitle, slug/description hints, clickHint/edit-active/draft notes) lives behind `HelpPopover` icons rather than inline.

**Done when:** stage 1 saves/updates the integration and navigating steps preserves state; invalid fields show inline errors; moved help copy opens only on demand.

### Task 6.6 — Update wizard spec-import step to read-only snapshot with Upgrade entry and curation step to version catalogue

- Spec-import step: for a new integration, import an initial OpenAPI JSON/YAML document (creates version 1 draft with full catalogue), with a "Specification URL" field + "Load from URL" button (`useFetchSpecFromUrl`, passes `source_url`), display spec metadata/warnings, clear structured validation errors on rejection. For an existing integration with a version, show the current version's specification as a **read-only snapshot** (version number/status, spec title/version, base URL, saved `source_url`, operation count) with an "Upgrade specification →" action navigating to the upgrade screen — no direct overwrite.
- Operations curation step: show the **entire persisted catalogue of the editable version** (exposed and not exposed) with All/Exposed/Not exposed filter, search, method/path badges, exposed/hidden distinction, schema preview, description editing only for exposed rows, effective-description feedback (falling back to summary when API description is absent), exposed count. Curations save in place to the version (never create a version); draft version messaging (no tools live until activation).
- Row simplification & performance: `OperationCurationRow` hides description editing unless the operation is exposed, renders method/URL prominently with subtle summary and tool name only for exposed operations; long explanatory prose (`specDescriptionLabel`/`descFromSpec`/`descMissing`) and the `descriptionHint` prop move to help, leaving only the live effective description when curated; memoized row keeps the description text in local row state while typing and commits to the parent catalogue on blur, with memoized/`useCallback` handlers in `OperationsCurationStep`/`UpgradeOperationsEditor` so keystrokes do not re-render the whole list.
- Persist curation via the version operations mutation when advancing (Next) — no duplicate "Save curation" button; do not drop selection/descriptions when navigating back.
- Give the wizard page container bottom padding so action buttons stay clear of the fixed Control Center assistant FAB.
- Keep moved help copy (step subtitles, URL/saved-URL hints, infoNote, active/draft notices, description guidance) behind `HelpPopover` triggers; operation rows keep only the live effective-description helper when curated (no `descriptionHint`/long spec/missing prose).

**Done when:** invalid specs show actionable errors without losing work, the edit wizard never replaces the specification, the full catalogue is visible/filterable, and curation persists in place.

### Task 6.7 — Build sessions manager and sessions wizard step

Create `frontend/src/pages/api-integrations/ApiSessionsPanel.tsx` and `ApiSessionFormDialog` (new; used in wizard step and from list page):

- List sessions with name, auth method, default indicator, active flag, configured/not-configured credential indicator, actions (edit, set default, toggle active, delete); counts update after changes.
- Add/edit dialog supporting only `api_key` (`How the key is sent` preset selector: `bearer` default → `credential_config = {in:'header', name:'Authorization', as_bearer:true}`, `x_api_key` → `{in:'header', name:'X-API-Key'}`, `query` → `{in:'query', name:'<query_param_name>'}` with editable name, `advanced` → custom header name + header value template using `{api_key}`, rejecting templates without the placeholder; reads existing `credential_config` back into the matching preset), `bearer_token`, `basic_auth`, `none`; default designation; rotation updates same session; secret fields blank mean preserve stored value; never echoes credentials; dialog error handling standard. Default the authentication method to `bearer_token` (options ordered bearer-first) and add a `HelpPopover` next to the auth method select explaining the methods and API-key presets (e.g. Resend Bearer default). Note sessions are integration-level and shared across versions.
- Removing default session requires/prompts another default when sessions remain; single session treated as default.
- Move sessions panel/dialog explanatory copy (`subtitle`, shared/secrets notes, autoDefault/selectDefault, `emptyHelp`, formNote/apiKey/bearer/basic/none/default hints, and all four API-key preset hints) into `HelpPopover` triggers (empty text "No sessions yet."); keep only short labels, placeholders, validation errors and blocking warnings inline.

**Done when:** sessions can be created/edited/removed in wizard and standalone manager with indicators reflected and no secret ever rendered; moved guidance is reachable only via help popovers.

### Task 6.8 — Build review/finish step with version-1 activation and edit-in-place flows

Review & finish step showing summary (basic info, slug/tool naming preview, full catalogue counts and exposed operations with effective descriptions, sessions/default, warnings such as missing description/credentials); actions Save as Draft, Activate Integration (activates the version with confirmation showing exposed count and preserved bindings note; shows structured prerequisite errors and stays draft on failure), Save Changes for active edit (updates the current active version in place, never creates a version), plus deactivate/reactivate from list or wizard.

**Done when:** activation succeeds only when prerequisites pass and errors are shown inline; edit-in-place never creates a version; deactivate/reactivate updates status and tool visibility messaging.

### Task 6.9 — Build operation catalogue and versions dialog with filters, in-place toggling, version list, and rollback actions

Create `frontend/src/pages/api-integrations/ApiOperationCatalogueDialog.tsx` (new):

- Dialog opened from list page presenting the selected version's full catalogue with counts (in version/exposed/hidden/filtered), All/Exposed/Not exposed segmented filter, search by summary/path/operationId/method/description.
- Per-operation row: prominent method chip + bold monospace URL, subtle summary, tool name (shown only for exposed operations), exposed/hidden chip, skill-binding count where available, `OperationSchemaPreview` ("View schema") on every row, exposure switch calling the in-place version operations mutation with immediate result notice, and a "Test tool" play button opening `ApiOperationTestDialog` (calls `useTestApiOperation`, lists active sessions from `/api-integrations/{id}/sessions` with the default/sole one preselected, typed/raw JSON input with form↔raw JSON sync, embedded schema preview, hidden title/tool name when unexposed, and a dedicated `Test result` dialog opened on completion showing a success Alert + read-only JSON or a failure Alert with the error message; HTTP/API exceptions also surface there while the standard `PermissionDeniedAlert` stays in the test dialog; no inline result block). The redundant availability text label is removed from catalogue rows (status chip remains). Active/latest-draft versions are editable; non-active inactive versions show a view-only banner with an "Activate version N" action and disabled switches. The shared MCP Hub `TestMcpToolDialog` is made API-aware (API session endpoint/label, no passthrough), syncs form↔raw JSON, adds a "View schema" toggle for MCP/projected tools and uses the same dedicated `Test result` dialog for success/failure/invalid JSON (inline result block removed); `DynamicSchemaForm` keeps untyped/union/`anyOf`/`oneOf`/`allOf` properties as required JSON fields and supports `integer` as number.
- **Versions table**: ordered versions with status chip, exposed/total operations, creator/created-at, activator/activated-at, "View" action to switch the viewed version and "Activate" action opening the activation confirmation (rollback by activating an older version). Help icon opens the version help dialog.
- "Upgrade specification" action navigates to the upgrade screen; Done closes.
- All labels via `t()`, dialog error handling standard, counts refreshed via invalidation.

**Done when:** toggling updates exposed counts/availability immediately for editable versions, view-only versions cannot be edited, version list shows traceability and supports viewing/activating, and the dialog UI is limited to catalogue/versions actions; title subtitle is shortened ("Version N · status"), the active info Alert is removed, the draft Alert is title-only with its body moved to `VersionHelpDialog` (`draftTitle`/`draftBody`), and the title help icon opens the help dialog.

### Task 6.10 — Build concise upgrade screen with source upload/compare, changed-operations list, and normal operation controls

Create `frontend/src/pages/api-integrations/ApiSpecUpgradePage.tsx` (new):

- Source panel: current active version metadata (title/version/base URL/active version number/saved `source_url`), paste/upload candidate OpenAPI JSON/YAML, "Specification URL" field + "Load from URL" button (preselects the active version's saved `source_url` and passes `source_url` through), Compare & continue action; invalid/unsupported spec shows "Specification rejected — the current version is unchanged" and no candidate state; source subtitle/URL/saved-URL/source hint behind a `HelpPopover`.
- Changed-operations list: concise counts (added/removed/modified) and rows for changed operations only (no unchanged); label each row with the changed facts (e.g. path/schema/description); help (?) button opens the version help dialog for "what changed means".
- Zero-change compare: when compare returns zero changed operations (`normalizeChanges(result).total === 0`), stay on the source step, show `No changes — no new version was created`, and do not enter the operations-for-version-N editor or call save.
- Normal operation controls for the candidate version: same All/Exposed/Not exposed filter/search/bulk show-hide and per-operation switch + description editor (hidden on unexposed rows)/schema view as normal curation; summary falls back as description when API description is absent; description editing uses the memoized row with local draft state and blur commit (no full-list re-render per keystroke); added operations default unexposed; carried-forward descriptions shown; no per-operation approval controls.
- Save Upgrade: calls save-version mutation (inheriting saved `source_url` unless a new URL is supplied); if nothing changed show "No changes — no new version was created" and keep active version untouched; on created version open the activation prompt (Activate version N? / Not now); collision/invalid errors displayed inline; Cancel/back to catalogue or list.
- All text via `t()`, page error handling standard, concise copy with explanations only in help dialog (`upgrade.source.help` popover carries source subtitle/URL/saved-URL/source hint; changed/operations subtitles removed; `footerHint` and operation `descHint` removed); page container bottom padding keeps action buttons clear of the fixed assistant FAB.

**Done when:** upgrade screen shows only changed operations plus normal controls, saving creates a non-active version only when changed, no-change/invalid/collision paths are clear, and the activation prompt follows save; moved copy is available only via help icons.

### Task 6.11 — Build version activation confirmation dialog and help dialogs

- `VersionActivationDialog` (new): opened after upgrade save (button "Activate" / "Not now") and from the versions table (button "Activate version" / "Cancel"). Shows integration name, target version/status, exposed/total operations, creator/created-at, warning when zero exposed operations, note that skill bindings/permission grants are preserved and sessions are shared/unchanged (placed behind a title `HelpPopover`); confirm calls activate-version mutation and refreshes list/versions/catalogue; declining keeps the current active version and closes.
- `VersionHelpDialog` (new): concise bullet help covering versions-as-snapshots, in-place curation, draft versions not live (`draftTitle`/`draftBody`), versions created only when changed, activation as the only cutover, one active version, rollback by activating an older version, shared sessions, preserved bindings/grants, and what "changed" means. Opened from help (?) buttons on catalogue and upgrade screens; no inline explanatory essays elsewhere.
- All text via `t()`; dialogs use the standard dialog error-handling pattern.

**Done when:** activation always requires explicit confirmation (Activate/Not now or Activate/Cancel), help content is available only via the help icon/dialog, and no automatic activation occurs.

## Phase 7 — Skill Tool Picker Optimisation

### Task 7.1 — Add tool-catalogue owner and active-version availability metadata to the picker data model

- Extend `McpTool` type/hook usage to consume owner `server_kind`, `server_status` and active-version availability from `GET /mcp/tools`, and derive owner groups with display name, slug, kind (`mcp | api | system` style) and active state; include inactive API/MCP owner metadata from integrations/servers hooks so owner state can be shown in filters.
- Ensure bound-but-unbrowsable tools (e.g. locked cc tools, API operations disabled/absent in the active version but still bound to a skill) remain resolvable as unavailable read-only entries.

**Done when:** picker data includes owner display name, kind, active state and availability for every catalogue tool and bound reference, reflecting the active version.

### Task 7.2 — Build optimised tool picker component and pure model helpers

Create `frontend/src/components/agents/skillToolPickerModel.ts` (new, pure helpers: `buildToolPickerGroups`, `filterToolPickerGroups`, `paginateToolPickerRows`, `toggleGroupSelection`) and `frontend/src/components/agents/SkillToolPickerDialog.tsx` (new component):

- Search across tool name and description; owner filter by display name with chips/clear; selection count in toolbar/footer; grouping per owner with kind badge, active/inactive badge, per-group selected-of-total and Select all/Clear actions; description reveal button only when description exists, toggling description without changing selection.
- Stable paging of filtered flat rows (fixed page size, group headers per page/continued) or virtualisation for large catalogues; memoised filtering; no layout shift when expanding descriptions.
- Preserve read-only/selected locked cc entries as always-visible checked-disabled entries with existing explanation.
- Put the dialog subtitle, descriptions hint, generate-after-select hint, referenced-cc read-only note and no-match hint in the title `HelpPopover` rather than inline Alerts/captions.

**Done when:** component renders all required behaviours and helper functions are unit-testable independently.

### Task 7.3 — Integrate picker into Skill Editor preserving locked cc behaviour

- Replace the inline tool-selector dialog in `frontend/src/components/agents/SkillEditor.tsx` with `SkillToolPickerDialog`, keeping `pendingToolIds`, confirm/cancel semantics, generate-after-select flow, `lockedToolEntries` handling and `selectedToolIds` sync.
- Keep desktop/mobile layout consistent with prototype; remove dead filter state/handlers only when replaced.
- Move Skill Editor basic-info (`nameHint`/`workflowHint` via `basicInfoHelpTitle`) and generated-tool-reference hint copy behind `HelpPopover` icons instead of inline hints.

**Done when:** existing SkillEditor tests pass (after expected updates), selection only changes on explicit toggle/confirm, and locked cc tools remain pinned read-only.

### Task 7.4 — Add picker i18n keys and large-catalogue paging

- Add all picker strings (`skills.editor.picker.*`: search placeholder, filter label, clear filters, selected count, active/inactive/unavailable, select all/clear, show/hide description, empty state, paging controls) to `en.json`.
- Confirm paging handles large catalogues without losing selection; reset pagination appropriately on filter change while preserving group context.

**Done when:** no hardcoded strings in the picker and a large mocked catalogue renders paginated boundaries with correct selection counts.

### Task 7.5 — Reflect active-version availability and preserve unavailable bound tools in the picker

- Show availability derived from integration status, the **active version's** operation exposure and presence: operations disabled/absent in the active version do not appear as selectable catalogue options, while existing bound references remain visible checked-disabled/unavailable so bindings are never lost.
- Ensure descriptions and counts reflect the active version's catalogue without exposing credentials or version-review internals; selecting an available API operation tool behaves identically to an MCP tool (binding payload unchanged).
- Verify after version activation/rollback the picker refreshes availability and keeps unavailable bindings visible.

**Done when:** disabled/absent operations cannot be newly selected but existing bindings remain visible and preserved; tests cover this state and refresh after activation.

## Phase 8 — Frontend Tests & E2E

### Task 8.1 — List page tests and manifest/nav test updates

- Add `frontend/src/__tests__/ApiIntegrationsListPage.test.tsx` covering rendering/counts/status chips, active-version/draft indicators, empty state, catalogue/upgrade actions, delete confirmation (impact text, error display, refresh after delete), navigation actions, and page-title help popover reveal/close.
- Update `frontend/src/__tests__/ResourceTypeManifestMirror.test.ts` and `AppShell.test.tsx` expectations for the new resource type, nav item and upgrade route.
- Shared i18n lookup helper added at `frontend/src/__tests__/_i18nTestHelper.ts`.

**Done when:** new and updated tests pass.

### Task 8.2 — Wizard component tests

- Add `frontend/src/__tests__/ApiIntegrationWizard.test.tsx`: stage navigation/state preservation, basic validation errors, initial import error and full-catalogue display/filters, edit mode showing read-only specification snapshot with Upgrade entry (no overwrite), curation persistence to version operations (no new version), sessions step, review prerequisite gating, activation error display, edit-active save-in-place flow; help popovers reveal moved wizard/basic-info/spec-import/operations/review copy and close.

**Done when:** tests exercise all wizard stages and error paths with mocked API client.

### Task 8.3 — Sessions manager tests

- Add `frontend/src/__tests__/ApiSessionsPanel.test.tsx`: auth options exclude oauth2/passthrough, create/edit default/active, configured indicator without secret, omission preserves (empty field), delete default handling, dialog permission error display, session list unaffected by version context; sessions/form/preset help popovers opened before asserting moved copy and closed.

**Done when:** tests pass and assert no credential value rendered.

### Task 8.4 — Tool picker tests and Skill Editor test updates

- Add `frontend/src/__tests__/skillToolPickerModel.test.ts` and `SkillToolPickerDialog.test.tsx`: search name+description, owner display-name filter and clear, grouping with kind and active/inactive, selection count updates, description toggle does not toggle selection and is hidden when no description, bulk select/clear, paging for large catalogue, locked cc entries, unavailable/disabled bound references; update existing SkillEditor tests (`SkillEditor.fixes.test.tsx`, `SkillEditor.singleSurface.test.tsx`, `SkillEditor.toolHelp.test.tsx`) for the new dialog.

**Done when:** all picker tests and existing SkillEditor suites pass.

### Task 8.5 — Catalogue and versions UI tests

- Add/update `frontend/src/__tests__/ApiOperationCatalogueDialog.test.tsx`: full catalogue of selected version incl. hidden operations, All/Exposed/Not exposed filters and search, in-place exposure toggle invocation/count update, active vs draft availability messaging (draft Alert title-only), view-only inactive version banner and disabled switches, versions table rendering (status, counts, creator/activated traceability), View and Activate actions, upgrade navigation, help dialog open (incl. draft item).

**Done when:** tests cover all filter/toggle/version-list/view-only/rollback-entry behaviours with mocked hooks.

### Task 8.6 — Upgrade screen, activation prompt, and help dialog tests

- Add/update `frontend/src/__tests__/ApiSpecUpgradePage.test.tsx`: invalid candidate rejection with current untouched, changed-operations list only (no unchanged), changed fact labels/counts, candidate operation controls (added unexposed, filters/search/bulk, description editing), save creates version only when changed, "No changes" message path, collision/invalid errors, activation prompt content and Activate/Not now paths, decline leaves active version unchanged, version activation dialog content (zero-exposed warning, preserved bindings/sessions note behind help popover), help dialog content/toggle and concise-page check (no inline essays); source help popover reveals moved copy.

**Done when:** tests cover the complete upgrade/compare/save/activation-prompt flow and help dialog with mocked hooks.

### Task 8.7 — Playwright E2E tests including a real-backend upgrade/activate/rollback flow

- Update `e2e/tests/api-integrations.spec.ts` (mocked flows: list, create→initial import→curate→sessions→activate, catalogue in-place toggling with bindings preserved, upgrade compare changed list→save new version→Activate/Not now→versions list→rollback, invalid spec, no-change, edit active in place, delete, permission denial), `e2e/tests/skill-tool-picker.spec.ts` (search/filter/grouping/description toggle/bulk selection/unavailable bound tools, availability after activation), and `e2e/tests/api-integrations.real-backend.spec.ts` marked `test.describe('Real Backend Integration - api integrations')` performing real create→initial import→expose toggle→session→activate→upgrade save (new version)→activate→rollback→verify active version, base_url mirror and tool visibility (migration applied before running); shared stateful mock helpers in `e2e/tests/_apiIntegrationsMock.ts`. Real-backend auth uses `REAL_API_TOKEN` or fresh-tenant registration with fallback to the seeded dev account, and `spec_version` is asserted from `info.version`.

**Done when:** mocked and real-backend E2E tests pass locally (with `alembic upgrade head` noted as pre-test step).

## Phase 9 — Final Verification & Documentation

### Task 9.1 — Run full verification sweep (backend, frontend, migrations, syntax)

- Backend: apply `python -m alembic upgrade head`, run affected backend test suites (new + existing MCP, management, assistant, CH, resource manifest tests), run Python syntax/type checks used by the project.
- Frontend: run `npx vitest run --reporter=json --outputFile=vitest_results.json` (checking failures) and TypeScript build/type check.
- Confirm no regressions in MCP Hub, skill dispatch, Communication Hub paths; verify no credentials in logs/responses; verify curation never creates versions, upgrades never auto-activate, and draft/inactive versions expose no tools.

**Done when:** all targeted suites pass, migration state confirmed, and any regressions fixed.

### Task 9.2 — Final consistency review and developer handoff

- Re-verify `tech-spec.md` Code Reference Map paths/symbols against final code (update if anything moved/was renamed), including version service, projector, exposure, version routes and UI.
- Confirm `.change.yaml` scope flags remain accurate (`has_db_changes: true`, `has_operations_changes: true`, `has_deployment_changes: false`) and do **not** create `deployment.md` (operations doc is deferred to its own later task).
- Verify top-priority rules conformance notes (sole DB owner CC, no credentials to AR/CH, tenant isolation, resource manifest registration, no automatic activation) are reflected in the implementation.

**Done when:** reference map matches code, change metadata is accurate, and implementation is ready for tester agent.

## Completion Checklist

- [x] All Phase 1–4 backend tasks complete and code imports cleanly
- [x] Alembic migration applied and verified
- [x] Version snapshots, in-place curation, stable tool projection, activation/rollback implemented end to end
- [x] New backend and updated manifest/assistant tests passing
- [x] API Integrations list, catalogue/versions dialog, wizard, concise upgrade screen, activation/help dialogs, and sessions manager implemented with i18n
- [x] Skill tool picker optimisation complete with tests
- [x] Frontend unit tests passing and real-backend E2E passing
- [x] No regression in existing MCP Hub, skill dispatch, or Communication Hub tests
- [x] `tech-spec.md` code reference map verified against final code
- [x] Change scope flags accurate; deployment/operations docs not created by this plan
