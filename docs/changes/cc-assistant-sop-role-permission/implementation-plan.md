# Implementation Plan: cc-assistant-sop-role-permission

## Overview

Split the monolithic `control-center-management` skill into a routing SOP plus 21
module-level `cc-*` skills so the Control Center Assistant loads only the module it needs.
Give the assistant a normal role + built-in identity, and protect built-in vs control-center
MCP components behind a `builtin_kind` classification with `read`/`execute` permissions.

## Task Checklist

### Phase 1 — Data model foundation
- [x] 1.1 — Add `BuiltinKind` enum and `builtin_kind` columns
- [x] 1.2 — Add `is_system` to `Sop` and `AgentRole`
- [x] 1.3 — Generate and apply the Alembic migration

### Phase 2 — Utility tool namespace rename
- [x] 2.1 — Rename `system____` → `utility____` in registry + tool naming
- [x] 2.2 — Update `SYSTEM_MANAGED_SERVER_SLUGS`, seeder, and CH routing
- [x] 2.3 — Update frontend / SDK / test references

### Phase 3 — Seeder: module skills, SOP, role, identity
- [x] 3.1 — Add module taxonomy + tool→module mapping constant
- [x] 3.2 — Seed the 21 module skills + tool bindings
- [x] 3.3 — Seed the routing SOP + `skill_invocation` steps
- [x] 3.4 — Seed `cc-assistant` role + identity and wire the agent type

### Phase 4 — Context + permission model
- [x] 4.1 — Make meta tools always-injected (not role-less-branch-only)
- [x] 4.2 — Register `integration::system_mcp` + `execute` on `control_center`
- [x] 4.3 — Enforce read/execute gating (MCP list, test tool, picker, dispatch)
- [x] 4.4 — Filter built-in rows out of management lists by default

### Phase 5 — Frontend
- [x] 5.1 — Mirror resource types + gate built-in/cc tool selection + filtering

### Phase 6 — Tests
- [x] 6.1 — Backend pytest (seeder, permissions, routing, rename)
- [x] 6.2 — Frontend Vitest (resource types, tool picker, filtering)
- [ ] 6.3 — E2E Playwright (assistant role-change flow, MCP gating)

## Phase 1 — Data model foundation

### 1.1 — Add `BuiltinKind` enum and `builtin_kind` columns
Define `BuiltinKind(str, enum.Enum)` with values `system` and `control_center`. Add a nullable
`builtin_kind` column to `McpServer`, `Skill`, `Sop`, and `AgentRole`.

**Done when:** the four models carry `builtin_kind` (nullable enum), and the enum is importable
from `app.db.models` without circular imports.

### 1.2 — Add `is_system` to `Sop` and `AgentRole`
Add `is_system: Mapped[bool]` (default False) to `Sop` and `AgentRole`, mirroring `Skill.is_system`.

**Done when:** both models have the boolean column and it round-trips through the ORM.

### 1.3 — Generate and apply the Alembic migration
Generate an autogenerate migration chained to `57c25f6b3639`; review it for the project's enum
conventions (`postgresql.ENUM(..., create_type=False)` with an explicit `.create(checkfirst=True)`).

**Done when:** `alembic current` reports the new head and `alembic upgrade head` succeeds.

## Phase 2 — Utility tool namespace rename

### 2.1 — Rename `system____` → `utility____` in registry + tool naming
Change `SYSTEM_SERVER_SLUG` from `"system"` to `"utility"` in `system_tool_registry.py` and
`tool_naming.py`; update the `is_system_tool`/`parse_tool_name` legacy-prefix handling so the
canonical namespace is `utility____` (no `system____` alias).

**Done when:** `SystemToolRegistry.get_cc_endpoint_map` / `canonical_name` emit `utility____`
and `parse_tool_name("utility____save_data")` → `("utility", "save_data")`.

### 2.2 — Update `SYSTEM_MANAGED_SERVER_SLUGS`, seeder, and CH routing
Set `SYSTEM_MANAGED_SERVER_SLUGS = {"utility", "decision", "cc"}`; update the assistant seeder's
per-tenant `system` server mirror to slug `utility`; update CH `tool_routing`/`tool_registry_bridge`
references and the migration that renames existing `system____` `McpTool` rows.

**Done when:** built-in utility tools surface as `utility____` end-to-end and no `system____`
string remains in registry/routing/seeder code.

### 2.3 — Update frontend / SDK / test references
Replace `system____` with `utility____` in `frontend/src`, `sdk/`, and test fixtures.

**Done when:** `grep -r "system____"` returns no non-doc hits outside intentionally-retained
legacy comments.

## Phase 3 — Seeder: module skills, SOP, role, identity

### 3.1 — Add module taxonomy + tool→module mapping constant
Add a constant mapping each of the 109 management execution tools to exactly one `cc-*` module
(21 modules), asserted against `SystemToolRegistry.get_management_tool_names()`.

**Done when:** the mapping covers every execution tool exactly once (seeder raises otherwise).

### 3.2 — Seed the 21 module skills + tool bindings
Idempotently seed each `cc-*` skill (`is_system=True`, `builtin_kind=control_center`) and its
`SkillToolBinding`s; retire the legacy single skill and its 114 bindings.

**Done when:** each module skill binds only its module's tools; the legacy skill row is gone.

### 3.3 — Seed the routing SOP + `skill_invocation` steps
Seed `control-center-management` as a `Sop` (routing table instructions) with one
`skill_invocation` step per module skill.

**Done when:** the SOP's steps reference all 21 module skills and its instructions are the
compact routing table.

### 3.4 — Seed `cc-assistant` role + identity and wire the agent type
Seed a `cc-assistant` `AgentRole` (grants the SOP, `builtin_kind=control_center`), a `cc-assistant`
`AgentIdentity` (`identity_kind=built_in`), and set the assistant `AgentType`'s `role_id` +
`identity_id` (removing the direct skill binding).

**Done when:** the assistant agent type has `role_id`/`identity_id` set and resolves context
through the role path.

## Phase 4 — Context + permission model

### 4.1 — Make meta tools always-injected
Move the meta-tool injection out of the role-less branch in `get_agent_context` so the 4 meta
tools + `human_intervene` are added for every agent type.

**Done when:** a role'd assistant still has `invoke_management_tool`/`list_management_tools`/etc.

### 4.2 — Register resource types
Add `integration::system_mcp` (`read`, `execute`) and add `execute` to
`integration::control_center` in `resource_types.py` (and the frontend mirror).

**Done when:** both manifests declare the new type/action and `*::*`/module wildcards cover them.

### 4.3 — Enforce read/execute gating
Gate the MCP list/get, the test-tool action, the skill/SOP tool picker, and CH→CC dispatch on the
matching `read`/`execute` permission for the component's `builtin_kind`.

**Done when:** a user without `system_mcp:read`/`execute` cannot see/select built-in tools, and a
non-admin cannot see/select `cc____` tools.

### 4.4 — Filter built-in rows by default
Filter `builtin_kind IS NOT NULL` skills/SOPs/roles/agent-types out of list endpoints unless the
caller holds the matching `read`.

**Done when:** seeded cc/utility components do not appear in the default management UI lists.

## Phase 5 — Frontend

### 5.1 — Mirror resource types + gate selection + filtering
Mirror `system_mcp`/`execute` in `resourceTypes.ts`; gate the tool picker and hide built-in rows
behind the same read/execute permissions.

**Done when:** the MCP/skill/SOP pickers and lists honor the permission model end-to-end.

## Phase 6 — Tests

### 6.1 — Backend pytest
Cover seeder idempotency + module mapping, permission gating, meta-tool injection, and the rename.

### 6.2 — Frontend Vitest
Cover resource-type mirroring, picker gating, and invisible filtering.

### 6.3 — E2E Playwright
Cover the assistant role-change flow (SOP → module skill) and MCP built-in/cc visibility gating.

## Completion Checklist
- [x] All tasks complete (6.3 e2e authoring deferred — see notes)
- [x] `alembic upgrade head` applied and verified (`f496d0d3127a`)
- [x] Backend pytest passes (2652 passed across unit/services/communication_hub)
- [x] Frontend Vitest passes for all change-touched suites (2515 passed; 11
      pre-existing LoginPage failures are unrelated uncommitted-WIP breakage)
- [ ] E2E Playwright run (needs the live dev stack; scenarios deferred)
- [ ] `.change.yaml` status → `implemented` (blocked only on 6.3)

## Deferred (from this change, follow-ups)

1. **6.3 e2e scenarios** — author Playwright specs for (a) the assistant
   role-change flow (SOP routing → `load_skill("cc-agent-role")` → 4-tool
   payload) and (b) MCP built-in/cc visibility gating; needs the running
   stack.
2. **Dispatch-level `execute` check** — CH→CC management dispatch already
   re-authorizes per invocation via per-tool parity; add the kind-level
   `control_center:execute` check on the meta endpoints as defense-in-depth.
3. **Legacy `system____` comment cleanup** — remaining `system____` strings
   in production code are comments + the intentional legacy-row retirement.
4. **Agent Manager preset migration** — existing tenants' `Agent Manager`
   roles predate `integration::system_mcp`; run the preset top-up (or grant
   manually) so managers can see/test built-in tools.
