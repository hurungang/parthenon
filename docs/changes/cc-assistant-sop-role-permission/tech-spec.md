# Technical Specification: cc-assistant-sop-role-permission

## Component Breakdown

1. **Data model** — `BuiltinKind` enum + `builtin_kind` columns; `is_system` on `Sop`/`AgentRole`.
2. **Tool naming** — hard rename `system____` → `utility____`.
3. **Seeder** — module skills + routing SOP + `cc-assistant` role/identity.
4. **Context builder** — meta tools always-injected; role path for the assistant.
5. **Permissions** — `integration::system_mcp` (read/execute) + `control_center` execute.
6. **Frontend** — resource-type mirror + picker/list gating.

## API Changes

- `integration::control_center` gains the `execute` action.
- New `integration::system_mcp` resource type (`read`, `execute`).
- No new REST endpoints; existing list/get/test/tool-picker endpoints gain read/execute checks.

## Data Access Patterns

- Seeder writes are idempotent per tenant, `is_system` + `builtin_kind=control_center`.
- List endpoints filter `builtin_kind IS NOT NULL` unless the caller holds the matching `read`.
- Tool dispatch re-authorizes per invocation against the acting user's permissions.

## Code Reference Map

| Concern | File | Notes |
|---|---|---|
| `BuiltinKind` enum | `backend/app/db/models/mcp_hub.py` | new enum, imported by skills/agents |
| `McpServer.builtin_kind` | `backend/app/db/models/mcp_hub.py` | nullable, backfilled from slug |
| `Skill.builtin_kind` | `backend/app/db/models/skills.py` | nullable |
| `Sop.is_system` + `builtin_kind` | `backend/app/db/models/skills.py` | new columns |
| `AgentRole.is_system` + `builtin_kind` | `backend/app/db/models/agents.py` | new columns |
| `UTILITY_SERVER_SLUG` | `backend/app/services/agents/system_tool_registry.py` | `"utility"` (was `SYSTEM_SERVER_SLUG` = `"system"`) |
| `RESERVED_SERVER_NAMES` | `backend/app/services/agents/tool_naming.py` | `{utility, decision, cc}` |
| `SYSTEM_MANAGED_SERVER_SLUGS` | `backend/app/db/models/mcp_hub.py` | `{utility, decision, cc}` |
| Module taxonomy + mapping | `backend/app/services/agents/cc_module_taxonomy.py` | NEW — 21 modules, 109 tools |
| Assistant seeder | `backend/app/services/agents/assistant_seeder.py` | SOP/role/identity rewrite + legacy retirement |
| Meta-tool always-injected + lazy filter | `backend/app/api/v1/internal/agent_data.py` | `_is_lazy_skill_bound_tool`, role-SOP binding content |
| `load_skill` role-SOP resolution | `backend/app/api/v1/internal/skills_dispatch.py` | role-granted SOPs resolvable |
| Resource types | `backend/app/core/resource_types.py` | `system_mcp` + `execute` |
| MCP gating (view/execute) | `backend/app/api/v1/mcp_hub.py` | `_gate_cc_server`, `_require_builtin_execute`, listing filters |
| Skill tool-binding boundary | `backend/app/api/v1/skills.py` | `_validate_tool_ids` read+execute checks |
| Skill/SOP/role list filters | `backend/app/api/v1/skills.py`, `sops.py`, `agents.py` | `visible_builtin_kinds` / `filter_builtin_rows` |
| Visibility helpers | `backend/app/api/deps.py` | NEW — `visible_builtin_kinds`, `filter_builtin_rows` |
| Seeded role presets | `backend/app/services/tenancy/default_tenant_roles.py` | Agent Manager += `system_mcp` read+execute |
| Frontend mirror | `frontend/src/constants/resourceTypes.ts` | `system_mcp` + `execute` |
| Frontend naming | `frontend/src/utils/toolNaming.ts` | `utility` reserved slug + canonicalization |
| CH routing | `backend/app/communication_hub/api/internal/tool_routing.py` | utility namespace |
| Migration | `backend/alembic/versions/a4ee7228cdf0_*.py` | builtin_kind enum + columns |
| Migration | `backend/alembic/versions/f496d0d3127a_*.py` | system→utility hard rename |
