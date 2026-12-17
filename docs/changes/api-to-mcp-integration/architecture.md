# Architecture Changes: API-to-MCP Integration

Adds a new **API Integrations** module under Integrations. An administrator imports an OpenAPI 3.x specification, persists its **full operation catalogue**, exposes a chosen set of operations with agent-facing descriptions, configures named credential sessions, and activates the integration. Exposed operations are projected into the **existing tool registry** under the canonical `<slug>____<operation>` namespace, so agents, skills, permissions, lazy loading, Communication Hub MCP exposure, and the Control Center Assistant treat them exactly like MCP tools.

The integration is **versioned**. A version is a saved snapshot of the API definition (OpenAPI specification plus base URL/spec metadata), its operation catalogue, and its curation (enabled/disabled operations and tool descriptions). Initial setup produces **version 1**; at most one version is active. Enabling/disabling operations and editing descriptions update the active version **in place**; a new version is created only when an upgraded specification is saved and something actually changed. **Activation is the only cutover** — upgrades and version switches never affect agents until confirmed, and the version list supports rollback.

The three-service segregation is unchanged: Control Center is the only service that touches the database, decrypts credentials, or calls external systems; Agent Runtime only executes agents; Communication Hub only transports. No agent, skill, role, runtime, or MCP protocol change is introduced — only a new tool source and a new authoring surface.

---

## 1. Changed Components

| Component | Change |
|---|---|
| **Shared Tool Registry (Control Center)** | The existing MCP tool-server model becomes the single tool registry for two tool sources: native MCP servers and API integrations. A source-kind discriminator on the tool-server entity distinguishes them; exposed API operations materialise as the same tool rows, with the same per-tenant slug namespace, tenant stamping, permission grants, skill bindings, and active/inactive state. Tool rows are **stable per integration + operation identity across versions**; switching versions updates schemas/descriptions/active flags and preserves grants and bindings. Existing MCP Hub rows and behaviour are untouched. |
| **OpenAPI Importer (Control Center)** | Validates OpenAPI 3.x (JSON/YAML) and extracts the **full operation catalogue** for the new version. On upgrade, it compares the parsed specification with the **currently active version** by stable operation identity and returns a concise **changed-operations list** — added, removed, modified (path/parameters/request body/response schema/API-provided description) — for display only. Unchanged operations are not listed. Invalid/unsupported specifications create no version and leave the active version untouched. |
| **Version Manager & Activation (Control Center — new)** | Owns version snapshots, the version list, and the **active-version pointer**. Saves an initial version 1, saves an upgraded specification as a new **non-active** version only when something changed (otherwise reports "No changes" and creates nothing), and performs activation/rollback of any version. Activation is the only cutover; it records creator/created-at and activator/activated-at for traceability. No automatic or background upgrade and no activation without confirmation. |
| **Curator & Projector (Control Center)** | Owns each version's operation catalogue and curation. Enabling/disabling operations and editing descriptions update the version **in place** — no new version. On activation it projects the target version: repoints each stable tool row to that version's operation, updates descriptions and input schemas, marks the version's enabled operations active, deactivates tools absent or disabled in that version, and **preserves permission grants and skill bindings** across version switches and rollback. |
| **MCP Hub module scope** | MCP Hub stays focused on real MCP servers (live `tools/list` sync, JSON-RPC proxy, OAuth/passthrough sessions). It shares the registry, naming helpers, reserved-slug guard (`system`, `decision`, `cc`), and session/credential primitives with API Integrations but exposes no API-integration authoring screens. |
| **MCP Proxy & Dispatch (Control Center)** | The internal tool-proxy path keeps its single entry point and input validation, then selects the execution backend by the owning source's kind: the existing MCP JSON-RPC proxy for MCP servers, or the REST executor for API integrations. Session resolution, default-session selection, role/identity-bound sessions, credential decryption, tenant scoping, and result return are shared. Tool resolution considers only active/visible tool rows for the active version. |
| **Session & Credential model** | Named sessions belong to the **integration**, are shared across versions, and are not versioned. Supported auth methods are API key, bearer token, basic auth, and none, plus the existing default-session rule. API-integration sessions reuse the existing protected session-secret location (tenant- and record-bound envelope), decrypted only in Control Center at call time. Responses expose configured / not-configured indicators only; omission on update preserves the stored value. Switching versions never changes sessions or credentials. |
| **Permission & Skill resolution** | Unchanged in behaviour: tools resolve by the same canonical name, bind to skills the same way, are granted through the same role/permission path, and load lazily through the same skill-scoped dispatcher. A new resource type `integration::api_integration` (actions: `read`, `manage`) gates the module and is registered in both backend and frontend resource-type manifests so policy selectors and `integration::*` wildcards include it. |
| **Control Center Assistant** | The management toolset gains two resource families under the Integrations group: `api_integration` and its child `api_session`, exposed as `cc____` tools at parity with the web forms (full field set, create/read/update, preview-and-approve writes, no deletion). Operation toggling, upgrade save, and version activation follow the same parity rule: the assistant can propose them, and every write (including saving a version or activating one) requires the standard preview and approval confirmation — nothing is applied automatically and no version is activated without confirmation. Credentials are never echoed and are not writable conversationally. |
| **Control Center internal API surface** | Adds the API Integrations authoring/management capabilities gated by `integration::api_integration`: integration CRUD, specification import, operation curation and exposure toggle, session management, activation; plus **version capabilities** — list versions, upload/compare a newer specification, save a new version, update a version's operations/descriptions, activate a version (including rollback). All are tenant-resolved and tenant-scoped. |
| **Frontend** | Adds an **API Integrations** navigation item under the Integrations group, separate from MCP Hub: list/detail, staged setup wizard (create → import specification → select operations & edit descriptions → configure sessions → finish/activate), session management, and a catalogue view with enable/disable toggles for every stored operation. Adds a concise **upgrade screen** (changed-operations list plus the normal operation controls), a **version list** with activation/rollback, and help icon/dialogs for versioning, rollback, binding preservation, and what "changed" means — no inline explanatory essays. The Skill Editor tool picker is upgraded to search, filter by owning server/integration display name, group by owner, show human-readable names and active/inactive state, show selection count, and keep descriptions on demand without toggling selection. |
| **Agent Runtime** | No functional change. It loads and calls API-integration tools through the same lazy skill path and the same tool-name convention; it receives no credential and is unaware of the tool's source kind, versions, activation, or rollback. |
| **Communication Hub** | No routing change. Tool dispatch continues over the signed internal path to Control Center, and the MCP protocol server exposes active/visible API-integration tools from the shared registry exactly as it exposes MCP tools. |

---

## 2. New Components

```mermaid
flowchart TB
    ADMIN["Administrator"]

    subgraph UI["Web UI"]
        WIZ["API Integrations module<br/>catalogue · toggles · upgrade · versions"]
        PICK["Skill tool picker<br/>search · filter · grouping"]
    end

    subgraph CC["Control Center — sole database owner"]
        REG["API Integration Registry<br/>draft / active lifecycle · version list"]
        IMP["OpenAPI Importer<br/>validate · extract catalogue · compare to active"]
        VMGR["Version Manager &amp; Activation<br/>snapshots · active pointer · rollback · traceability"]
        PROJ["Curator &amp; Projector<br/>version catalogue · in-place curation · activation projection"]
        REST["REST Executor<br/>build request · call · map result"]
        SHARED["Shared Tool Registry<br/>servers · sessions · tools · grants"]
        VAULT["Credential Vault<br/>tenant+record envelopes"]
        ASST["Assistant Management Tools<br/>cc____ api_integration · api_session"]
        DB[(Platform DB)]
    end

    subgraph CH["Communication Hub"]
        ROUTE["Tool routing · MCP server"]
    end

    AR["Agent Runtime<br/>agent · skill tool call"]
    EXT["External REST APIs"]

    ADMIN --> WIZ
    WIZ --> REG
    WIZ -->|"OpenAPI 3.x JSON / YAML"| IMP
    IMP -->|"validated spec · changed-operations list"| VMGR
    WIZ -->|"save version · activate / rollback"| VMGR
    VMGR -->|"active version snapshot"| PROJ
    WIZ -->|"curation · exposure toggle"| PROJ
    PROJ -->|"project / update / deactivate tool rows"| SHARED
    PROJ --> REG
    WIZ -->|"session credentials"| VAULT
    VAULT -->|"configured indicator only"| WIZ
    ASST -->|"parity writes · no delete · no auto-activation"| REG
    PICK -->|"tool catalogue"| SHARED
    REG --> DB
    SHARED --> DB
    AR -->|"&lt;slug&gt;____&lt;operation&gt;"| ROUTE
    ROUTE -->|"existing signed internal path"| SHARED
    SHARED -->|"dispatch by source kind"| REST
    REST -->|"decrypt at call time"| VAULT
    REST -->|"outbound HTTP"| EXT
```

### Design Decision — API-to-MCP Projection on the Shared Tool Registry (Chosen)

**Chosen:** one shared tool-server/tool/session model with a **source-kind discriminator** (MCP server vs API integration) plus an API-integration profile attached to the same tool-server identity. Exposed operations from the active version's catalogue are projected into the shared tool rows. This is summarised as *API-to-MCP projection*: only authoring, versioning, and the outbound executor differ; tool identity, permissions, bindings, lazy loading, MCP exposure, and assistant families are shared.

| Aspect | Projection on shared registry (chosen) | Separate entities + projection server (rejected) |
|---|---|---|
| Tool identity & naming | Same rows, same `<slug>____<operation>` namespace | Requires materialising tool rows under a hidden server or generalising tool ownership |
| Permission, skill, lazy-load, CH MCP paths | Unchanged — they already resolve tool rows tenant-qualified | Every join and resolver must learn a second owner type; duplicate or diverged resolution logic |
| Sessions & secrets | One session model, one vault location family, one default-session rule | Second session model and second secret location with the same guarantees re-implemented |
| Dispatch | One proxy entry point, two backends selected by source kind | Second dispatch route must be kept in step with validation, tenant scoping, session resolution |
| Assistant parity | Existing `cc____` family/parity conventions extended with two families | Must special-case projected rows and owners in parity, pagination, and catalogue checks |
| Tenant isolation | Unchanged rules: slug unique per tenant, tenant-stamped tools, tenant-qualified resolution | Extra owner surface to keep tenant-contained; hidden server obscures ownership |

**What differs and is isolated to these components:**
- **Authoring & versioning** — OpenAPI Importer + Version Manager replace live `tools/list` sync for this source. Initial setup creates version 1; upgrades save a non-active version; activation is the only cutover.
- **Operation → tool mapping** — each exposed operation becomes a tool with path/query/header/body parameters converted into the tool input schema; operation routing metadata (method, path template, parameter locations, target server binding) is held with the version. Tool descriptions come from the API or the administrator's override.
- **Execution** — the REST Executor builds the outbound HTTP request from the active version's operation mapping, resolves the integration-level session, decrypts credentials in Control Center only, calls the external REST API, and maps the response to the standard tool result. Error mapping stays within the existing tool-error envelope semantics.

### Versioned Snapshots + Confirmed Activation & Rollback

- **Why versions** — a version is the durable, inspectable snapshot of the API definition, its full operation catalogue, and its curation. Initial setup creates version 1; at most one version is active. The version list is the comparison and rollback surface, and records who created and who activated each version and when.
- **Why curation edits are in-place** — enabling/disabling operations and editing tool descriptions on a version update that version directly and never create a version. A new version exists only when an upgraded specification is saved and something actually changed, so routine curation does not produce version churn and the active catalogue reflects edits immediately.
- **Why activation is the only cutover** — uploading and saving never change what agents see. Saving a changed upgrade creates a **non-active** version; the administrator is then asked to confirm activation. Declining leaves the new version saved but inactive and the current version serving. Activating any version from the version list (including an earlier one) is the only operation that changes tool availability, and it is always explicit — no automatic or background upgrade, no activation without confirmation.
- **Changed-operations list, not a review workflow** — the upgrade screen compares the new specification with the currently active version and shows only added, removed, and modified operations (unchanged operations are not listed). There is no per-change accept/reject, no persisted decision set, and no separate approval step; the administrator adjusts the new version with the normal operation controls. If nothing changed, no version is created and a simple "No changes" message is shown. An invalid specification creates no version and leaves the active version untouched.
- **Stable tool projection** — tool identity is stable per integration + operation identity across versions. On activation, the projector repoints each tool row to the active version's operation, updates descriptions/schemas, marks that version's enabled operations active, and deactivates tools absent or disabled in it. **Permission grants and skill bindings are preserved across activation, version switches, and rollback**, so reverting a version never loses access configuration.
- **Sessions are integration-level** — authentication sessions and credentials are shared across versions and are never versioned or switched by an upgrade.
- **UI conciseness** — the upgrade screen shows only the changed-operations list and the normal operation controls; explanations of versioning, rollback, binding preservation, and what "changed" means live behind a help icon/dialog rather than inline essays.
- **Assistant parity** — toggling, upgrade save, and version activation are available conversationally under the same preview-and-approve rule; no auto-apply and no auto-activation.
- **Terminology alignment** — matches the planned data model: a **version entity**, **version-scoped operations**, and an **active-version pointer**. There is no change-set entity and no pending-review state.

**Constraints preserved:** tenant isolation (all lookups and writes tenant-scoped; all CH/AR → CC internal calls use the signed internal client and tenant headers); secret protection (envelopes only, Control Center sole decryptor, configured indicators, omission preserves value, never returned); service segregation (agents only in Agent Runtime; only Control Center accesses DB and external APIs; AR/CH never receive credentials); no sensitive data to agents; resource-type manifest registered in backend and frontend; skill-scoped lazy tool loading; Control Center Assistant parity with preview/approval and no deletion.

---

## 3. Integration Points

| Integration | Direction | Purpose & boundary |
|---|---|---|
| **API Integrations UI → Control Center API** | Web UI → CC | Create/list/read/update/delete integration (delete in the UI only), import specification, curate operations and descriptions, manage sessions, activate/deactivate; **toggle operation exposure**; **version capabilities** — list versions, upload a newer specification and retrieve the concise changed-operations list, save a new version, update a version's operations/descriptions, activate any version (including rollback). Gated by `integration::api_integration` (`read`, `manage`). Secrets are write-only with configured indicators. |
| **Version Manager & Activation → Integration Registry / Curator & Projector** | CC internal | Persists version snapshots, maintains the active-version pointer, reports "No changes" without creating a version, performs activation/rollback projection, and records creator/activator traceability. Declined activation leaves the current version serving; invalid specifications create no version. |
| **Skill Editor tool picker → Control Center tool catalogue** | Web UI → CC | Reads the existing tool catalogue with owner display name, owner kind, and owner active/inactive state so API-integration tools appear beside MCP and platform tools without distinction in selection or binding. Operations disabled or absent in the active version remain hidden/unavailable while their bindings persist. |
| **Control Center Assistant → API Integration Registry** | Assistant (CC management tools) | `cc____` create/read/update families for `api_integration` and child `api_session`, at full form parity with the web forms. Includes **operation toggling**, **upgrade save**, and **version activation**; every write uses the canonical preview + approval intervention, with no automatic apply and no activation without confirmation. Deletion is not registered; session credentials stay UI-only with configured indicators. |
| **Agent Runtime → Communication Hub** | AR → CH | Unchanged signed tool-call path. Tool name remains `<slug>____<operation>`; AR loads schemas lazily via skills and invokes through the skill tool dispatcher with per-call validation. Versions, activation, and rollback are invisible to AR. |
| **Communication Hub → Control Center internal tool proxy** | CH → CC | Unchanged wire path. Control Center resolves the tool within the calling tenant, validates input, and dispatches by the owning source kind. Only active/visible tool rows for the active version resolve; CH transports requests and results only and holds no credentials. |
| **Control Center REST Executor → External REST API** | CC → external service | New outbound boundary, reachable only from Control Center. The request is built from the active version's operation mapping, the resolved session's credential is decrypted at call time, and the response is mapped to the standard tool result. No credential or key material crosses to AR or CH. |
| **Control Center → Credential Vault** | CC internal | API-integration session credentials reuse the existing protected session-secret location as tenant- and record-bound envelopes; same vault, same rotation and configured-indicator rules. Sessions are integration-level and shared across versions. |
| **Resource type manifests** | CC + frontend | `integration::api_integration` (actions `read`, `manage`) registered in both the backend manifest/module group and the frontend mirror, so policy selectors, wildcard `integration::*`, and fail-closed authorisation stay consistent. |
| **Navigation** | Frontend shell | New top-level item **API Integrations** under Integrations, distinct from MCP Hub; permission-filtered like other module entries. |
| **External MCP clients → Communication Hub** | Client → CH | Unchanged MCP protocol server; `tools/list` and `tools/call` include permitted API-integration tools from the shared registry with the same naming and permission filtering; operations disabled or absent in the active version are not listed or callable. |

---

## 4. Data Flow Changes

### Staged Setup, Import and Activation

Draft work is isolated: importing persists the **full catalogue** as version 1 (not active), curation edits that version in place, and tools are projected only when version 1 is activated.

```mermaid
sequenceDiagram
    actor ADMIN as Administrator
    participant UI as API Integrations UI
    participant REG as Integration Registry (CC)
    participant IMP as OpenAPI Importer (CC)
    participant VMGR as Version Manager & Activation (CC)
    participant PROJ as Curator & Projector (CC)
    participant VAULT as Credential Vault (CC)
    participant TOOLS as Shared Tool Registry (CC)

    ADMIN->>UI: Create integration (name, slug)
    UI->>REG: Create draft
    REG-->>UI: Draft saved — nothing exposed
    ADMIN->>UI: Import OpenAPI 3.x (JSON or YAML)
    UI->>IMP: Specification
    IMP->>IMP: Validate version and structure
    alt Invalid specification
        IMP-->>UI: Actionable validation error
    else Valid
        IMP->>VMGR: Create version 1 snapshot with full catalogue
        VMGR-->>UI: Version 1 saved — not active
    end
    ADMIN->>UI: Enable/disable operations and edit tool descriptions
    UI->>PROJ: Update version 1 in place
    ADMIN->>UI: Configure named sessions and default
    UI->>VAULT: Store credential as envelope
    VAULT-->>UI: Configured indicator only
    ADMIN->>UI: Finish / Activate version 1
    UI->>VMGR: Activate version 1
    VMGR->>PROJ: Project version 1 enabled operations
    PROJ->>TOOLS: Project stable tool rows for enabled operations
    TOOLS-->>UI: Visible to skills, agents and tool picker
    Note over VMGR,TOOLS: Initial setup produces version 1.<br/>Curation edits do not create new versions.
```

### Operation Exposure Toggle (Draft or Active Version)

An administrator toggles an operation's exposure in the integration catalogue without uploading a specification. The toggle updates the version **in place** and does not create a new version. **Draft/non-active version:** the toggle only changes that version's curation and exposes nothing. **Active version:** the Curator & Projector immediately projects the tool row as visible/available when enabled, or hides/makes it unavailable when disabled — **preserving the tool row, permission grants, and skill bindings** so re-enabling restores the previous state. The exposed-operation count and tool picker/catalogue state update immediately. The Control Center Assistant can propose the same toggle under the standard preview-and-approve rule. No agent or runtime change is involved.

### Version Upgrade, Save and Activation

Uploading a newer specification never changes the active version. The system compares it with the active version, shows only changed operations, saves a **non-active** version when something changed, and cuts over only on confirmed activation.

```mermaid
sequenceDiagram
    actor ADMIN as Administrator
    participant UI as API Integrations UI
    participant IMP as OpenAPI Importer (CC)
    participant VMGR as Version Manager & Activation (CC)
    participant PROJ as Curator & Projector (CC)
    participant TOOLS as Shared Tool Registry (CC)

    ADMIN->>UI: Upload newer OpenAPI 3.x spec
    UI->>IMP: New specification
    IMP->>IMP: Validate version and structure
    alt Invalid or unsupported
        IMP-->>UI: Actionable error — no version created, active version untouched
    else Valid
        IMP->>VMGR: Compare with active version by stable operation identity
        VMGR-->>UI: Changed-operations list (added / removed / modified) or "No changes"
        alt No changes
            VMGR-->>UI: No changes — no version created
        else Changed
            ADMIN->>UI: Adjust new version operations and descriptions
            UI->>VMGR: Save new version (non-active)
            Note over VMGR: Active version, tools and agents unchanged
            ADMIN->>UI: Confirm activation?
            alt Activation confirmed
                UI->>VMGR: Activate new version
                VMGR->>PROJ: Project target version enabled operations
                PROJ->>TOOLS: Update descriptions/schemas/flags, deactivate absent/unenabled, preserve grants and bindings
                VMGR-->>UI: Version active — creator and activator recorded
            else Declined
                VMGR-->>UI: New version saved but not active; current version continues
            end
        end
    end
    Note over VMGR,TOOLS: No automatic or background upgrade.<br/>Activation is the only cutover.
```

### Activation & Rollback

The version list shows every saved version with creator/created-at and activator/activated-at. Activating a version — forward or backward — is the only operation that changes tool availability: the Version Manager moves the active-version pointer and the projector repoints stable tool rows to that version's operations, updates schemas/descriptions, marks its enabled operations active, and deactivates tools absent or disabled in it. Permission grants and skill bindings are preserved across the switch, so rollback restores prior availability without losing access configuration. Sessions and credentials are integration-level and unchanged by version switches. The assistant can propose activation under preview-and-approve; no version is activated automatically.

### Runtime Tool Call (API-Integration Tool)

The agent and Communication Hub follow the existing MCP tool-call path; only Control Center's executor branch differs, and credentials remain inside Control Center.

```mermaid
sequenceDiagram
    participant AR as Agent Runtime
    participant CH as Communication Hub
    participant DISP as CC Tool Proxy & Dispatch
    participant REST as REST Executor (CC)
    participant VAULT as Credential Vault (CC)
    participant EXT as External REST API

    AR->>CH: tools/call slug____operation (lazy skill path)
    CH->>DISP: Signed tenant-scoped internal call
    DISP->>DISP: Permission check, tenant and active visible tool resolution
    alt Tool owned by MCP server
        DISP->>DISP: Existing MCP JSON-RPC proxy (unchanged)
    else Tool owned by API integration
        DISP->>REST: Dispatch operation
        REST->>REST: Resolve integration-level default or mapped session
        REST->>VAULT: Decrypt session credential (call time)
        VAULT-->>REST: Credential held in CC memory only
        REST->>EXT: HTTP request from active version operation mapping
        EXT-->>REST: Response
        REST->>REST: Map response to tool result
    end
    DISP-->>CH: Tool result (no credentials)
    CH-->>AR: Tool result
```

**Flow properties:** tenants resolve once per request and are fail-closed at Control Center; all CH/AR → CC internal HTTP uses the signed internal client with tenant headers; only Control Center reads or writes integration data and only Control Center decrypts a session credential; AR and CH receive only tool arguments and results; draft, inactive, or non-active versions and operations disabled/absent in the active version have no visible/callable tool, so skills, agents, the tool picker, and MCP clients cannot see or call them while stored rows, grants, and bindings remain preserved.

---

## 5. Master Arch Update Instructions

Target: `docs/master/architecture/`. Keep Mermaid only, ≤15 nodes per diagram, service/component level only, no implementation detail.

1. **New page `modules/api-integrations/architecture.md`** (register in `README.md`): module overview (authoring module within Integrations; staged lifecycle draft → active; **versioned snapshots**; persisted full operation catalogue and in-place curation/exposure toggling), the setup/import/activation sequence (**initial setup = version 1**), the **version upgrade/save/activation sequence** (compare to active version, concise changed-operations list, no-change and invalid-spec paths, save non-active version, confirm activation, decline path), the **activation/rollback** rules (active-version pointer, stable tool rows, preserved grants/bindings, integration-level sessions, creator/activator traceability), the source-kind projection decision (why shared registry, not separate entities + projection server), session/auth model and secret handling, runtime invocation path, UI conciseness (help dialog only), and tenant/isolation invariants. Use the same conceptual terms as the planned data model: **version entity**, **version-scoped operations**, **active-version pointer**; there is no change-set entity. Link to it from `system-overview.md` and from the MCP Hub page rather than duplicating.
2. **`system-overview.md`**:
   - Update the tool-sources wording (MCP servers, API integrations, platform system tools, decision tools, Control Center tools) wherever the tool registry / MCP Hub is described.
   - Add a concise **API Integrations** section beside the MCP Hub / Decision Tools sections: tools are a projected REST-API tool source, invisible to agents as a distinct kind, with credentials handled only by Control Center; include the ≤15-node overview diagram from §2; state versioned snapshots, at most one active version, in-place curation, changed-operations-only upgrade display, confirmed activation/rollback, stable tool rows preserving grants/bindings, and shared integration-level sessions.
   - Extend **Secret Protection at Rest** and **Key Responsibilities → Control Center** to mention API-integration session credentials and the REST outbound executor; keep "only Control Center decrypts/calls external APIs".
   - Note the `integration::api_integration` permission in the permission/tenant-isolation wording where resource-type families are listed.
   - Update the Control Center Assistant section to include API integrations and API-integration sessions in the Integrations family list, and note operation toggling, upgrade save, and version activation follow the same preview-and-approve rule (no auto-apply/auto-activation).
3. **`modules/mcp-hub/architecture.md`**:
   - State that the MCP tool-server registry is shared with API integrations via a source-kind discriminator; MCP Hub UI/behaviour remains for real MCP servers only. REST APIs are handled by API Integrations (link).
   - Update **Reserved Namespaces**: API-integration slugs share the same per-tenant namespace and reserved-prefix rules (`system`, `decision`, `cc`); tool naming `<slug>____<operation>` is unchanged.
   - Note the proxy/dispatch entry point selects the execution backend by source kind; session resolution and protected-secret handling are shared. Add one sentence that the OAuth/passthrough session behaviours remain MCP-specific; API integrations support API key, bearer token, basic auth, and none.
   - Add availability wording: a projected API-integration tool can be hidden/unavailable when its operation is disabled or absent/unenabled in the **active version**, while its tool row, permission grants, and skill bindings are preserved and restored on re-enable/activation of a version containing it.
4. **`modules/tool-execution.md`**:
   - Update the execution-chain sections: behind **MCP Hub** the chain reaches either an **External MCP Server** (JSON-RPC) or an **External REST API** (REST executor in Control Center). Tool naming, skill binding, permission filtering, lazy loading, tenant context, and result/error semantics are identical for both.
   - State the resolution rule: only active/visible tools resolve — an API-integration tool is callable only when its integration is active and its operation is enabled in the **active version**; disabled/absent operations and non-active versions are unavailable while grants/bindings remain stored and re-enable/rollback restores them.
   - Add a short API-integration variant of the single-tool execution sequence (or link to the module page's sequence) rather than rewriting the existing MCP sequences.
5. **`modules/control-center/architecture.md`**:
   - Add to **Core Services at a Glance**: API Integration Registry (draft/active lifecycle, version list, tenant-scoped), OpenAPI Importer (full catalogue extraction, compare-to-active changed list), **Version Manager & Activation** (version snapshots, active-version pointer, activation/rollback, creator/activator traceability), Curator & Projector (version catalogue, in-place curation, activation projection, stable tool rows), REST Executor (outbound call, call-time decrypt). Mention in **Credential Vault** that API-integration session credentials reuse the existing protected session-secret location and are integration-level, not versioned.
   - In **Management MCP Toolset & Control Center MCP Entity**: add `api_integration` and child `api_session` rows to the parity table (`integration::api_integration`; write/read actions aligned with the REST route; no delete verb), note operation toggling, upgrade save, and version activation parity under the same family (preview + approval, no automatic apply, no activation without confirmation), and add API-integration sessions to the credential-boundary family list. Update the family count and the Integrations family narrative.
6. **`modules/agent-runtime/architecture.md`**: no behavioural change required. Add one sentence that API-integration tools arrive as canonical `<slug>____<operation>` tools through the same lazy skill path and carry no credential or awareness of source kind, versions, activation, or rollback.
7. **`modules/communication-hub/architecture.md`**: note that tool routing and the MCP protocol server expose active/visible API-integration tools transparently from the shared registry (`tools/list` / `tools/call` unchanged, permission filtered per tenant; operations disabled or absent in the active version are not listed or callable) and that CH remains transport-only with no credential handling.
8. **`security/secret-protection.md`**:
   - Add API-integration session credentials to the **Reversibly protected** class examples.
   - Note that API-integration session credentials reuse the existing protected session-secret location and follow the same tenant+record envelope binding, configured-indicator response rule, omission-preserves-update rule, and rotation coverage; Control Center remains the only decryptor and the only caller of the external REST API. Sessions are integration-level and shared across versions; specification/version snapshots never carry credential material.
9. **`security/control-center-assistant.md`**:
   - Add API integrations and API-integration sessions to the Integrations surface family and parity tables.
   - Record that the family is create/read/update (plus operation toggling, upgrade save, and version activation as previewed writes) with preview-and-approve, deletion is not registered, no automatic apply or activation, and session credentials are never echoed or accepted conversationally (configured indicators only); note API-integration sessions join the credential-minting/holding families list.
10. **`README.md`**:
    - Add the **API Integrations** module row (`modules/api-integrations/architecture.md`) describing versioned snapshots, in-place curation/toggling, and confirmed activation/rollback.
    - Refresh the rows for **Tool Execution** (MCP + REST API tool backend; availability by active integration + enabled operation in the active version), **MCP Hub** (shared registry note), **Control Center** (API integration registry/version manager/REST executor), and **Control Center Assistant** (API integrations family; toggling, upgrade, and activation parity) so the index matches the updated pages.
11. **`modules/multi-tenancy.md`** (small delta): add API integrations, their versions, version-scoped operations, sessions, and tools to any tenant-owned resource enumeration, and note per-tenant slug uniqueness and tenant-qualified tool resolution apply identically to both tool sources. No change to isolation mechanics.
12. **Data-model consistency check**: ensure the master architecture pages use the same conceptual names as the data-model update — **version entity** (saved API definition + catalogue + curation snapshot), **version-scoped operations**, and **active-version pointer**. Do not introduce a change-set entity, pending-review state, or per-change approval artefacts.
