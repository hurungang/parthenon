# Spec Delta: API-to-MCP Integration

## Affected Spec Areas

| Spec area | Impact |
|-----------|--------|
| `docs/master/product/features/` (new: `api-integrations.md`) | Primary. New product feature: REST APIs exposed as agent tools through a curated, activated integration. |
| `docs/master/product/features/mcp-hub.md` | Small delta: MCP Hub stays focused on real MCP servers; a pointer that REST APIs are handled by the API Integrations module. |
| `docs/master/product/features/skill-management.md` | Tool picker capabilities expanded: search, filter by server/integration, grouping, display names, active/inactive indication, selection counts; tools appearing or disappearing as exposure is toggled or a version is activated, without disturbing existing bindings. |
| `docs/master/product/features/control-center-assistant.md` | Integrations surface group gains the API Integrations resource family at full form parity. |
| `docs/master/product/features/secret-protection.md` | Secret coverage extends to API integration credentials. |
| `docs/master/product/features/foundation-platform.md` | Resource type manifest gains `integration::api_integration`. |
| `docs/master/product/README.md` | Feature index entry for API Integrations. |
| `docs/master/data-model/` | New business entities for integrations, versions, the persisted operation catalogue (exposed and unexposed), and sessions (delta only). |
| `docs/master/architecture/` | New module boundary within Integrations; reuse of the existing tool registry and permission path. |
| `docs/master/ux/` | New API Integrations module, staged setup wizard, operation catalogue with exposure toggling, version upgrade/activation/rollback with on-demand help dialogs, and updated skill tool picker. |
| `docs/master/qa/` | Test plan coverage for CRUD, wizard, catalogue toggling, version upgrade/activation/rollback, sessions, parity, and picker. |
| `docs/master/operations/` | Operational notes for API integration call-failure diagnosis and rejected specification uploads. |

## New Capabilities

- **API Integrations module** — a new top-level navigation item under Integrations, separate from MCP Hub, with its own permission resource type (`integration::api_integration`).
- **Create an API integration** — a slug plus an OpenAPI 3.x specification (JSON or YAML); slug unique per tenant.
- **Staged setup wizard** — create → import specification → select operations and edit tool descriptions → configure sessions → finish (activate). Tools are invisible to skills and agents until activation.
- **Operation curation** — select a subset of imported API operations and review each operation's schema.
- **Persisted operation catalogue & exposure toggling** — the full imported operation catalogue is stored, not only the exposed subset; an administrator can enable or disable any operation later without re-importing the specification, with immediate effect for an active integration and existing bindings/permissions preserved on disable.
- **API integration versioning, upgrade and rollback** — a version is a saved snapshot of the API definition with its operation catalogue and curation, with at most one active version and version 1 produced by initial setup; opening an integration shows the active version's catalogue and the version list is how another version is inspected or activated; curation edits (exposure toggles, tool descriptions) update the active version in place and never create a version; a newer OpenAPI 3.x specification is compared with the active version and shown as a concise list of changed operations only (added / removed / modified), curated using the normal operation controls, and saved as a new version only when something actually changed (no version on "no changes" or invalid specification); saving prompts the administrator to confirm activation, declining leaves the new version saved but inactive, and the administrator can activate any version later (rollback) with bindings and grants preserved and sessions shared across versions; the version list records who created and who activated each version and when.
- **Tool description authoring** — supply a description where the API provides none, or override the API-provided description; the authored description is what agents see.
- **API-integration sessions** — multiple named sessions per integration with distinct auth methods (API key, bearer token, basic auth, or no authentication for APIs that require none) and a default session, mirroring MCP sessions. Credentials are protected tenant secrets and never disclosed.
- **MCP-equivalent tools** — exposed operations register under the same tool namespace convention (`<slug>____<operation>`) and the same tool registry, permission grants, skill binding, and Control Center Assistant visibility as MCP tools.
- **Re-open and edit** — administrators can reopen a draft or active integration to edit operations/descriptions, toggle which operations are exposed, add or change sessions, upload a newer specification as a new version, or choose which version is active; nothing changes for agents until a version is activated.
- **On-demand help** — the version upgrade screen shows only the changed-operations list and the normal operation controls; detailed explanations (versioning, rollback, bindings, what "changed" means) appear only through a help icon that opens a help dialog.
- **Tool picker optimization** — search by tool name/description, filter by owning server or integration using its display name, grouping, clear display names, active/inactive indication, visible selection count, and a list that stays usable with many tools.
- **Conversational management** — the Control Center Assistant creates, reads and updates API integrations and sessions at parity with the web forms, with preview-and-approve writes and no deletion.
- **Tenant-scoped ownership** — integrations, exposed operations, sessions and their tools are tenant-owned; slugs, tool resolution and permission grants are enforced within the owning tenant only, and no credential is ever disclosed.

## Modified Capabilities

**Tool sources**
- *Before*: agent-usable tools come from registered MCP servers, platform system tools, decision tools, and the Control Center tool set.
- *After*: curated REST API operations are an additional tool source that behaves identically in the registry, permissions, skill binding, and assistant visibility.

**MCP Hub scope**
- *Before*: MCP Hub is the only place to connect an external system's capabilities as tools.
- *After*: MCP Hub remains for real MCP servers; REST APIs are handled by the separate API Integrations module. Existing MCP Hub behaviour is unchanged.

**Specification currency**
- *Before*: an integration's specification is a one-time import; keeping it current means supplying the whole document again, risking curated descriptions and live operation behaviour.
- *After*: a newer specification is saved as a new version when something changed, activated only after the administrator confirms, and any version can be activated later (rollback); sessions are shared across versions and bindings/grants survive switches.

**Skill tool picker**
- *Before*: the picker shows tool names only by default, with an info control per tool to reveal its description on demand.
- *After*: the picker additionally supports search, filtering by owning server/integration display name, grouping, clear display names, active/inactive indication, and selection counts — while keeping descriptions on demand and never toggling selection when a description is opened.

**Secret protection coverage**
- *Before*: protected tenant secrets cover MCP server/session credentials and other listed secret classes.
- *After*: API integration credentials (API keys, bearer tokens, basic-auth credentials) are included in the same protection guarantee, with configured/not-configured indicators only.

**Control Center Assistant scope**
- *Before*: the Integrations surface group covers MCP servers and sessions, agent clients, agent API keys, notification channels and recipient groups.
- *After*: the Integrations surface group also covers API integrations and their sessions at full form parity — including operation exposure toggling, specification upgrade and version activation, all assistant-capable under the same preview-and-approve rule (no auto-apply).

**Permission resource types**
- *Before*: `integration::*` covers the existing integration submodules.
- *After*: `integration::*` covers the existing integration submodules plus `integration::api_integration` (read, manage).

## Removed Capabilities

- None removed from the product surface.

**Not offered** (explicit exclusions; see `prd.md` Out of Scope):
- Swagger 2.0 and Postman import — only OpenAPI 3.x JSON and YAML are supported.
- Deletion of API integrations through the Control Center Assistant (consistent with the platform-wide no-deletion rule for assistant-driven changes).
- Automatic or scheduled specification upgrade; automatic activation of a new version; a per-operation approval workflow for specification changes (an upgrade is saved as a version and activated or rolled back as a whole).

## Spec Update Instructions

- `docs/master/product/features/`: create `api-integrations.md` describing overview, users, what it does (staged setup, curation, descriptions, sessions, activation), key concepts, acceptance criteria (full CRUD, wizard, sessions, parity, secrets), out of scope, dependencies, and multi-tenancy note; mirror the structure of `mcp-hub.md`; within it document (a) the persisted operation catalogue — the full imported operation list is kept, unexposed operations stay visible and stored, exposure can be toggled at any time without re-importing, toggling takes effect immediately, and disabling preserves existing bindings and permissions — and (b) versioning — a version is a snapshot of the API definition plus its operation catalogue and curation, one active version at a time, version 1 from initial setup, opening an integration showing the active version's catalogue with the version list for inspecting/activating others, curation edits updating the active version in place without creating a version, a newer OpenAPI 3.x specification compared with the active version and shown as changed operations only (added / removed / modified), curated with the normal operation controls, saved as a new version only when something changed ("No changes" otherwise), invalid specifications creating no version, activation confirmation after save with decline keeping the current version active, a version list supporting activation of any version including rollback and recording who created and who activated each version and when, bindings/grants preserved across switches, sessions shared across versions, and on-demand help dialogs for complex explanations.
- `docs/master/product/features/skill-management.md`: update the tool picker bullets to describe search, filter by server/integration display name, grouping, clear display names, active/inactive indication, and selection count, preserving the existing "descriptions on demand" rule; note that a tool's availability in the picker follows its integration's exposure and activation state, and that toggling exposure does not remove existing bindings.
- `docs/master/product/features/mcp-hub.md`: add one line stating REST APIs are exposed through the API Integrations module, not MCP Hub; no behavioural change to existing MCP Hub content.
- `docs/master/product/features/control-center-assistant.md`: add API integrations and their sessions to the Integrations surface group and note parity, preview-and-approve, and no deletion; state that operation exposure toggling, specification upgrade and version activation are assistant-capable under the same preview-and-approve rule (no auto-apply).
- `docs/master/product/features/secret-protection.md`: add API integration credentials to the covered secret classes.
- `docs/master/product/features/foundation-platform.md`: add `integration::api_integration` to the resource type manifest list and wildcard coverage.
- `docs/master/product/README.md`: add a Feature Index entry for API Integrations.
- `docs/master/data-model/`: add the integration, version, the persisted operation catalogue (exposed and unexposed operations), and API-session entities with relationships to tenant and tool registry; no storage types or constraints.
- `docs/master/architecture/`: show the API Integrations module within the Integrations boundary and its use of the existing tool registry and permission resolution path.
- `docs/master/ux/`: add the API Integrations list/detail, staged setup wizard, operation catalogue with per-operation exposure toggling, version upgrade (changed-operations list plus normal operation controls), activation confirmation prompt, version list with activation/rollback and who created/activated each version and when, on-demand help dialogs, session management, and updated tool picker flows to the single prototype.
- `docs/master/qa/`: add a feature/module test plan covering CRUD lifecycle, wizard staging/activation, catalogue persistence and exposure toggling (including bindings preserved on disable), versioning (new version only when changed, no version on no-change or invalid spec, curation edits not creating a version, changed-operations list, activation confirmation and decline, one active version, activation of any version/rollback, bindings and grants preserved across switches, sessions shared across versions, version list traceability of who created/activated and when, help dialogs), session auth methods and secret protection, agent/skill parity, assistant parity, and tool picker behaviour.
- `docs/master/operations/`: document failure modes for API integration calls (unreachable API, rejected credentials) and how to diagnose them; note rejected specification uploads and version activation as operational events.
- Keep `top_priority_rules` conformance explicit: tenant isolation, secret protection, service segregation, and agent access to non-sensitive data only.
