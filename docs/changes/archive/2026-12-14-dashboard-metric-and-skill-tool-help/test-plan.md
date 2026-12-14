# Test Plan: Dashboard MCP Metric & Skill Tool Help

## Test Strategy

Backend service test for the count filter; frontend component tests for the tool name/help behaviour. No E2E needed for these two surfaces.

## Coverage Areas

| Area | Why | Layer |
|---|---|---|
| MCP count excludes built-ins | The reported defect | Backend unit |
| MCP count keeps user servers | Avoid over-correcting to zero | Backend unit |
| Tool description hidden by default | Scannability | Frontend component |
| Help icon shows the description | No capability lost | Frontend component |
| Help click does not select the tool | Interaction correctness | Frontend component |

## Critical Scenarios (WHEN/THEN)

- **WHEN** a workspace has only `system`/`decision`/`cc`, **THEN** the dashboard MCP count is 0.
- **WHEN** a workspace has one user server plus built-ins, **THEN** the count is 1.
- **WHEN** the skill tool picker opens, **THEN** only tool names are shown.
- **WHEN** the user activates a tool's `?`, **THEN** that tool's description is shown.
- **WHEN** the `?` is clicked, **THEN** the tool's checkbox state is unchanged.

## Edge Cases & Risks

- A user server whose slug collides with a built-in slug is blocked by the MCP router's reserved slugs — no ambiguity.
- A tool with an empty description shows no icon.
- Long descriptions scroll inside the popover.

## Acceptance Criteria Checklist

- [ ] Built-ins excluded from the dashboard count
- [ ] User servers counted
- [ ] Names-only tool list
- [ ] Per-tool help shows the description
- [ ] Help click does not toggle selection

## Test File References

| Concern | Test file |
|---|---|
| MCP count filter | `backend/tests/test_dashboard_metrics_service.py` |
| Tool help behaviour | `frontend/src/__tests__/SkillEditor.toolHelp.test.tsx` |
