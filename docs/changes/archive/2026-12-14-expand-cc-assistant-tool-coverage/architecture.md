# Architecture: Expand Control Center Assistant Coverage to Integrations, System and Tenant Admin

The Control Center Assistant keeps its existing topology — one seeded conversational agent type, one per-tenant system-managed `cc` MCP entity, dispatch and writes owned solely by Control Center. The change is an **expansion of the registry-declared family set**, not a new capability path: eighteen additional resource families join the same permission-parity, preview-and-approve and no-delete machinery that already serves the ten current families.

Three invariants carry over unchanged: service segregation (assistant execution stays in Agent Runtime, only Control Center touches the database), user-scope execution (the assistant's authority is the signed-in user's own scope inside the session tenant), and no plaintext secret in a conversation transcript.

## Changed Components

| Component | Change |
|---|---|
| **Management tool registry** (`system_tool_registry.py`) | Family table grows from ten to twenty-eight entries (eighteen added). Each row declares singular/plural name, resource type, create action, update action — and now also a **verb subset** (a family registers only the verbs its REST surface actually offers) plus an optional **parent-scope declaration** for families nested under a parent (session under server, availability under provider, policy under role). Per-family typed field declarations are added for every new family; the same in-place enrichment keeps tool ids and parity pairs byte-stable. |
| **Verb vocabulary** | One non-destructive state verb joins `create` / `update` / `list` / `get`: `revoke_<singular>` (agent API keys, agent client deactivation, invitation revocation, key revocation). It is a state change carrying the family's write action, never a delete. Delete verbs remain unregistered at every layer. |
| **Parity map** | Derives from the family table as before; the map's entry count grows roughly threefold. It remains the single source consumed by the resolve endpoint, the meta-tool catalogue, the dispatch re-authorization, the MCP entity seeding and external MCP clients. |
| **Management dispatch + payload validator** (`internal/management_tools.py`, `services/agents/management_payload.py`) | The generic `list` / `get` / `create` / `update` paths gain: (a) the state verb; (b) parent-scoped resolution (a parent reference resolved by id-or-name inside the tenant before the child is written, unknown parent → 404 with no partial write); (c) per-family field guards for the new families. Structured error shape (`field` / `problem` / `remedy`) is unchanged. |
| **Assistant seeder** (`assistant_seeder.py`) | No structural change — the `cc` entity, per-tenant tool mirrors and skill bindings are enumerated from the registry, so new families are seeded automatically. Only the **instruction digest** and knowledge corpus text change: the declared remit widens, read-only families are named as informational, and the credential-minting statement is added. The digest compare refreshes existing tenants' rows on restart. |
| **Assistant meta tools** | `list_management_tools` gains an optional keyword filter so the catalogue does not become a linear payload at ~28 families. The meta set stays constant (dispatch, schema fetch, catalogue, knowledge search, approval), so assistant context size does not grow with family count. |
| **REST surfaces** (agent clients, tenant identity providers) | Two route groups are adopted onto manifest-declared resource types (see *Permission Parity*). Behaviour is preserved for existing wildcard holders; the surface becomes grantable and describable. |
| **Resource type manifest** (backend + frontend mirror) | Two new submodules: `agent::clients` and `tenant::identity_providers` (`read` / `manage`), added to their module groups in both manifests. Presets derive from the manifest at import time, so the tenant system-admin preset *definition* picks them up automatically; existing role rows need the preset top-up described under *Permission Parity → Rollout*. |
| **Agent Runtime assistant turn** | No code path change: every tool still routes through Communication Hub, and `human_intervene` is already always loaded. The change is content — its toolset and instructions reference the wider families. |
| **Communication Hub session resolve** | No protocol change. The `permitted_tools` payload returned by resolve grows with the parity map, and `tools/list` keeps projecting only granted tools. |

## New Components

No new service, process or datastore is introduced. The only genuinely new structural artefacts are **two manifest submodules** and **four read-only observation families**, both of which live inside existing components.

```mermaid
flowchart LR
    UI["Chat surface"]

    subgraph CH["Communication Hub — transport"]
        MCP["MCP server<br/>tools/list · tools/call"]
        RES["Session resolve<br/>permitted tool set"]
    end

    subgraph AR["Agent Runtime — execution"]
        ASST["Assistant turn<br/>constant meta toolset"]
    end

    subgraph CC["Control Center — sole database owner"]
        REG["Registry family table<br/>+ typed field declarations"]
        PAR["Parity map<br/>resource type + action"]
        SEED["Assistant seeder<br/>cc entity · skill · digest"]
        DSP["Management dispatch<br/>+ payload validator"]
        REST["REST surfaces<br/>same resource types"]
    end

    MAN["Resource manifest<br/>backend + frontend mirror"]
    PE["Permission engine"]
    DB[(Platform DB)]

    UI --> MCP --> ASST
    MCP --> RES --> PAR
    REG --> PAR
    REG --> SEED
    REG --> DSP
    SEED -->|"cc____ rows + bindings"| DB
    ASST -->|"invoke_management_tool"| MCP
    MCP --> DSP
    DSP --> PE
    MAN --> PE
    PE --> REST
    DSP --> DB
```

**Family taxonomy** — every new family is one of four shapes:

| Shape | Families | Verbs registered |
|---|---|---|
| Credential-minting write | agent API key, agent client | create · list · get · revoke (no update on keys; no rotate on clients) |
| Plain write (top level) | notification channel, recipient group, user role, decision model provider, tenant setting, tenant identity provider | create/update · list · get (+ revoke where the surface exposes a state change) |
| Parent-scoped write | MCP session (parent: server), decision model availability (parent: provider), permission policy (parent: role), tenant member and tenant invitation (parent: tenant) | as above, with the parent reference resolved id-or-name inside the tenant before the child is written |
| Read-only observation | notification delivery log, MCP tool discovery, dashboard indicators, execution and session history | list · get only — no write verb is registered, so no write path exists |

## Permission Parity

**Rule applied throughout:** the assistant mirrors the exact `(resource_type, action)` pair its REST equivalent enforces, re-checked at listing time and again before any write. Where REST is under-gated or un-grantable today, the assistant may be **stricter** but never looser, and the gap is recorded as a decision rather than silently inherited.

| Surface | REST gate today | Assistant family | Parity decision |
|---|---|---|---|
| Notification channels, recipient groups | `integration::notifications` `read` / `manage` | `notification_channel`, `recipient_group` | Unchanged — writes map to `manage` (create action is `manage`, not `create`). Channel→group assignment is an additive update on the group; removal is delete-shaped and not exposed. |
| Notification delivery logs | `integration::notifications` `read` | `notification_log` (read-only) | `read` only; no write verb registered. |
| MCP sessions | `integration::mcp_hub` `manage` — **even for list** | `mcp_session` | Mirrors REST exactly: reads also require `manage`. Parity is not relaxed to `read` to become "friendlier". |
| MCP tool discovery | `integration::mcp_hub` `read` | `mcp_tool` (read-only) | `read`. Credentials and session secrets are never serialized. |
| Agent clients | bare `agent` `manage` — an action **not declared** in the manifest for that type | `agent_client` | **New submodule `agent::clients` (`read` / `manage`); the REST router is adopted onto it** (`read` for list/get, `manage` for writes). Reason: bare `agent` cannot express `manage` in the manifest-driven UI, so today only `*::*` holders can manage clients and the tenant system-admin preset cannot. |
| Agent API keys | `agent::api_keys` `manage` — for **every** operation, list/get included | `agent_api_key` | Reads mirror `manage`, not `read`: the router guards even the list on `manage`, so a conversational `read` would be looser than REST. Revoke maps to `manage`. Relaxing the REST list to `read` is a separate decision and is not taken here. |
| User roles + permission policies | `system::permissions` `read` / `manage` | `user_role`, `permission_policy` | Unchanged. User **groups** are deliberately out of scope for this change even though the same type gates them. |
| System configuration (assistant / authoring / optimizer model) | bare `agent` `read` / `update` | `system_configuration` | Mirrors REST per child. Flagged: `system::system_config` is declared in the manifest and granted to the viewer preset, but no route checks it — consolidation onto it is a follow-up that must move REST and assistant together. |
| Conversation-turn TTL | `tenant::settings` `manage` (via the tenant settings PATCH) | `system_configuration` (child) | Mirrors the REST route: `tenant::settings` `read` / `manage`. |
| Decision model providers + model availability | `system::system_one` `read` / `manage` | `decision_model_provider`, `decision_model_availability` | Unchanged; availability is parent-scoped to its provider. |
| Dashboard indicators | No route-level guard — per-card domain checks inside the service | `dashboard_metrics` (read-only) | Entry parity is `system::observability` `read`; the handler then filters indicators by the same per-domain permissions the screen uses, so cards read "permission denied" exactly as in the UI. |
| Execution and session history | `agent::trails` `read` | `execution_history` (read-only) | `read`. |
| Tenant settings | `tenant::settings` `read` / `manage` | `tenant_setting` | Unchanged; single-row family, update only (no create). |
| Tenant members + invitations | `tenant::members` `read` / `create` / `manage` | `tenant_member`, `tenant_invitation` | Unchanged; invitation creation maps to `create`, revocation to `manage`. Root-membership protection and quota gates stay in the handler. |
| Tenant identity-provider config | **Path-only authentication** (`/system/identity-providers`, no `require_permission`) | `tenant_identity_provider` | **New submodule `tenant::identity_providers` (`read` / `manage`); the REST routes are adopted onto it.** Reason: inheriting path-only auth would let any authenticated member rewire sign-in policy through conversation. Root-tenant providers on the `/platform/` route stay platform-gated and out of assistant reach. Caveat: the unauthenticated `GET /system/identity-providers` list is a login-page discovery probe with a method-aware middleware bypass — the adopted `read` gate must cover only the authenticated get-by-scope route, and the probe must stay public, or sign-in discovery breaks. |

**Manifest impact (both manifests, plus module groups):** two new submodules, no new actions on existing types. The alternative "adding actions" variants are rejected and recorded: adding `manage` to bare `agent` would make the client surface grantable without a namespaced type but grants nothing else (no other route checks it) — acceptable as a fallback; reusing `tenant::settings` for identity providers would avoid a submodule but conflates "rename the organization" with "change the sign-in provider".

**Rollout:** the startup sweep (`sweep_missing_tenant_default_roles`) today only seeds preset roles that are entirely **missing** — it does not revisit a tenant system-admin role that already exists, so the two new submodules would not reach tenants whose roles were seeded earlier. The per-resource statement top-up already lives inside the preset seeder and is idempotent, so the change must also run that top-up for existing preset roles at startup: code only, still no data migration and no schema change. Until then, existing tenants' system-admin roles would be refused on the two adopted REST routes while `*::*` holders are unaffected. The frontend manifest mirror must be updated in the same change or the mirror test fails.

## Integration Points

**Control Center ↔ Communication Hub (MCP protocol).** Unchanged protocol, changed payload. Session resolve still authorizes each parity-map entry once per session creation and returns the permitted tool names; the set is larger, so resolve performs proportionally more authorization evaluations. `tools/list` still projects only granted tools, and per-tenant `cc` tool mirrors mean one family entry materialises as one row per tenant. No new endpoint, no new header, no new signing path.

**Control Center internal management dispatch.** The single `/{tool_name}` dispatch remains the chokepoint: it looks up the tool, re-authorizes the caller's parity, claims the applied marker for write verbs, and routes by verb. New integration surface is limited to the state verb, parent-scoped resolution, and per-family guards. All of it runs inside the signed tenant context from Communication Hub; `resolve` remains the only place a tenant is derived from the OIDC claim.

**Agent Runtime tool wrappers.** No new wrapper. All tools — including the new families — route through Communication Hub by canonical name, with `human_intervene` already bound as the fifth meta definition. The only Runtime-side effect is a wider catalogue available to the dispatcher and refreshed instruction text.

**Permission engine.** Two manifest entries, evaluated by the existing deny-by-default engine (unknown resource type → denied before policy lookup; actions are matched against policy statements, not the manifest, so no new action plumbing is needed). Container-intended behaviour: `integration::*`, `system::*`, `tenant::*` wildcards cover the new families by construction; bare `agent` still requires `*::*` or an explicit statement, which is why agent clients move to a namespaced type.

**Side effects owned by Control Center.** New families carry four side effects, all in-process to Control Center and invisible to Agent Runtime and Communication Hub:

- **Identity-provider writes** trigger the OIDC provider registry hot-reload for the affected slot; an invalid discovery document fails the write before commit.
- **MCP session create/update** performs the existing connection test and credential-requirement validation (passthrough must be per-identity; stored-credential sessions cannot declare per-identity).
- **Decision model availability writes** reuse the existing vendor catalogue enable/disable path and its manual/vendor-cascaded reasons.
- **Role, policy, member-role and invitation writes** reuse the existing permission-cache and membership invalidation paths; quota gates (users, agent types) still apply and still return the structured tier/limit/usage refusal.

Notification channels and recipient groups have no scheduler or delivery side effect at write time; a channel test send and delivery logging are read/observe surfaces, not consequences of a management write.

## Data Flow Changes

**Representative write family — creating a notification channel.** The approval path is identical to the current families; only the family name and its field set differ.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant CH as Communication Hub
    participant AR as Assistant turn (Agent Runtime)
    participant CC as Control Center
    participant DB as Platform DB

    U->>CH: create an email channel for ops alerts
    CH->>CC: resolve scope (OIDC sub → tenant + permitted tools)
    CC-->>CH: signed tenant context + tool set
    CH->>AR: delegated turn · constant meta toolset
    AR->>CH: cc____list_management_tools · get_management_tool_schema
    CH->>CC: dispatch (parity re-check per call)
    CC-->>AR: catalogue + typed field set (secret properties not writable)
    AR->>CH: cc____human_intervene · canonical preview table
    CH->>CC: persist pending approval (durable, single-use)
    U->>CH: approve
    CH->>AR: resume turn (single dispatch)
    AR->>CH: cc____invoke_management_tool(create_notification_channel)
    CH->>CC: dispatch
    CC->>CC: re-authorize · validate · claim applied marker
    CC->>DB: channel + non-secret properties
    CC-->>AR: id · name · configured indicators
    AR-->>U: created · secret properties must be completed in the UI
```

**Representative read-only family — operational insight.** Observation families never build a preview and never request approval; there is no write verb to reach.

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant CH as Communication Hub
    participant AR as Assistant turn (Agent Runtime)
    participant CC as Control Center

    U->>CH: how many executions failed today?
    CH->>AR: delegated turn · meta toolset
    AR->>CH: cc____invoke_management_tool(list_execution_history)
    CH->>CC: dispatch · signed tenant context
    CC->>CC: parity read (agent::trails) · tenant-scoped query
    CC-->>AR: facts (status, timing, agent, failure reason)
    AR-->>U: informational answer · no preview · nothing written
```

**Credential-minting boundary.** One rule governs every new family:

| Operation | Assistant-visible | Secret in a result | Where the one-time value is delivered |
|---|---|---|---|
| Create agent API key | yes, with approval | never | Existing UI reveal; assistant states this **before** the write |
| Revoke agent API key | yes, with approval | never | n/a |
| Create agent client | yes, with approval | never | Existing UI credential response |
| Rotate agent-client credential | **no** — not registered | — | UI only |
| Update client origins / rate limits / active state | yes, with approval | never | n/a |
| Create/update notification channel | yes; only non-secret properties are writable | never | Secret properties are shown as configured indicators and completed/rotated in the UI |
| Create MCP session, decision provider, tenant identity provider | yes; credential fields absent from the writable schema | never | Provider/session secrets entered in the UI |
| Create tenant invitation | yes, with approval | never (accept token withheld) | UI invitation reveal |

Every family reports `has_secret`-style configured indicators, and omission on update preserves the stored value. Accepting, dictating or rotating a secret through conversation is not supported by any newly added family.

**Approval flow.** Unchanged for every new write family, including parent-scoped ones: canonical preview (operation, resource, field/value table; updates show old → new and additions marked `(add)`) → `human_intervene` approval → durable single-use pause → exactly-once applied marker committed with the write. Parent bindings appear as preview rows so the approval covers the full effect. Read-only families skip the path entirely; there are no bulk or mass-update verbs to special-case.

**Tenant containment.** Families are tenant-agnostic declarations resolved inside the signed tenant context; no family names a platform resource type, so platform-console requests are refused in-band before any resolution. Tenant-admin families are self-addressed: tenant settings and members load the tenant from the request context (a foreign id 404s identically to a missing one), and identity-provider rows are addressed by the `(tenant_id, scope)` slot of the resolved tenant. With multi-tenancy disabled, resolve binds the root tenant, so the same families operate on root-tenant surfaces only and non-root tenants cannot exist in the session.

## Master Arch Update Instructions

| File | Update |
|---|---|
| `docs/master/architecture/system-overview.md` | In **Control Center Assistant**, replace the Agents-menu scope sentence with the wider remit (Integrations, System, Tenant Admin) and add: read-only observation families carry no write path; credential-minting families deliver one-time material only through the existing UI; the assistant is never looser than the REST route. Update the diagram's dispatch node label from "Management MCP tools" to reflect the wider family set. In **Key Responsibilities → Control Center**, extend the assistant clause to "management MCP tools at full web-UI parity across the Agents, Integrations, System and Tenant Admin families". |
| `docs/master/architecture/modules/control-center/architecture.md` | Expand **Control Center Assistant**: state the eighteen added families, the verb vocabulary (create/update/list/get + a non-destructive revoke; no delete), per-family verb subsets and parent-scoped families. In **Management MCP Toolset & Control Center MCP Entity**, replace the stale "nine resource families" (the registry already declares ten) with twenty-eight and add the read-only families to the entity-contents bullet. Extend the **permission parity table** with one row per new family exactly as specified above, including the two new submodules and the two parity corrections. Add a short **Credential Boundary** subsection and a **Read-Only Observation Families** subsection. |
| `docs/master/architecture/security/control-center-assistant.md` | Add a **Transcript Confidentiality** subsection: no secret value ever enters a prompt or transcript; credential-minting families state the UI delivery path before the write; omission preserves stored values; rotation is UI-only. Add "read-only families have no write verb" to the no-destructive-operations guarantees, and extend the parity reference to cover `integration::*`, `system::*`, `tenant::*` and the two new submodules. |
| `docs/master/architecture/modules/mcp-hub/architecture.md` | State that server **and session** management — identity/role binding, default-session designation, passthrough, and OAuth re-auth state — is available conversationally at module parity; session listing requires `manage`, mirroring the module; session credentials are never echoed and are entered only in the UI. |
| `docs/master/architecture/modules/third-party-agent-integration/architecture.md` | State that clients are created, inspected, adjusted (allowed origins, rate limits) and activated/deactivated conversationally; credential rotation and the one-time secret stay UI-only; introduce `agent::clients` as the governing resource type and note that the bare `agent` type no longer gates the surface. |
| `docs/master/architecture/modules/decision-models/architecture.md` | State that provider registration, credential replacement (value never enters the conversation) and per-model enablement are available conversationally with approval, under `system::system_one`; availability is managed as a parent-scoped child of its provider. |
| `docs/master/architecture/modules/multi-tenancy.md` | Extend the Tenant Admin module section: tenant settings, member invitations and role/status changes, and the tenant's own identity-provider configuration are manageable conversationally by an already-authorized member; `tenant::identity_providers` is a declared submodule; platform modules remain unreachable; with tenancy off the same families operate on the root tenant. |
| `docs/master/architecture/modules/iam.md` | Add `agent::clients` and `tenant::identity_providers` (`read` / `manage`) to the manifest description and to module-group membership; note that preset definitions derive from the manifest, that existing preset role rows need the startup top-up before the new statements exist, and that the frontend mirror must match. |
| `docs/master/architecture/modules/dashboard.md` | Add a read-only statement: indicators are answerable conversationally with the same values and the same per-card permission behaviour, and no conversational write path exists. |
| `docs/master/architecture/modules/execution-logs.md` | Add the shared read-only statement for execution and session history answers under `agent::trails` `read`. |
| `docs/master/architecture/security/api-key-security.md` | Add that keys are created, listed and revoked conversationally under `agent::api_keys` `manage` (reads included, mirroring the router), that the clear-text key remains a single UI reveal stated before the write, and that deletion is never exposed — revoke only. |
| `docs/master/architecture/security/secret-protection.md` | Add the transcript rule to the credential-class table: notification channel credentials, MCP session/OAuth secrets, decision-provider and identity-provider secrets, agent-client secrets and agent API keys are never returned to any client, including an assistant turn; one-time material is delivered only by the existing UI reveal. |
| `docs/master/architecture/README.md` | Update the **Control Center Assistant** row summary to mention the widened family scope, the read-only observation families and the transcript credential rule. |

No change is required in `modules/agent-runtime/architecture.md` or `modules/communication-hub/architecture.md` beyond the resolve-payload size note, because neither service gains a code path.

## Risks & Constraints

**Context and tool-count growth.** Family count roughly triples (10 → 28; ~110 tool rows per tenant). Assistant context stays flat because only the constant meta set is loaded, but three costs grow linearly and need attention: `resolve` performs one authorization per parity entry per session creation; `list_management_tools` payload size (mitigated by the new keyword filter); and per-tenant mirrored tool rows plus skill bindings. Constraint: no family may be added without a matching typed schema, or the assistant will guess field names.

**Permission-model gaps.** Three gaps are exposed rather than created: identity-provider routes are authenticated but not authorized; agent clients are gated on a bare `agent` action the manifest does not declare; `system::system_config` is declared and granted to a preset yet consulted by no route, while the same surface is guarded by bare `agent`. This change closes the first two with new submodules and mirrors the third as-is. Constraint: any future convergence of the system-configuration type must move REST and assistant together, or parity breaks in one direction. User groups remain out of scope despite sharing `system::permissions`.

**Secret surface.** The assistant gains reach over six credential-bearing families (agent API key, agent client, notification channel, MCP session, decision-model provider, tenant identity provider). Constraints: no new family declares a secret field as writable; configured indicators only; omission preserves; rotation and one-time reveal stay in the UI. Pre-existing inconsistency flagged — the model-configuration family still accepts a write-only `api_key` in conversation; it is not extended to new families and should be retired to UI-only in a follow-up.

**Tenant isolation.** Containment relies on the signed tenant context and self-addressing, not on family-level filtering: no platform family exists, tenant-admin families never accept a tenant argument, and identity-provider rows are slot-addressed. Constraint: with multi-tenancy disabled the assistant is root-tenant-only; enabling tenancy later does not retroactively widen any tenant's reach, because every management row and tool mirror is already per-tenant.

**Approval integrity is behavioural, not structural.** Preview-before-write is enforced by the assistant's instruction contract plus the intervention mechanism; the dispatch layer enforces authorization and exactly-once application, not that a preview happened. New families inherit this as-is — a server-side "preview required" gate would be a change to the approval mechanism and is out of scope here.
