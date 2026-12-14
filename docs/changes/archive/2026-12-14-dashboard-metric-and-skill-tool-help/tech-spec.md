# Tech Spec: Dashboard MCP Metric & Skill Tool Help

## Technical Overview

The dashboard snapshot count for MCP servers filters out the platform-owned slugs (`SYSTEM_MANAGED_SERVER_SLUGS`: `system`, `decision`, `cc`) so only user-managed servers are counted. The skill editor's tool picker renders the tool name and, when a description exists, a shared help popover icon instead of an inline description.

## Component Breakdown

| Component | Responsibility |
|---|---|
| Dashboard metrics service | Count MCP servers with `slug NOT IN (system, decision, cc)`. |
| Skill editor tool picker | Name-only row + per-tool help popover; the icon stops propagation so the checkbox is not toggled. |
| Help popover | Shared `?` control (icon button + popover) already used by configuration screens. |

## API Changes

None. The dashboard response shape is unchanged; only the count value excludes built-ins.

## Data Access Patterns

- `dashboard_metrics_service` queries `McpServer` with a slug exclusion, under the existing tenant scope and permission check.
- The skill editor uses the tool catalogue already loaded for the picker.

## Error Handling & Failure Semantics

- No new failure modes. A missing description simply renders no icon.

## Rollout Strategy

Single release; no migration, no configuration.

## Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `DashboardMetricsService` | class | Snapshot counts; MCP count excludes system-managed slugs. | `backend/app/services/dashboard_metrics_service.py` |
| `SYSTEM_MANAGED_SERVER_SLUGS` | constant | Built-in entity slugs (`system`, `decision`, `cc`). | `backend/app/db/models/mcp_hub.py` |
| `SkillEditor` | component | Tool picker: name + help icon. | `frontend/src/components/agents/SkillEditor.tsx` |
| `HelpPopover` | component | Shared `?` popover. | `frontend/src/components/common/HelpPopover.tsx` |
