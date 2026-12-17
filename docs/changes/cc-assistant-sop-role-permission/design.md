# Design — CC Assistant: SOP/module-skill split + role & built-in/cc permission model

Status: design (in progress)
Created: 2026-12-17

## Problem statement

1. **One giant skill.** `control-center-management` is a single `is_system` skill that
   binds all **114** management tools (109 execution + 4 meta + `human_intervene`). Any
   `load_skill("control-center-management")` materialises ~45k tokens of tool schemas,
   even when the user only wants to change one agent role. Token cost scales with the
   whole remit, not the task.

2. **Assistant is a one-off.** The Control Center Assistant is the only **role-less**
   agent type. That forces a bespoke context path (`agent_data.py` role-less branch) and
   breaks tool dispatch (`tool_dispatch._resolve_actor` → "has no role"). Built-in/cc
   MCP entities are protected only by a slug convention, not by a real permission model,
   and seeded components are not consistently invisible.

Goal: make the CC assistant a **normal agent** (role + identity + SOP + module skills),
driven by a **routing SOP** that loads only the module skill needed for the request, and
protect built-in vs control-center components behind explicit **read / execute** permissions.

---

## Part A — SOP + module-based skills

### A.1 Target topology

Replace the single `control-center-management` skill with:

```
control-center-management  (SOP, is_system, invisible)
   ├─ instructions = compact ROUTING TABLE (task family → module skill)
   └─ steps = skill_invocation → cc-<module> (one step per module skill)
        ├─ cc-agent-identity
        ├─ cc-agent-role          ← "update agent role X" loads ONLY this
        ├─ cc-agent-type
        ├─ cc-skill
        ├─ cc-sop
        ├─ cc-model-config
        ├─ cc-schedule
        ├─ cc-data-type
        ├─ cc-decision-tool
        ├─ cc-decision-model-provider
        ├─ cc-agent-client
        ├─ cc-agent-api-key
        ├─ cc-mcp-server
        ├─ cc-mcp-session
        ├─ cc-mcp-tool-discovery   (read-only)
        ├─ cc-notification
        ├─ cc-api-integration
        ├─ cc-permission
        ├─ cc-system-config
        ├─ cc-observation          (dashboard metrics / execution history, read-only)
        └─ cc-tenant               (settings / members / invitations / IdP)
```

Each `cc-<module>` skill binds **only** that module's management tools (create/get/list/
update/revoke as the family exposes). The 4 meta tools (`invoke_management_tool`,
`get_management_tool_schema`, `list_management_tools`, `search_assistant_knowledge`) and
`human_intervene` stay **always-bound** in the assistant's toolset (they are the
progressive-disclosure surface, unchanged).

### A.2 Module → tool mapping (authoritative)

Derived from `SystemToolRegistry.get_management_tool_names()` (109 execution tools). Exact
mapping lives in the seeder constant so it can never drift from the registry (the seeder
asserts every execution tool is bound to exactly one module skill, and every module skill
binds only registry-known tools).

### A.3 SOP routing content (what the assistant reads)

The SOP `instructions` is a compact routing table, e.g.:

```
Route the request to ONE module skill, then load it with load_skill and act.

- Agent identity / role / type / skills / SOPs / model configs / schedules /
  data types / decision tools / decision-model providers / clients / api keys
  → cc-agent-identity / cc-agent-role / cc-agent-type / cc-skill / cc-sop /
    cc-model-config / cc-schedule / cc-data-type / cc-decision-tool /
    cc-decision-model-provider / cc-agent-client / cc-agent-api-key
- MCP servers / sessions / tool discovery → cc-mcp-server / cc-mcp-session / cc-mcp-tool-discovery
- Notifications → cc-notification
- API integrations → cc-api-integration
- Permission policies / user roles → cc-permission
- System configuration → cc-system-config
- Dashboard metrics / execution history → cc-observation (read-only, no confirmation)
- Tenant settings / members / invitations / identity provider → cc-tenant
```

This is **small (~0.5–1k tokens)** and is the only SOP content injected (bound-SOP
instructions stay fully injected per the existing convention).

### A.4 Assistant context changes

- The assistant binds the **SOP** (not the giant skill). `_build_binding_content` already
  injects bound-SOP instructions + a skills catalog; the catalog now lists the module
  skills (summaries only) instead of one 114-tool skill.
- `_build_binding_content` must **stop** offering a "load_skill me" line for skills whose
  tools are `cc____` management tools when a routing SOP is present (otherwise the model
  can still `load_skill` a module skill — that's fine and desired — but it must never
  `load_skill` the retired 114-tool skill).
- `ASSISTANT_SYSTEM_INSTRUCTION` is trimmed: the reference facts that now live in the SOP
  routing table and `search_assistant_knowledge` are removed (the low-priority prompt trim
  becomes partially subsumed here).

### A.5 Seeder changes (`AssistantSeeder`)

Idempotently seed, per tenant (invisible, `is_system`):

1. The **module skills** (`cc-<module>`) + their `SkillToolBinding`s.
2. The **routing SOP** `control-center-management` + its `SopStep` rows
   (`skill_invocation` → each module skill).
3. Retire the legacy single skill row (and its 114 bindings) — see migration note.
4. The **cc agent role**, **cc agent identity**, and the **assistant AgentType**
   (`role_id`/`identity_id` set — Part B).

### A.6 Token impact

| Action today | Tokens | Action after | Tokens |
|---|---|---|---|
| `load_skill("control-center-management")` | ~45,822 | `load_skill("cc-agent-role")` | ~1,500 |
| system instruction / turn | ~4,524 | trimmed + routing SOP | ~2,000–2,500 |

---

## Part B — Role consistency + built-in/cc permission model

### B.1 CC assistant becomes a normal agent

Seed, per tenant (all `is_system`, invisible):

- `AgentRole` **`cc-assistant`** (new `is_system` flag) — grants the `control-center-management`
  SOP (`AgentRoleSOP`). The SOP's `skill_invocation` steps make every `cc-<module>` skill
  visible/loadable to the role (same mechanism as any SOP-composed role).
- `AgentIdentity` **`cc-assistant`** (`identity_kind = built_in` — already supported by
  `identity_service.create_builtin_identity`). Token-free, provider-free.
- `AgentType` **`control-center-assistant`** now sets `role_id` + `identity_id` (instead of
  being role-less), and drops the direct `AgentTypeSkillBinding` to the retired giant skill.

This removes the role-less branch in `agent_data.py` and the `_resolve_actor` "has no role"
failure: the assistant now resolves tools through the **same** role→SOP→skill visibility
path as every other agent.

**Meta tools must become always-injected, not role-less-branch-only.** Today
`agent_data.py` adds the 4 meta tools + `human_intervene` only in the role-less branch
(lines ~831-839). Once the assistant has a role, that branch is skipped — so the meta tools
must be added unconditionally in `get_agent_context`, exactly like `SKILL_DISPATCHER_TOOL_NAMES`
(`load_skill`/`use_skill_tool`, lines ~954-957) and the inherent tools. Without this, a
role'd assistant loses `invoke_management_tool`/`list_management_tools`/etc.

### B.2 Routing via Communication Hub as MCP

`cc____` tools already route CH→CC through `get_cc_endpoint_map` (the meta tools carry
`cc_endpoint_path`). With a real role + skill grants, an **external agent** can be granted
the `cc-assistant` role (or individual `cc-<module>` skills) and interact with CC for
management **through CH as MCP**, exactly like any other MCP-backed capability. No new
transport — the seeder just makes the grant surface available.

### B.3 Component classification (`builtin_kind`)

One shared, **nullable** enum on every seeded entity:

```
BuiltinKind: "system" | "control_center"     (NULL = user-defined)
```

- `system`         = built-in, open (Utility + Decision MCPs and their related skills/SOPs/roles).
- `control_center` = built-in, restricted (Control Center MCP + the cc-assistant role / routing SOP / module skills).
- `NULL`           = user-defined (existing behaviour).

`builtin_kind IS NOT NULL` is the single "this is a built-in component" predicate — extensible:
adding a future built-in kind is a new enum value, never a schema change.

**Entity rename (stop "system" overloading):** the **System** MCP entity becomes **Utility**,
and the `system____` tool namespace is hard-renamed `utility____` (no legacy alias).
**Decision** is unchanged. The three built-in MCP entities are therefore **Utility**,
**Decision**, **Control Center** — the first two are `builtin_kind=system`, the last is
`builtin_kind=control_center`.

| Entity | Column | Mapping |
|---|---|---|
| `McpServer` | `builtin_kind` | slug `utility`/`decision` → `system`; slug `cc` → `control_center`; else NULL |
| `Skill` | `builtin_kind` (keep `is_system`) | `cc-<module>` → `control_center`; other system skills → `system` |
| `Sop` | `is_system` (new) + `builtin_kind` | routing SOP → `control_center`; other system SOPs → `system` |
| `AgentRole` | `is_system` (new) + `builtin_kind` | `cc-assistant` → `control_center`; other built-in roles → `system` |

`builtin_kind IS NOT NULL` replaces `is_system` as the "system-seeded / not user-editable"
badge; `is_system` is retained as a derived convenience flag during rollout.

### B.4 read (view) / execute (invoke) permission model

Reuse the existing **`read`** action for "view" and the existing **`execute`** action for
"invoke / test" — no new action names, consistent with `integration::mcp_hub`. Two resource
types, both registered in **both** backends (`resource_types.py`) and frontend
(`resourceTypes.ts`) per the manifest convention.

| Resource type | Actions | Meaning | Default grant |
|---|---|---|---|
| `integration::system_mcp` (new) | `read`, `execute` | `read` = see Utility/Decision MCPs + tools; `execute` = invoke/test | **Agent Manager** (and above) |
| `integration::control_center` | add `execute` (keep `read` = view, `manage` = config) | `read` = see cc entity + tools; `execute` = invoke cc tool; `manage` = config grants | **Tenant System Admin only** |

Enforcement points (both ends, deny-by-default):

1. **MCP integration page (list/get server, list tools):** show Utility/Decision entities
   only to `integration::system_mcp:read` holders; show the cc entity only to
   `integration::control_center:read` holders (extends the existing `_gate_cc_server`).
2. **"Test tool" action:** requires the matching `execute` (`system_mcp:execute` /
   `control_center:execute`).
3. **Skill/SOP tool-selection picker:** a `builtin_kind` tool is selectable only when the
   caller holds **both** `read` **and** `execute` for that kind; `cc____` tools additionally
   require `control_center` `read`+`execute`. Role/SOP/Skill lists apply the same filter to
   their own `builtin_kind`.
4. **Runtime dispatch (CH→CC tool call):** the existing management-tool path already
   re-authorizes per invocation against the **user's** permissions — extend it so `cc____`
   execution tools require `control_center:execute` and built-in tools require
   `system_mcp:execute`.

Net effect:

- **system** (`utility____`, `decision____` — incl. decision tools) → open to normal
  Agent Manager (read + execute).
- **control_center** (`cc____` + `cc-assistant` role / routing SOP / module skills) →
  restricted to the highest-power role (Tenant System Admin).

### B.5 Seeded components are invisible by default

- List endpoints for skills/SOPs/agent-roles/agent-types filter out `builtin_kind IS NOT NULL`
  rows unless the caller holds the matching `read` permission. The cc entity is already hidden
  from the MCP list without `control_center:read`; the same pattern extends to the `system` kind.
- The `cc-assistant` role/identity and the routing SOP + module skills are
  `builtin_kind = control_center`, so they are **not** shown in the ordinary management UI,
  editable, or deletable (mirrors the existing `Skill.is_system` / `AgentType.is_system` protection).

---

## Schema changes (summary)

1. `McpServer.builtin_kind` (nullable enum `system` | `control_center`) — backfilled from slug.
2. `Skill.builtin_kind` (nullable enum).
3. `Sop.is_system` (bool) + `Sop.builtin_kind` (nullable enum).
4. `AgentRole.is_system` (bool) + `AgentRole.builtin_kind` (nullable enum).
5. Resource-type manifest: add `execute` to `integration::control_center`; add new
   `integration::system_mcp` (`read` + `execute`) — mirrored in
   `frontend/src/constants/resourceTypes.ts`.
6. Hard rename `system____` → `utility____` (registry slug, `McpTool` rows, CH routing,
   frontend, SDKs, tests — no legacy alias) + entity "System" → "Utility".
7. Migration to retire the legacy `control-center-management` skill + its 114 bindings and
   re-point the assistant's binding to the new SOP (data-preserving; per-tenant).

## Deferred / low-priority (logged, not in this change)

1. Fix `cc____` meta-tool routing so it never hits the role-requiring MCP proxy
   (subsumed by Part B.1 — the assistant gets a role — but keep a regression test).
2. Fix `_log_skill_event` FK violation for sessionless conversational turns (skip up-front).
3. Trim `ASSISTANT_SYSTEM_INSTRUCTION` (~4.5k → ~2k) — partially subsumed by A.4.
4. Set `guardrail_token_budget` on the assistant + clarify per-turn vs per-session naming.
5. Document the `cumulative_iterations > max_iterations` off-by-one semantics.

## Resolved decisions

1. **Module granularity** → 21 fine-grained module skills (one per resource family).
2. **Permission actions** → reuse existing `read` (view) + `execute` (invoke); no new action names.
3. **Classification enum** → `builtin_kind` (nullable), values `system` | `control_center`;
   `builtin_kind IS NOT NULL` ⇒ built-in (extensible to future built-in kinds).
4. **Resource types** → new `integration::system_mcp` (`read`+`execute`, open); add `execute`
   to `integration::control_center` (restricted).
5. **Naming** → "System" MCP entity renamed **Utility**; `system____` → `utility____` hard
   rename (no alias); `decision` unchanged; `decision____` → `system` kind.

## Open decisions

1. **`is_system` vs `builtin_kind` coexistence** — keep `is_system` as a derived read-only
   flag during rollout, or migrate it out entirely after `builtin_kind` lands.
2. **`utility____` migration sequencing** — the hard rename spans registry, DB rows, CH
   routing, frontend, SDKs and tests; confirm it ships as one atomic migration vs. a
   staged deploy with a short dual-write window.
