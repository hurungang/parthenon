# Epic PRD: API-to-MCP Integration

## Epic Overview

Teams hold valuable capabilities behind ordinary REST APIs — ticketing, CRM, billing, internal services — and today the only way to let an agent use them is to stand up and register an MCP server. That is a real integration project for every API. This epic adds a new **API Integrations** module so an administrator can point Parthenon at a REST API specification, choose which operations to expose, describe them in business language, and attach the credentials needed to call them. Those operations then behave exactly like MCP tools from the agent's point of view: same tool naming convention (`<slug>____<operation>`), same tool registry, same permission grants, same skill binding, and same Control Center Assistant parity. No agent, skill, role, or runtime changes are needed — only which tools are visible to the agent. As the number of available tools grows, the skill tool picker is also improved so users can find and select the right tools quickly.

## Business Goals

- Let an administrator expose a REST API as agent-usable tools in minutes, without writing or hosting a custom MCP server.
- Agents, skills, roles, and permissions treat API-integration tools identically to MCP tools — zero change to agent behaviour or configuration.
- Give administrators precise control: expose only the chosen subset of API operations and supply or correct the tool description an agent relies on.
- Support multiple named credential sessions per API integration, matching the existing MCP session model, with credentials protected as tenant secrets.
- Make tool selection fast and unambiguous as tool catalogues grow, so a user can find the right tool in a long list without scanning an unfiltered list.
- Keep the full operation catalogue of every integration, so exposure can be widened or narrowed at any time without re-importing the specification.
- Keep integrations current safely: each upgraded specification is saved as a version, activated only with deliberate confirmation, and can be rolled back to an earlier version at any time.

## Users & Personas

- **Enterprise Administrator / Integration Owner** — creates the API integration, imports the specification, curates operations and descriptions, configures auth sessions, activates it; manages the lifecycle afterwards.
- **Skill / Agent Author** — selects API-integration tools alongside MCP tools when building a skill or configuring an agent; needs to identify the right tool quickly.
- **Agent / AI Automation** — consumes the exposed operations as ordinary tools; is unaware whether a tool comes from an MCP server or a REST API.
- **Control Center Assistant User** — manages API integrations conversationally at parity with the web forms.
- **Compliance / Security Reviewer** — relies on tenant isolation, protected secrets (never disclosed), and auditability of who can use which operations.

## User Stories

- As an **Integration Owner**, I want to create an API integration by giving it a slug and importing an OpenAPI 3.x specification, so that I can expose that API's operations to agents.
- As an **Integration Owner**, I want to select a subset of the imported operations and review each operation's schema, so that I only expose what is needed.
- As an **Integration Owner**, I want to supply or override the description of each exposed tool, so that the agent understands what the tool does even when the API's own documentation is poor.
- As an **Integration Owner**, I want to add multiple named sessions to an API integration, each with its own authentication method (API key, bearer token, basic auth, or no authentication for APIs that require none), and designate a default session, so that the integration works for different callers and environments.
- As an **Integration Owner**, I want to stage and confirm setup (create → import → curate operations → configure sessions → finish/activate), so that nothing is exposed to agents until I deliberately activate it.
- As an **Integration Owner**, I want to reopen an integration, edit its tool descriptions, add or change sessions, or upload a newer specification as a new version, so that the integration stays current.
- As an **Integration Owner**, I want the whole imported operation catalogue to be kept, so that I can enable or disable any operation later without uploading the specification again.
- As an **Integration Owner**, I want to upload a newer specification and see a short list of which operations changed, so that I can adjust exposure and descriptions before switching over.
- As an **Integration Owner**, I want each saved upgrade to become a version and to choose which version is active, so I can cut over safely and roll back.
- As a **Skill Author**, I want API-integration tools to appear in the same tool picker as MCP tools, so that I don't need to know the difference.
- As a **Skill Author**, I want to search, filter by integration/server, and see grouping, display names, descriptions, and active/inactive state, so that I can quickly identify the right tool.
- As the **Control Center Assistant**, I want to create, read and update API integrations and sessions through conversation at parity with the web forms (with preview and approval before writing), so that users can manage them without the forms.
- As a **Compliance Reviewer**, I want tenant isolation and secret protection enforced for API integrations exactly as for MCP servers, so that no credential value is ever disclosed and tenants never see each other's integrations.

## Acceptance Criteria

**Create / Read / Update / Delete (API Integration)**
- A user with permission can create a new API integration with a unique-per-tenant slug and an OpenAPI 3.x specification (JSON or YAML).
- After creation the integration appears in the API Integrations list with its slug, status (e.g. draft / active), operation count, and session count.
- A user can view the list of all API integrations they have access to, and open one to view its curated operations, tool descriptions, schemas, and sessions.
- A user can edit an integration's name/description, its curated operations and tool descriptions, and which operations are exposed; changes are saved and reflected immediately.
- After closing a create/edit/delete dialog, the parent list automatically refreshes to show updated data without requiring a page reload.
- Related counts (operations exposed, sessions configured) and the validity/availability of each operation's tool name update automatically after any change.
- A user can delete an API integration with a confirmation dialog; it is removed from the list and its counts update.
- A user can then create a new integration with the same slug as the deleted one (proves true deletion).
- Invalid specifications (unsupported version, malformed content) are rejected with a clear, actionable message.
- Duplicate slugs within a tenant are rejected with a clear message.
- Required fields and at least one exposed operation are enforced before activation.

**Staged Setup Wizard**
- Setup follows a staged flow: create → import specification → select operations & edit tool descriptions → configure sessions → finish (activate).
- Each stage preserves entered work when navigating back and forth; supplying a newer specification creates a new version and asks whether to activate it rather than silently changing what agents see.
- Tools only become visible to skills and agents after the integration is activated (finished). A draft integration exposes nothing.
- A draft integration can be reopened and completed later.

**Operation Curation & Descriptions**
- The user can import all operations and choose a subset to expose (by operation), with the exposed count clearly shown.
- The user can review each selected operation's schema.
- The user can supply a description where the API provides none, or override the API-provided description, and that description is what agents and the tool picker show.
- Exposed tools follow the same naming convention as MCP tools (`<slug>____<operation>`) and appear in the tool registry.

**Operation Catalogue Persistence & Toggling**
- Importing a specification stores the full operation catalogue, not only the exposed subset.
- Operations that are not exposed remain stored and visible in the integration's operation catalogue, clearly distinguishable from exposed ones.
- The full catalogue survives navigation away and reopening the integration.
- An administrator can enable (expose) or disable (un-expose) any operation at any time without uploading or reloading the specification; this updates the active version in place and does not create a new version.
- Toggling exposure takes effect immediately: for an active integration the corresponding tool becomes available to skills and agents when enabled, and unavailable when disabled.
- Disabling an operation preserves existing skill bindings and permission grants, so re-enabling restores the previous state rather than requiring reconfiguration.
- Toggling works for both draft and active integrations; the exposed-operation count updates immediately.

**API Integration Versions, Upgrade & Rollback**
- An API integration has versions; a version is a saved snapshot of the API definition (the imported OpenAPI specification) together with its operation catalogue and curation (which operations are enabled and their tool descriptions).
- At most one version is active at a time; initial setup produces version 1.
- Opening an integration shows the active version's operation catalogue; the version list is how the user inspects or activates another version.
- Enabling or disabling operations and editing tool descriptions on the active version update that version in place and do not create a new version; a new version is created only when an upgraded specification is saved and something actually changed.
- An administrator can upload a newer OpenAPI 3.x specification (JSON or YAML) for an existing integration.
- The system compares the new specification with the currently active version and shows a concise list of changed operations only: added, removed, or modified (for example path, schema, or API-provided description changed). Unchanged operations are not listed.
- The administrator adjusts the new version with the same operation controls used normally (enable/disable operations, edit or supply tool descriptions); there is no separate per-operation approval step.
- Saving creates a new version only if something actually changed; if nothing changed, no version is created and a simple "No changes" message is shown.
- An invalid or unsupported specification is rejected with a clear message, creates no version, and leaves the active version untouched.
- After saving an upgrade, the administrator is asked to confirm whether the new version should be activated; nothing changes for skills and agents until activation is confirmed.
- The administrator can decline: the new version is saved but not active, and the current active version continues unchanged.
- The administrator can view the integration's versions and choose which version to activate at any time, including an earlier version (rollback).
- The version list records who created and who activated each version and when, so upgrades and rollbacks are traceable.
- Activating a version makes its enabled operations available to skills and agents and hides operations not present or not enabled in it.
- Existing skill bindings and permission grants are preserved across version switches, so rollback never loses them.
- Authentication sessions belong to the integration and are shared across versions; switching versions never changes sessions or credentials.
- Administrator-authored tool descriptions are carried into a new version unless the administrator changes them.
- The upgrade screen shows only the changed-operations list and the normal operation controls; detailed explanations (versioning, rollback, what happens to bindings, what "changed" means) are available only on demand through a help icon that opens a help dialog.
- No specification upgrade is applied automatically or in the background, and no version is activated without the administrator's confirmation.

**Named Sessions & Authentication**
- A user can add multiple named sessions to one API integration, each with a distinct authentication method: API key, bearer token, basic auth, or no authentication (for APIs that require none).
- A user can designate one session as the default; when only one session exists it is treated as the default.
- Editing a session allows rotating credentials without creating a duplicate session; omitting a secret on update preserves the stored value.
- Credentials are stored as protected tenant secrets; no credential value or ciphertext is ever returned to the UI or assistant — only a configured / not-configured indicator.
- Removing a session or changing the default session updates the session count and default indicator immediately.
- The integration fails to activate with a clear message if required authentication details for a referenced session are missing.

**Agent Parity**
- API-integration tools are granted and permissioned exactly like MCP tools; role and skill permission rules apply unchanged.
- An agent can invoke an API-integration tool through the same path as an MCP tool, with no agent-side configuration change.
- A skill can bind API-integration tools alongside MCP tools; the same binding and on-demand loading rules apply.
- The Control Center Assistant sees API-integration tools with the same visibility as MCP tools.

**Tool Selection Dialog (Skill Editor)**
- The tool picker shows all available tools (MCP server tools, API-integration tools, and platform tools) with a single, consistent presentation.
- Users can search tools by tool name and description.
- Users can filter by server / API integration using its display name, and clear filters easily.
- Tools are grouped by their owning server / integration, with clear, human-readable display names.
- Active/inactive (or available/unavailable) state of each tool's owner is indicated.
- The current selection count is visible, and selecting or deselecting a tool updates it immediately.
- Revealing a tool's description never changes that tool's selection; tools without a description show no description affordance.
- The picker remains usable and scannable when there are many tools (e.g. paging of the list, stable layout).

**Conversational Management (Control Center Assistant)**
- The assistant can create, read and update API integrations and their sessions through conversation at parity with the web forms (full field set, credentials never echoed).
- Writes require the canonical preview-and-approval confirmation; rejection or timeout writes nothing.
- Deletion is never exposed through the assistant.
- Invalid input returns structured, actionable validation errors the assistant can correct on retry.
- Operation exposure toggling, specification upgrade and version activation follow the same parity rule: the assistant can propose them, and every write (including saving a new version or activating a version) requires the standard preview-and-approval confirmation — nothing is applied automatically and no version is activated without confirmation.
- Conversational management runs under the requesting user's permissions and tenant.

**Permissions, Isolation & Notifications**
- Access to the API Integrations module is gated by the dedicated permission `integration::api_integration`, with read and manage actions.
- A user granted `integration::api_integration` can see and use the API Integrations module; a user without it cannot, and the permission appears in the policy editor selectors.
- When multi-tenancy is enabled, integrations, slugs, operations, and sessions are tenant-owned; slug uniqueness, tool resolution and permission grants are enforced within the owning tenant only.
- API integrations, their tools, and sessions appear under the Integrations navigation group as a new top-level item, distinct from MCP Hub.
- Deactivating or removing an integration makes its tools unavailable to agents going forward.

## Out of Scope

- Swagger 2.0 or Postman collection import (OpenAPI 3.x JSON + YAML only).
- GraphQL APIs or non-REST protocol integration.
- Writing back to / modifying external API resources beyond calling the API (read/call only as defined by the operation).
- Exposing MCP servers as REST APIs (the reverse direction).
- Creating or hosting MCP servers on the user's behalf.
- Deleting API integrations through the Control Center Assistant.
- Changes to agent runtime behaviour, skill loading mechanics, or the MCP protocol.
- API-level rate limiting, caching, or retry policies beyond what the existing tool infrastructure already provides.
- Automatic migration of existing MCP servers into API integrations (MCP Hub stays focused on MCP servers).
- Automatic or scheduled specification upgrade.
- Automatic activation of a new version without administrator confirmation.
- A per-operation approval workflow for specification changes (removed by design — an upgrade is saved as a version and activated or rolled back as a whole).

## Dependencies & Constraints

- **Tenant isolation (critical)**: all integration, session and credential data is tenant-owned and resolved within the calling tenant; requests that cannot be attributed to a tenant are refused; no tenant can see or use another tenant's integrations.
- **Secret protection (critical)**: API credentials are tenant- and record-bound protected secrets; Control Center is the only holder of the protection key; API responses expose configured indicators only and preserve secrets when omitted on update.
- **Service segregation (critical)**: agents run only in Agent Runtime; only Control Center connects to the database; agents never receive sensitive data such as credentials or tokens.
- **Tool namespace convention**: exposed tools use the existing `<slug>____<operation>` namespace; slugs are unique per tenant and must not collide with reserved prefixes (e.g. `system`, `decision`, `cc`).
- **Reuse of existing MCP infrastructure**: tool registry, permission resolution, skill binding, and Control Center Assistant conventions are reused, not paralleled.
- **Control Center Assistant parity (critical)**: the resource family is creatable/readable/updatable conversationally, including operation exposure toggling, specification upgrade and version activation, with preview-and-approve writes and no deletion.
- **UI conventions**: all user-facing text is translatable; failures are surfaced clearly to the user in the dialog (including permission denials and validation errors) rather than failing silently.
- **Persisted operation catalogue**: exposed and unexposed operations, versions, imports, and sessions are tenant-owned and retained for the integration's lifetime until the integration is deleted.
- **External APIs**: target APIs must be reachable from the Control Center and must accept one of the supported authentication methods (API key, bearer token, basic auth, or no authentication).
- **Specification format and versioning**: only OpenAPI 3.x in JSON or YAML is supported; the imported specification is the user's responsibility to keep current. A newer specification is saved as a new version only when something actually changed, activated only after the administrator confirms, and can be rolled back to any earlier version; an invalid specification creates no version and leaves the active version untouched.
