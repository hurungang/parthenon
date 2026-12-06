# Agent UI Test Plan

## Scope

Covers frontend UI tests for agent navigation structure, `AgentTypeDetailsDialog`, agent executions filtering, and role/identity view dialogs. Backend engine logic, CRUD API operations, session lifecycle, and execution log rendering are covered in `agent-engine-test-plan.md`.

---

## Critical Scenarios

- **WHEN** the "AI Agent" sidebar group renders, **THEN** all five child links appear in order and the group defaults to expanded.
- **WHEN** a user navigates to `/agents/instances`, **THEN** the legacy URL redirects to `/agents/executions`.
- **WHEN** a user clicks an agent type row, **THEN** the details dialog opens with the Details tab (index 0) reset; **WHEN** a row action button is clicked, **THEN** the dialog does not open.
- **WHEN** an agent type has a null `role_id` or `identity_id`, **THEN** the Role/Identity columns render a placeholder and the name links are non-clickable.
- **WHEN** a binding is orphaned by a role switch, **THEN** a warning banner lists the orphaned items and "Remove All" clears them.

---

## Coverage Areas

### 1. Navigation Menu Structure

**What is tested:**
- "AI Agent" collapsible group present in sidebar with all five child links in the correct order
- Each child link routes to its correct path
- Group defaults to expanded on first render
- Group header highlights when any child route is active; active child item highlighted individually
- Collapse/expand toggle behavior within a session
- Legacy `/agents/instances` URL redirects to `/agents/executions`

**Acceptance criteria:**
- All five child links present in order: Agent Roles (`/agents/roles`), Agent Identities (`/agents/identities`), Agent Types (`/agents`), Agent Executions (`/agents/executions`), Agent Logs (`/conversations`)
- Exactly one child item highlighted at any time
- AI Agent group header highlighted when any child route is active
- `/agents/instances` redirect resolves without error

**Test files:**
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Full navigation structure: link routing, active highlighting, group collapse/expand, legacy redirect

---

### 2. Agent Roles and Agent Identities Navigation

**What is tested:**
- "Agent Roles" and "Agent Identities" menu items present in the AI Agent group
- Navigation to each page via the sidebar menu
- Active state highlighting for each route
- AI Agent group header highlighted when on Agent Roles or Agent Identities route

**Acceptance criteria:**
- Clicking "Agent Roles" navigates to the Agent Roles page and highlights that menu item
- Clicking "Agent Identities" navigates to the Agent Identities page and highlights that menu item
- Direct navigation to `/agents/roles` or `/agents/identities` activates the corresponding menu item and the group header

**Test files:**
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Agent Roles and Agent Identities navigation and active state
- [frontend/src/__tests__/AgentRoleListPage.test.tsx](../../../../frontend/src/__tests__/AgentRoleListPage.test.tsx) — Agent Roles page rendering
- [frontend/src/__tests__/AgentIdentityListPage.test.tsx](../../../../frontend/src/__tests__/AgentIdentityListPage.test.tsx) — Agent Identities page rendering

---

### 3. Agent Types Table — Role and Identity Columns

**What is tested:**
- "Role" column displays the role name for each agent type
- "Identity" column displays the identity name for each agent type
- Columns show the human-readable name, not a raw ID or technical key
- Null role or identity renders a dash or placeholder, not a crash or blank render

**Acceptance criteria:**
- Role column present; shows role name, or dash/placeholder when `role_id` is null
- Identity column present; shows identity name, or dash/placeholder when `identity_id` is null
- No render error on agent types without role or identity assignments

**Test files:**
- [frontend/src/__tests__/AgentManagementPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPage.test.tsx) — Role and Identity column rendering; null state placeholders
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Agent Types table column smoke (names visible, no crash)

---

### 4. Agent Type Details Dialog

**What is tested:**
- Dialog opens when an agent type row is clicked; row action buttons (Edit, Launch, Plan Preview) do not open dialog
- Tab state resets to Details (index 0) on every open; stale state from prior render does not carry over
- Details tab: all configured fields displayed; role and identity names are clickable links that open view dialogs without navigating away; links are non-clickable when `role_id` or `identity_id` is null
- Plan Preview tab: plan steps and topology rendered when plan exists; explicit **Generate plan** empty state when no plan exists (nothing is authored by opening the tab or by saving the agent); blocked-with-reason state + System Config shortcut when the workspace authoring model is unusable; stale banner that only offers regeneration; `412` failure renders its reason while the last successful plan stays visible; conversational agents get no generate/regenerate affordance, only the explanation
- Execution Logs tab: recent sessions fetched with a distinct React Query key (cache isolation); "View All Executions" closes dialog and navigates to `/agents/executions`
- Dialog shows `PermissionDeniedAlert` on 403; distinct error state on 404 or network failure
- Execution Logs tab error is isolated; Details and Plan Preview tabs unaffected
- Parent table refreshes automatically when dialog closes (no page reload required)

**Acceptance criteria:**
- Row click opens dialog; row action button clicks do not
- Tab state always resets to Details on open
- Role/identity name links open view dialogs inline; non-null check prevents clickable link when value is absent
- Parent Agent Types table shows updated data after dialog close without a page reload

**Test files:**
- [frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx](../../../../frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx) — Dialog rendering, tab switching, field display, error states, `stopPropagation` on action buttons
- [frontend/src/__tests__/AgentManagementPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPage.test.tsx) — Row click → dialog open; parent table refresh on dialog close
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Full dialog interaction: open, tab navigation, view dialog launch, close and table refresh

---

### 5. Role and Identity View Dialogs

**What is tested:**
- Role view dialog opens when the role name link is clicked in the Details tab
- Identity view dialog opens when the identity name link is clicked in the Details tab
- Both dialogs contain an "Edit" button that switches the dialog to edit mode
- Edit button is hidden or disabled for users without edit permissions
- All three dialog widths (`AgentTypeDetailsDialog`, role view, identity view) match `PlanPreviewModal`

**Acceptance criteria:**
- View dialogs open without navigating away from the agent type details context
- Edit button present and switches dialog to edit mode when clicked
- Edit button not visible to read-only users
- Dialog widths consistent with `PlanPreviewModal`

**Test files:**
- [frontend/src/__tests__/AgentRoleViewDialog.test.tsx](../../../../frontend/src/__tests__/AgentRoleViewDialog.test.tsx) — Role view dialog rendering, Edit button presence, edit mode switch
- [frontend/src/__tests__/AgentIdentityViewDialog.test.tsx](../../../../frontend/src/__tests__/AgentIdentityViewDialog.test.tsx) — Identity view dialog rendering, Edit button presence, edit mode switch
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Role and identity view dialog open/edit flows; dialog width assertions

---

### 6. Agent Executions Filtering

**What is tested:**
- Agent type dropdown populated from `useAgentTypes()` results
- Selecting an agent type passes `agent_type_id` as a query param to the sessions fetch
- React Query key includes `agentTypeId` to prevent cache collision with unfiltered page-level state
- Clearing the filter restores the unfiltered result set
- All page strings use "Executions" (not "Instances")
- `agentTypeId` prop pre-selects the dropdown when the component is embedded in the dialog

**Acceptance criteria:**
- Filter dropdown populated and functional
- Filter clears and restores correctly
- No "Instances" wording anywhere on the Agent Executions page

**Test files:**
- [frontend/src/__tests__/AgentInstanceDashboard.test.tsx](../../../../frontend/src/__tests__/AgentInstanceDashboard.test.tsx) — Dropdown population, filter application, cache key isolation, prop-controlled pre-selection, string assertions for "Executions"
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — Agent Executions filter interaction end-to-end

---

### 7. i18n Translation Keys

**What is tested:**
- All navigation and UI strings for agent features use `t()` with registered keys
- New keys present in `en.json`: `nav.aiAgent`, `nav.agentTypes`, `nav.agentExecutions`, `nav.agentLogs`, `nav.agentRoles`, `nav.agentIdentities`
- `agents.sessions.dashboardTitle` uses "Executions" wording
- `nav.agentInstances` removed or aliased; no leftover `t('nav.agentInstances')` calls in production code

**Acceptance criteria:**
- No hardcoded English strings in changed components
- No missing key warnings in browser console for agent nav items

**Test files:**
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — UI text assertions use i18n-resolved values; missing keys would surface as key-string labels

---

### 8. A2A Delegation Preview and Slug Validation

**What is tested:**
- Agent type create/edit form enforces slug-safe names with inline validation feedback
- Plan preview list includes `agent_delegation` steps from generated plan payload
- Topology preview renders delegated agent type nodes/edges
- Agent role edit dialog shows allowed delegated target agent type slugs

**Acceptance criteria:**
- Non-slug agent type name is rejected before save
- Plan preview and topology both show delegated agent type when present in plan payload
- Allowed delegated agent type slug list is visible in role edit dialog

**Test files:**
- [frontend/src/__tests__/AgentTypeForm.test.tsx](../../../../frontend/src/__tests__/AgentTypeForm.test.tsx) — slug-safe name validation behavior in agent type form
- [frontend/src/__tests__/TopologyDiagramRenderer.test.tsx](../../../../frontend/src/__tests__/TopologyDiagramRenderer.test.tsx) — delegated node/edge rendering in topology diagram
- [frontend/src/__tests__/PlanPreviewModal.test.tsx](../../../../frontend/src/__tests__/PlanPreviewModal.test.tsx) — plan step rendering including delegation step types
- [frontend/src/__tests__/AgentRoleDialog.test.tsx](../../../../frontend/src/__tests__/AgentRoleDialog.test.tsx) — role dialog delegated-target preview rendering
- [e2e/tests/agent-a2a-communication.spec.ts](../../../../e2e/tests/agent-a2a-communication.spec.ts) — end-to-end UI coverage for slug enforcement and delegation previews

---

### 9. Agent Type Guardrail Profile UI (add-agent-execution-guardrails)

**What is tested:**
- Guardrail editor remains collapsed by default in create/edit flows
- Guardrail section adapts by input type (conversational versus non-conversational)
- Token controls render using k-token presentation in editor and details surfaces
- Agent details dialog renders guardrail profile values for operator review

**Acceptance criteria:**
- Guardrail section is closed on first render and opens on explicit user action
- Conversational forms show conversational token-visibility controls and hide non-conversational token-enforcement controls
- Non-conversational forms show token-enforcement controls and token budget units
- Details dialog displays readable guardrail profile values, including token budget formatting

**Test files:**
- [frontend/src/__tests__/AgentTypeForm.test.tsx](../../../../frontend/src/__tests__/AgentTypeForm.test.tsx) — collapsed-by-default behavior and input-type-aware guardrail controls
- [frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx](../../../../frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx) — guardrail profile rendering and k-token formatting in details dialog
- [e2e/tests/agent-management.spec.ts](../../../../e2e/tests/agent-management.spec.ts) — guardrail controls visible in create/edit dialog flows
- [e2e/tests/agent-navigation.spec.ts](../../../../e2e/tests/agent-navigation.spec.ts) — details dialog guardrail section visibility and values

**Depth ceiling removed (remove-delegation-depth-cap):**
- Max Delegation Depth accepts a typed value above the former 32 ceiling in both the Agent Type form and the Agent Properties panel, submits it unchanged through draft composition, and advertises no `max`; the non-negative minimum remains.
- Other guardrail inputs (iterations, delegated steps, timeout, token budgets) keep their constraints and defaults.
- Test files: `frontend/src/__tests__/delegationDepthInputs.test.tsx` (form + panel inputs, depth 40), `frontend/src/__tests__/agentTypeToDraftComposition.test.ts` (depth 40 carried unchanged), `e2e/tests/delegation-depth-scoping.spec.ts` (create dialog + properties panel journeys).

---

### 10. Agent Type Form Default SOP Behavior (ai-assisted-workflow-authoring-for-sop-and-skill)

**What is tested:**
- Agent type form uses "Default SOP" terminology (legacy "Primary SOP" wording is not shown)
- Default SOP dropdown is visible for all input types (`none`, `typed`, `conversation`)
- Default SOP is required only for no-input agent types and optional for other input types
- Switching input type away from no-input does not clear an already-selected default SOP value
- Agent type payload preserves `primary_sop_id` for all input types; client-side validation enforces required-only-for-none behavior

**Acceptance criteria:**
- Default SOP label appears consistently in create and edit flows
- Required marker appears only when input type is `none`
- Existing selected SOP remains when input type changes
- Save payload includes `primary_sop_id` when selected, regardless of input type

**Test files:**
- [frontend/src/__tests__/AgentManagementPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPage.test.tsx) — Default SOP label coverage, required/optional behavior by input type, payload behavior for `primary_sop_id`

---

### 11. Model Configurations — Expanded Provider Dropdown

**What is tested:**
- Provider-type dropdown in the create/edit dialog lists all 12 providers with human-readable i18n labels; no hard-coded English strings in the component
- Each of the 12 providers renders a distinct chip colour on the list page; no two providers share a colour; compute coverage is machine-checked
- Full create → read → update → delete lifecycle for a new-provider config through the UI; parent table refreshes automatically after each dialog close without a manual page reload
- Edit dialog pre-populates display name, the correct provider in the dropdown, `api_base_url`, `enabled_models` chips, and the API-key placeholder (never the raw value)
- Provider-type change during edit (e.g. from `gemini` to `mistral`) persists and the chip colour and label update in the list page
- Delete confirmation dialog is in place; on confirm the row is removed; on cancel it remains
- Recreate after delete: an admin can create a new config with the same display name, same provider, and a fresh API key confirming true deletion
- Disable/enable toggle works for each new provider with the same cascade semantics as incumbent providers
- "Fetch Models" returns a non-empty list for each provider; failure degrades gracefully with the "no models returned" state
- API-key placeholder semantics: editing a config with a stored credential shows a placeholder; leaving the field unchanged preserves the stored credential; typing a new value replaces it; clearing the field explicitly removes the credential
- Dialog error pattern (`dialogError` state + `PermissionDeniedAlert`) is in place for all error paths (403, 409, 422, 500, network failure); errors appear inline in the dialog, not as silent failures
- i18n labels for all 8 new providers are present in `frontend/src/i18n/locales/en.json` under `agents.modelConfigs.providerLabels`; a missing key falls back gracefully to the raw provider key

**Acceptance criteria:**
- Dropdown lists exactly 12 providers in stable order; every label resolved through i18next `t()`
- Chip colours are machine-verified unique across all 12 keys; unknown key falls back to the `default` colour
- Create dialog inserts a row and closes without page reload; parent table updates automatically
- Edit dialog pre-populates all fields correctly including the placeholder never showing the raw key
- Provider-type change on update persists and chip colour updates in the list
- Delete confirm/cancel behaviour works; 409 deletes blocked by referencing AgentType
- Recreate after delete confirms true deletion
- Disable/enable toggle works with same semantics as incumbent providers
- "Fetch Models" returns models or shows the empty state on failure
- All dialogs follow the project's `dialogError` + `PermissionDeniedAlert` standard

**Test files:**
- [frontend/src/__tests__/ModelConfigDialog.test.tsx](../../../../frontend/src/__tests__/ModelConfigDialog.test.tsx) — dropdown lists 12 providers, create/edit/delete reload-free, edit pre-population, dialog error pattern, placeholder semantics, recreate after delete
- [frontend/src/__tests__/ModelConfigListPage.test.tsx](../../../../frontend/src/__tests__/ModelConfigListPage.test.tsx) — chip rendering for all 12 providers, chip-colour-uniqueness machine-check, parent table refresh, delete confirmation, reload-free behaviour
- [e2e/tests/agent-runtime.spec.ts](../../../../e2e/tests/agent-runtime.spec.ts) — `Model Config CRUD` block (mocked): list page chips, create/delete flows; `Real Backend Integration - Model Configurations` block: live backend round-trip, validates migration applied

---

### 12. Agent Type Binding Enforcement UI

**What is tested:**
- Binding list section renders with type badges (SOP/Skill), order numbers, add/remove/reorder controls
- Add-binding dropdown is role-scoped — only shows SOPs/skills accessible through the currently selected role; already-bound items hidden
- Add button disabled when no role is selected
- Save button disabled when no bindings exist
- Empty state hint text visible when no bindings are defined
- Orphan detection: switching role removes previously-bound items from role scope; warning banner appears listing orphaned items with "Remove All" button
- Per-item orphan visual: each orphaned binding row shows a warning border
- Duplicate binding prevention: attempting to add an already-bound SOP/Skill hides it from the dropdown
- 422 error responses from binding validation are displayed in the dialog via `PermissionDeniedAlert`

**Acceptance criteria:**
- Add-binding dropdown shows only role-accessible SOPs/skills; already-bound items are excluded
- Add button is disabled when role is null
- Save button is disabled when `sop_bindings.length === 0 && skill_bindings.length === 0`
- Empty state hint renders below the binding list when no entries exist
- Orphan warning banner appears when role change creates stale bindings; lists orphan SOP and skill names; "Remove All" clears them in one click
- Orphaned rows have a distinct visual treatment (warning border/background)
- 422 binding validation errors are caught and shown inline in the dialog

**Test files:**
- [frontend/src/__tests__/AgentTypeForm.test.tsx](../../../../frontend/src/__tests__/AgentTypeForm.test.tsx) — binding list rendering, add/remove/reorder, role-scoped dropdown, orphan detection, save button disabled, empty state, duplicate prevention
- [frontend/src/__tests__/AgentManagementPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPage.test.tsx) — 422 error display via dialog error handling
- [e2e/tests/agent-type-bindings-mocked.spec.ts](../../../../e2e/tests/agent-type-bindings-mocked.spec.ts) — full binding interaction: render, add, remove, reorder, save payload, orphan warning

---

### 13. Unified Topology Canvas in Agent Preview (unify-agent-topology-diagram)

**What is tested:**
- Agent preview (`AgentTypeDetailsDialog`) renders the canonical `PanelTopologyCanvas` instead of the old conversation-topology renderer — same zoned layout (Configuration / Capabilities / Tools zones), Communication Hub bar, and empty-slot placeholders as the management panel
- Pure mapping helper converts the read-only loaded agent type (identity, role, input schema, output data type, model, skills, SOPs, tools) into `AgentDraftComposition`; draft re-derived on agent switch with no stale nodes
- Data accuracy: node/edge content (role/identity/skill/SOP names, model labels, tool names + server slugs, composed-SOP skill trees) reflects the selected agent
- Zoom parity with the panel: limits 0.5×–3×, step factor 1.2, auto-fit at 1, zoom reset on fullscreen transitions
- Fullscreen behavior: toggle, Escape exit, nothing clipped within dialog constraints
- Node interaction: clicking a topology node opens the matching entity view dialog (role/identity/SOP/skill); Communication Hub bar and empty-slot placeholder clicks are safe no-ops
- Dirty-state suppression: preview passes `isDirty={false}` so the canvas dirty-state affordance renders neutral; `onNodeClick` is the only new optional `PanelTopologyCanvas` prop and is omitted by the panel (panel regression)
- Old conversation-topology path fully removed — no divergent diagram anywhere in the UI
- Permission handling: graceful permission error alert instead of an empty/broken diagram
- Localization: all visible text through i18n keys in all locales
- Out-of-scope renderer consumers (`AgentPlanContent`, `PlanPreviewModal`) unaffected

**Acceptance criteria:**
- Preview topology view is identical in layout, visuals, and interactions to the management panel
- Zoom in/out works in the preview with the same limits and step as the panel
- Preview content remains accurate per selected agent, including composed skills
- Management panel behavior unchanged — panel tests pass without behavioral edits
- No backend/API/DB changes; preview uses only its existing queries

**Test files:**
- [frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx](../../../../frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx) — unified canvas rendering, data accuracy, draft re-mapping, node-click entity views, permission-denied alert, dirty-state suppression
- [frontend/src/__tests__/agentTypeToDraftComposition.test.ts](../../../../frontend/src/__tests__/agentTypeToDraftComposition.test.ts) — draft mapping helper: pure mapping, composed SOP/bindings ordering, guardrail defaults, minimal agent type
- [frontend/src/__tests__/PanelTopologyCanvas.test.tsx](../../../../frontend/src/__tests__/PanelTopologyCanvas.test.tsx) — regression guards: optional `onNodeClick` forwarding, zoom/fullscreen/Escape unchanged
- [frontend/src/__tests__/AgentManagementPanelPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPanelPage.test.tsx) — management panel regression surface
- [frontend/src/__tests__/AgentPlanContent.test.tsx](../../../../frontend/src/__tests__/AgentPlanContent.test.tsx) — out-of-scope typed-plan branch regression
- [e2e/tests/agent-type-preview-topology.spec.ts](../../../../e2e/tests/agent-type-preview-topology.spec.ts) — preview shows the unified zoned panel canvas (hub bar, composed skill tree, ③ TOOLS zone, placeholders, no old "platform messaging" edge); zoom/fullscreen parity; node click opens entity view dialog; typed-agent regression
- [e2e/tests/agent-management-panel-topology.spec.ts](../../../../e2e/tests/agent-management-panel-topology.spec.ts) — panel topology regression plus preview-dialog tests asserting the unified canvas

---

### 14. Unified Agent I/O Contract — Agent Type Contract UI & Structured Launch (unified-agent-io-contract)

**What is tested:**
- Result type is an explicit choice (`text` / `markdown` / `json` / `typed`); `typed` enables and requires the output data type slot; selecting a non-typed result type clears/disables the output data type instead of silently converting.
- The input slot is a **data type** selection (replacing the free-text input schema) and is offered only for non-conversational agent types.
- Conversational agents show a fixed "Markdown — automatic" result type with no result-type or data-type selector.
- A legacy `auto` row opens as `text` (task) or `markdown` (conversational) with a legacy note; `auto` is not offered for new or edited saves; saving with an explicit value leaves other stored fields untouched.
- In-dialog contract preview: input and output schemas are previewed read-only inside the agent type dialog with the same fields, types, allowed values, required/list markers and one-level child expansion as the registry; changing the selection updates it immediately with no navigation.
- Structured input entry at launch: an input contract yields a form with nested child groups, repeatable list rows (add/remove), enum/date/number/boolean controls; required-field and modelled-rule violations block submission and start no run; agents without a contract and conversational agents keep the existing entry.
- Rejection messages name the field to fix and are identical on form, REST and assistant-managed paths.

**Acceptance criteria:**
- `typed` without an output data type cannot be saved; a data type cannot be attached to a non-typed result type.
- Conversational agent types expose no result-type or data-type selector and cannot be saved with any other type.
- Preview fidelity and refresh match the registry; preview is read-only.
- Invalid structured input starts no execution; a valid one submits N separate child records, not a delimited string.

**Test files:**
- [frontend/src/__tests__/AgentTypeForm.test.tsx](../../../../frontend/src/__tests__/AgentTypeForm.test.tsx) — result-type radios, typed↔data-type invariants, conversational fixed markdown, legacy `auto`, inline errors
- [frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx](../../../../frontend/src/__tests__/AgentTypeDetailsDialog.test.tsx) — in-dialog contract preview and refresh-on-selection-change
- [frontend/src/__tests__/StructuredInputForm.test.tsx](../../../../frontend/src/__tests__/StructuredInputForm.test.tsx) — derived form, passenger-style child rows, typed controls, required/adult rule, large lists
- [frontend/src/__tests__/AgentSessionLaunchDialog.test.tsx](../../../../frontend/src/__tests__/AgentSessionLaunchDialog.test.tsx) — structured form vs free prompt vs conversational entry; invalid submit blocked
- [frontend/src/__tests__/AgentManagementPage.test.tsx](../../../../frontend/src/__tests__/AgentManagementPage.test.tsx) — list-level result-type/data-type display and save path
- [e2e/tests/unified-io-contract.spec.ts](../../../../e2e/tests/unified-io-contract.spec.ts) — agent contract form, legacy `auto` reads, conversational exception, structured launch journey
- [e2e/tests/agent-management.spec.ts](../../../../e2e/tests/agent-management.spec.ts) — create/edit regression

---

| Scenario | Why Manual |
|---|---|
| Sidebar nav group header highlight when child route is active (visual) | CSS active-state styling requires visual confirmation; automated assertions cover presence, not visual weight |
| Collapsible nav group behavior on narrow/responsive sidebar | Responsive sidebar collapse is viewport-dependent; visual review confirms correctness beyond basic Playwright breakpoint checks |
| Dialog width matching `PlanPreviewModal` across viewports | Pixel-accurate width comparison across breakpoints requires visual review or a dedicated visual regression tool |

---

## Edge Cases & Risks

- Menu children rendered in wrong order — breaks user muscle memory and documentation references; exact order must be verified
- Active highlight missing for Agent Roles / Agent Identities routes — no visual context when on those pages
- Role or Identity column showing a raw ID instead of a human-readable name
- Null role or identity crashing the Agent Types table row render
- `AgentTypeDetailsDialog` tab state carrying over between opens (stale `agentTypeId` from prior render)
- React Query cache collision between Execution Logs tab fetch (`['agents', 'sessions', 'dialog', agentTypeId]`) and the page-level sessions cache
- Parent table not refreshing after dialog close — stale data displayed until manual reload
- Row action buttons (Edit, Launch, Plan Preview) accidentally opening the details dialog due to missing `stopPropagation`
- Clickable role/identity name triggering when `role_id`/`identity_id` is null — view dialog opens with no ID and may crash
- Edit button visible to read-only users — must be hidden or disabled by permission check
- `/agents/instances` redirect missing — bookmarks and deep links 404 after rename
- Missing i18n keys causing key-string literals to render in production

---

## Change History

| Change | Description | Added |
|--------|-------------|-------|
| unified-agent-navigation | AI Agent nav group; AgentTypeDetailsDialog; Role/Identity columns; Agent Executions filter; view dialogs with Edit mode; legacy redirect | 2026-05-10 |
| agent-a2a-communication-and-slug-enforcement | Added A2A delegation preview and slug validation coverage (agent type naming, role allowed-target preview, plan/topology delegation rendering) | 2026-05-22 |
| add-agent-execution-guardrails | Added Agent Type guardrail profile UI coverage (collapsed editor behavior, input-type adaptation, and k-token rendering checks) | 2026-05-25 |
| ai-assisted-workflow-authoring-for-sop-and-skill | Added Agent Type form Default SOP behavior coverage (label rename, visibility across input types, required-only-for-none validation, and payload preservation) | 2026-05-29 |
| expand-model-config-providers | Added Model Configurations — Expanded Provider Dropdown coverage (12-provider dropdown, chip colour uniqueness, full CRUD lifecycle, dialog error pattern, i18n labels, reload-free parent table refresh) | 2026-06-03 |
| improve-role-mcp-session-assignment | Added inline MCP session assignment coverage (dynamic server detection, inline dropdowns, pre-save validation, refresh, passthrough badges) | 2026-06-20 |
| unify-agent-topology-diagram | Added unified topology canvas in agent preview coverage (Section 13): preview renders the same `PanelTopologyCanvas` as the panel via a pure agent-type → draft mapping; zoom/fullscreen/node-click parity; conversation-topology path removed; panel regression and out-of-scope `AgentPlanContent` consumers guarded | 2026-10-27 |
| control-center-chatbot | Agent Types list marks `is_system` types (System badge, Edit/Delete disabled) for the seeded assistant; topology pending-load states — every loading entity renders a spinner + localized "Loading…" instead of a raw id, while resolved-missing and deliberate `None`/`Auto`/conversation slots keep their existing fallbacks | 2026-11-02 |
| separate-optimization-from-execution | Plan Preview is explicit-only: empty state + Generate plan, blocked-with-reason + System Config shortcut, stale banner (offers regeneration only), `412` reason with the last good plan kept, no plan affordances for conversational agents, gated Optimize in the footer | 2026-11 |
| remove-delegation-depth-cap | Max Delegation Depth input accepts values above the former 32 ceiling in the form and properties panel (no `max` advertised), submits unchanged | 2026-11 |
| unified-agent-io-contract | Explicit result type + input data type slot, conversational fixed markdown, legacy `auto` reads, in-dialog contract preview, structured input launch | 2026-11 |

## control-center-chatbot Update (2026-11)

**Behaviour deltas:**
- `is_system` agent types (the seeded Control Center Assistant) render a System badge in the Agent
  Types list with Edit and Delete disabled; non-system types keep their actions unchanged.
- `PanelTopologyCanvas` / `TopologyDiagramRenderer` render a pending state (spinner +
  localized label/title) for any entity whose referenced data is still loading — identity, role,
  model, input/output data type, skills, SOPs, SOP composition children, and MCP tools — instead of
  showing a raw id or a misleading "empty" placeholder.
- Resolved-but-missing references keep the raw-id fallback; deliberate contract states (`None`,
  `Conversation`, `Auto`, unfilled typed slots) never become pending; pending nodes are
  non-clickable.
- Pending geometry and font caps stay in viewBox units so zoom reveals more rather than magnifying.

**Test files added/updated (verified present):**
- `frontend/src/__tests__/AgentManagementPage.test.tsx` — System badge and disabled controls.
- `frontend/src/__tests__/PanelTopologyCanvas.test.tsx` — composer + canvas pending matrix, resolved/deliberate-state regressions.
- `frontend/src/__tests__/TopologyDiagramRenderer.test.tsx` — accessible spinner node, viewBox-unit geometry, no node-click while pending.

See `control-center-assistant-test-plan.md` for the assistant-wide coverage map.
