# PRD: Dashboard MCP Metric & Skill Tool Help

## Epic Overview

Two clarity defects. The dashboard's MCP server count includes the platform's built-in Control Center entity even though it is not a server the workspace added, so a workspace with no integrations shows "1 MCP" and then opens a page of three built-in entities. And the skill editor prints every tool's full description inline, making the tool picker long and hard to scan. This change counts only user-managed MCP servers and moves each tool description behind a per-tool `?` icon.

## Business Goals

- The dashboard MCP count matches the workspace's own integrations (built-ins never inflate it).
- Tool selection is scannable: names first, description on demand.
- No capability is lost; descriptions remain available.

## Acceptance Criteria

- A workspace with only built-in MCP entities shows **0** MCP servers on the dashboard.
- A workspace with user-managed servers counts exactly those.
- The skill editor's tool picker shows tool names only by default.
- Each tool with a description has an info icon; activating it shows that tool's description.
- Clicking the info icon does not toggle the tool's selection.
- Tools without a description show no icon.

## Out of Scope

- Changing what the MCP page displays for built-ins (they remain visible and labelled).
- Redesigning the skill editor beyond the tool list.
- Permission or data changes.

## Dependencies & Constraints

- Built-in MCP entities are identified by the system-managed slug convention (`system`, `decision`, `cc`).
- All copy goes through i18n; the description text is existing data.
