# Data Model: cc-assistant-sop-role-permission

Technology-agnostic entity/field changes. No SQL, no ORM code.

## New Entities

### `BuiltinKind` (enum, shared)
- `system` — built-in, open (Utility + Decision MCPs).
- `control_center` — built-in, restricted (Control Center MCP).
- (NULL on a column = user-defined)

## Modified Entities

```mermaid
erDiagram
    MCP_SERVER {
        uuid id
        string slug
        enum builtin_kind "system | control_center | NULL"
    }
    SKILL {
        uuid id
        string name
        boolean is_system
        enum builtin_kind "system | control_center | NULL"
    }
    SOP {
        uuid id
        string name
        boolean is_system
        enum builtin_kind "system | control_center | NULL"
    }
    AGENT_ROLE {
        uuid id
        string name
        boolean is_system
        enum builtin_kind "system | control_center | NULL"
    }
```

- `MCP_SERVER.builtin_kind`: slug `utility`/`decision` → `system`; slug `cc` → `control_center`.
- `SKILL.builtin_kind`: `cc-*` module skills → `control_center`; other system skills → `system`.
- `SOP.builtin_kind`: routing SOP → `control_center`; other system SOPs → `system`.
- `AGENT_ROLE.builtin_kind`: `cc-assistant` → `control_center`; other built-in roles → `system`.
- `builtin_kind IS NOT NULL` ⇒ built-in component.

## Relationship Cardinality

```mermaid
erDiagram
    SOP ||--o{ SOP_STEP : contains
    SOP_STEP }o--|| SKILL : skill_invocation
    AGENT_ROLE ||--o{ AGENT_ROLE_SOP : grants
    AGENT_ROLE_SOP }o--|| SOP : references
    AGENT_TYPE }o--|| AGENT_ROLE : assigned
    AGENT_TYPE }o--|| AGENT_IDENTITY : bound
```

- The routing SOP's `skill_invocation` steps reference the 21 `cc-*` module skills.
- The `cc-assistant` role grants the routing SOP (not each skill directly); the SOP steps
  surface the module skills to the role.

## Schema File References

- `backend/app/db/models/mcp_hub.py` — `BuiltinKind`, `McpServer.builtin_kind`, `SYSTEM_MANAGED_SERVER_SLUGS`.
- `backend/app/db/models/skills.py` — `Skill.builtin_kind`, `Sop.is_system`, `Sop.builtin_kind`.
- `backend/app/db/models/agents.py` — `AgentRole.is_system`, `AgentRole.builtin_kind`.
- Migration: `backend/alembic/versions/` (chained to `57c25f6b3639`).
