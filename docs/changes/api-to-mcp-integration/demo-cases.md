# Demo Cases: api-to-mcp-integration
<!-- Curated representative scenarios for product demo -->
<!-- Use with: /demo-app --cases docs/changes/api-to-mcp-integration/demo-cases.md -->

## Grep Patterns
<!-- One Playwright test title per line (must match the test's describe + test name exactly) -->
<!-- demo-app reads these lines and joins them into a --grep regex -->
- API Integrations — mocked flows > lists integrations with counts, status chips and active-version indicators
- API Integrations — mocked flows > create → initial import → curate → sessions → activate
- API Integrations — mocked flows > operation catalogue toggles exposure in place without creating a version and reports preserved bindings
- API Integrations — mocked flows > upgrade compare → save new version → Not now → activate v2 → rollback to v1
- API Integrations — mocked flows > editing an active integration updates the current version in place and never replaces the spec
- API Integrations — mocked flows > deletes an integration with an impact warning and refreshes the list
- Skill tool picker — mocked flows > search, owner filter, grouping, description toggle, bulk selection and unavailable bound tools

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
|---|---------|---------------|-----------|-----------|
| 1 | API integrations list | The admin list page with integration counts, Active/Draft status chips, active-version indicators, catalogue exposure counts and row actions. | `e2e/tests/api-integrations.spec.ts` | lists integrations with counts, status chips and active-version indicators |
| 2 | Create wizard (full flow) | End-to-end creation: basic info and slug tool-name preview, OpenAPI import as version 1, curating exposure and description, adding an API-key session without leaking the secret, and activating with confirmation. | `e2e/tests/api-integrations.spec.ts` | create → initial import → curate → sessions → activate |
| 3 | Catalogue exposure toggle | Opening an active integration's catalogue and toggling operations in place — immediate availability message, preserved tool name/bindings, no new version created. | `e2e/tests/api-integrations.spec.ts` | operation catalogue toggles exposure in place without creating a version and reports preserved bindings |
| 4 | Version upgrade & rollback | Upgrading from a newer spec: changed-only comparison, saving version 2, declining activation (v1 stays active), activating v2, then rolling back to v1 from the versions list. | `e2e/tests/api-integrations.spec.ts` | upgrade compare → save new version → Not now → activate v2 → rollback to v1 |
| 5 | Edit active integration | Editing an active integration: read-only specification snapshot with an Upgrade entry, in-place curation toggle, and saving changes without creating a version or reactivating. | `e2e/tests/api-integrations.spec.ts` | editing an active integration updates the current version in place and never replaces the spec |
| 6 | Delete integration | Deleting an integration with an impact warning (exposed tools, sessions/credentials, reusable slug) and the list refreshing automatically to the empty state. | `e2e/tests/api-integrations.spec.ts` | deletes an integration with an impact warning and refreshes the list |
| 7 | Skill tool picker | Selecting tools for a skill across MCP and API sources: grouping with kind badges, search/owner filter, description reveal, bulk select respecting locked unavailable bound tools, and selection confirmation. | `e2e/tests/skill-tool-picker.spec.ts` | search, owner filter, grouping, description toggle, bulk selection and unavailable bound tools |
