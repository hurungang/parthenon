# /demo-app

Run a live demo of Parthenon features using Playwright E2E tests in headed mode.

## Before Starting

Ask the user:
> How would you like to demo?
> - **fast** (quick review — ~1s between actions)
> - **normal** (comfortable viewing — ~5s between actions, default)
> - **slow** (presentation pace — ~10s between actions)
> - **manual** (UI mode — click ▶ to run each scenario yourself)

## Speed Modes

Create/update `e2e/playwright.demo.config.ts` that reads `DEMO_SPEED` env var:

- `fast` → `launchOptions.slowMo: 1000`
- `normal` → `launchOptions.slowMo: 5000`
- `slow` → `launchOptions.slowMo: 10000`
- Config extends `playwright.dev.config.ts` with `headed: true`

Run:
```powershell
$env:DEMO_SPEED="normal"; npx playwright test --config=playwright.demo.config.ts --project=chromium --grep "..."
```
macOS/Linux equivalent:
```bash
DEMO_SPEED=normal npx playwright test --config=playwright.demo.config.ts --project=chromium --grep "..."
```
(from `e2e/` directory)

## Manual Control (UI Mode)

Launch Playwright UI as a detached background process:
```powershell
Start-Process -WindowStyle Hidden -FilePath "npx" -ArgumentList "playwright","test","--ui","--config=playwright.demo.config.ts","--ui-host=localhost","--ui-port=8080","--headed"
```
macOS/Linux equivalent:
```bash
nohup npx playwright test --ui --config=playwright.demo.config.ts --ui-host=localhost --ui-port=8080 --headed > /tmp/pw-ui.log 2>&1 &
```
Open `http://localhost:8080` — clicking ▶ runs each scenario with the app browser opening automatically.

## Filtering Scenarios

- `--cases <file>` — Load grep patterns from a demo-cases.md file (see format below)
- `--grep <pattern>` — Filter by test name directly (e.g., `"Mocked Admin CRUD > displays status chips"`)
- `--filter <keyword>` — Alias for --grep

### Windows grep caveat (CRITICAL)

On Windows, `|` in a `--grep` argument is interpreted as a pipe operator by PowerShell — even inside quoted strings. When filtering by multiple patterns joined with `|`, use a temp Node.js script:

```javascript
// temp-demo-runner.js
const path = require('path');
process.chdir(path.resolve(__dirname, 'e2e'));
process.env.DEMO_SPEED = process.env.DEMO_SPEED || 'normal';
const grep = ['pattern1 > test name', 'pattern2 > test name'].join('|');
process.argv = ['node', 'pw', 'test', '--headed', '--config', 'playwright.demo.config.ts', '--grep', grep, '--project=chromium'];
require(path.resolve('e2e/node_modules/@playwright/test/cli.js'));
```

### demo-cases.md format

```markdown
## Grep Patterns
- Describe Block Name > test name exactly matches
- Another Describe > another test name

## Scenario Details
| # | Feature | What it Shows | Spec File | Test Name |
```

## Available Scenarios

### Live-Platform Demo — airline-booking-demo

The `airline-booking-demo` change is a **live-platform** demo (MCP demo app booking scenario through Parthenon agents) — it has no Playwright specs. Curated scenarios: `docs/changes/airline-booking-demo/demo-cases.md`; run the walkthrough script from `docs/master/reference/airline-booking-demo-walkthrough.md` (requires a running stack: infra + backend services + MCP demo app). Scenarios: flight search → confirm-before-write booking → payment link → ticket status → scripted zero-LLM check-in + seat selection → cancel + re-book → permission-denied path.

### Playwright Scenarios

| Feature | Test | What You'll See |
|---------|------|-----------------|
| **Optimization Split** (separate-optimization-from-execution) | | |
| Separate, gated Optimize | `Optimize gate — blocks then enables the separate Optimize action > a completed run satisfies the gate and Optimize becomes enabled without a reload` | Run stays execution-only; Optimize is disabled with a reason until a successful run, then enables and launches a dedicated optimization run |
| Self-healing plan (requires-fix) | `Optimized plan — requires-fix alert and re-optimization journey > optimize → ready plan → fallback marks requires_fix → re-optimize from the alert refreshes the tab` | Fallback marks the plan requires_fix with auto-recorded feedback; Re-optimize carries the prior plan + feedback and refreshes the tab |
| Explicit plan generation | `Agent Plan Mode — explicit-only generation (mocked) > explicit Generate plan authors the plan and it renders without a page reload` | Saving an agent authors nothing; the Plan Preview offers an explicit Generate plan that renders the plan without a reload |
| Authoring model + System Config | `System Config — plan & workflow authoring model > unset authoring model: reminder is visible, and saving a model clears it` | The workspace authoring model is used for plan + optimization authoring; an unset model shows a reminder that clears on save |
| Conversational agents excluded | `Agent Plan Mode — explicit-only generation (mocked) > conversational agent: no plan-generation affordances, only the explanation` | Conversational agents expose no Plan or Optimize affordances — only a clear explanation |
| **Conversational Optimizer** (optimizer-conversational-agent) | | |
| Talk to optimizer (typed) | `Conversational optimizer — conversation journey (mocked) > typed agent: entry → scoped chat → activity → plan refresh without a reload` | Open the optimizer chat from the Optimized Plan tab, watch the work, and see the plan refresh in place |
| Conversational agent entry | `Conversational optimizer — conversation journey (mocked) > conversational agent: same entry, informational empty state, no work started` | The same entry on a conversational agent; a missing plan is informational and nothing is fabricated |
| In-chat ask/decide | `Conversational optimizer — conversation journey (mocked) > in-chat ask/decide: the question pauses the turn and is answered once` | The optimizer asks inline; the composer blocks until the operator answers |
| Out-of-scope refusal | `Conversational optimizer — conversation journey (mocked) > an out-of-scope request is declined in the conversation with zero writes` | A prompt-injected cross-agent request is refused with zero writes |
| Business chat unaffected | `Conversational optimizer — conversation journey (mocked) > a business conversation on the same agent type keeps the ordinary chat` | Optimization mode does not leak into normal business chat |
| Live-test approve | `Live-test approval — approve runs exactly the listed operations once > review → approve → running → executed with results → plan ready` | Approve the exact operation list once; results return to the chat and the plan lands ready |
| Live-test deny | `Live-test approval — approve runs exactly the listed operations once > deny runs nothing, keeps replay-only and does not retry` | Deny → nothing runs, replay-only stays, no retry |
| Live-test expiry | `Live-test approval — approve runs exactly the listed operations once > expiry is a distinct terminal state — nothing ran and no retry` | An unanswered request expires; nothing ran and it is not retried |
| Optimizer model (stale) | `System Config — optimizer model (workspace-scoped) > a stale saved value stays visible, blocks Save, and can be re-selected` | A removed model stays visible disabled, blocks Save, and can be re-selected |
| Optimizer model missing | `Optimizer model missing — entry annotated, chat blocked, System Config path > the Optimized Plan entry explains the reason and the chat blocks on the model` | No usable model → annotated entry, blocked composer, System Config shortcut |
| **API Key Management** (api-key-mcp-hub) | | |
| API Key List View | `API Key Management - Mocked Admin CRUD > displays status chips` | Active (green) and revoked (red) status chips in key table |
| Create API Key | `API Key Management - Create Key Flow > can select identity and role then create` | Two-step dialog: select identity+role → one-time key reveal with copy |
| Revoke API Key | `API Key Management - Revoke Key Flow > revoke dialog shows key name and warning` | Confirmation dialog with irreversible warning |
| Filter API Keys | `API Key Management - Filtering > status filter has all/active/revoked options` | Dropdown filter toggling between key states |
| Real Backend Auth | `Real Backend Integration - API Key Endpoints > GET /api/v1/api-keys returns 200 with valid admin token` | Backend integration verification |
| **Agent Runtime Monitor** (agent-runtime-monitor) | | |
| Page rename & map | `Agent Runtime Monitor > presents the view as "Agent Runtime Monitor" and renders the map canvas` | Page rebranded; interactive map canvas is the primary view (no guardrail panel) |
| Auto-fit & grouping | `Agent Runtime Monitor > auto-fits the map and groups same-type agents into containers` | All agents on screen; same-type agents grouped in labelled containers |
| Delegation connector | `Agent Runtime Monitor > renders a delegation connector between parent and child` | Parent → child delegation shown as a connecting line |
| Human-intervention alert | `Agent Runtime Monitor > surfaces a sleeping agent awaiting intervention and opens the intervention dialog` | Sleeping agent shows alert icon; click opens the intervention dialog |
| Selection & terminate | `Agent Runtime Monitor > selects a node and opens the termination dialog from the detail bubble` | Select agent → detail bubble → terminate |
| Zoom | `Agent Runtime Monitor > zooms in and out via the toolbar` | Map zoom in/out via toolbar controls |
| Drag-to-pan | `Agent Runtime Monitor > pans the canvas via drag` | Drag empty canvas to pan the map |
| Fullscreen | `Agent Runtime Monitor > toggles fullscreen and restores` | Maximize the map to fullscreen and back |
| Cross-type delegation | `Agent Runtime Monitor > shows a cross-type parent/child delegation connector` | Parent and delegated child laid out adjacent across agent types with a connector |
| Filter empty-state recovery | `Agent Runtime Monitor > recovers from the filtered-empty state via "Reset filters"` | Legend/toolbar stay usable when a filter hides all agents; "Reset filters" restores them |
| Trigger provenance | `Agent Runtime Monitor > shows trigger provenance as a person entity wired to the execution` | Person/schedule entity in the left column wired by trigger lines to the executions |
| Schedule creator attribution | `Agent Runtime Monitor > shows schedule creator attribution and no person line for a null-creator schedule` | Schedule card shows the human creator; legacy null-creator schedules show no person line |
| Tool-call routes (CH + MCP) | `Agent Runtime Monitor > renders the Communication Hub and tool-call routes to MCP servers` | Communication Hub node + agent→Hub→MCP tool-call routes, latest highlighted |
| **Agent Management Panel** (agent-management-panel) | | |
| Create agent | `Agent Management Panel — CRUD lifecycle > creates an agent from the panel and shows it in sidebar + header immediately (no reload)` | RPG-style panel: create dialog → agent appears in sidebar + header instantly, no reload |
| Inline create-and-assign | `Agent Management Panel — equipment slots (inline create-and-assign) > role slot: create-new mounts the real Agent Role dialog and assigns the created role` | Create a role inside the panel via the real module dialog; it's assigned to the agent immediately |
| Live topology | `Agent Management Panel — live topology > topology updates immediately on draft mutations with zero network requests` | Topology re-renders on every equip/unequip BEFORE saving — zero API calls |
| Typed-agent unified topology | `Agent Management Panel — Communication Hub in existing preview topologies > Agent Types details dialog shows the unified topology canvas for a typed agent` | Typed agents get the unified panel topology canvas in the details dialog; plan steps kept, old plan diagram gone |
| **Agent Type Preview — Unified Topology** (agent-type-preview-topology) | | |
| Unified preview canvas | `Agent Type preview — unified panel topology canvas > preview shows the unified zoned panel topology canvas with hub bar` | Agent preview shows the same zoned panel topology canvas as the management panel — zones, hub bar, placeholders |
| Zoom in preview | `Agent Type preview — unified panel topology canvas > zoom controls work in the preview fullscreen (parity with panel)` | Zoom in/out and fit-reset work in the preview, identical behavior to the panel |
| Node interaction in preview | `Agent Type preview — unified panel topology canvas > clicking a topology node opens the entity view dialog` | Clicking a topology node in the preview opens the entity view dialog |
| Typed-agent regression | `Agent Type preview — regression of untouched branches > typed agent plan preview is unchanged (AgentPlanContent still renders)` | Typed agents still render their plan preview via AgentPlanContent — unaffected by the topology swap |
| Permission degradation | `Agent Management Panel — permissions > 403 on the roles list disables only the role slot with a localized explanation` | Denied slot disables gracefully with an explanation — no error surface |
| Single-PUT save | `Agent Management Panel — CRUD lifecycle > pending-changes tray saves the draft with exactly one agent-type PUT` | Pending-changes tray persists the whole draft with exactly one agent-type update call |
| **System One Decision Tools** (system-one-decision-skills) | | |
| Provider config journey | `System One Decision Tools (mocked) > provider config journey enables the decision tool authoring gate` | Admin saves the TypeSafe API key (masked, "Stored" chip only); the decision-tool authoring gate opens once a model is configured |
| Decision tool authoring | `System One Decision Tools (mocked) > round-2 form journey: data types → mapping properties → placeholders → AI generate → save` | Guided authoring: select input/output Agent Data Types with View dialogs, mapping properties auto-populate, auto-detect placeholders, Generate-with-AI fills questions, saves as `decision____<name>` |
| Tenant-contained naming | `System One Decision Tools (mocked) > duplicate tool name shows a structured error and keeps the dialog open` | Same tool name within one tenant → structured conflict error; names are unique per tenant, reusable across tenants |
| Decision results contract | `System One Decision Tools (mocked) > decision results API contract: persisted result keyed to the tool` | Result keyed to the tool with typed answers, probability distributions, confidence, and gate outcome |
| **Built-in Agent Identities** (builtin-agent-identities) | | |
| Create with no provider | `Built-in identities — create with no provider > create a built-in identity, see it in the list with kind + quota strip update` | Evaluator with no IdP creates a tokenless identity; kind column + quota strip update without reload |
| Role parity | `Built-in identities — role assignment > assign a role via the shared dialog` | Same role-assignment dialog and permission chain as OIDC identities |
| Save-time credential refusal | `Built-in identities — agent-type binding credential refusal > saving a built-in identity bound to a per-identity server shows the refusal banner` | 422 banner names the server, tools and remedies; nothing persisted |
| Retire lifecycle | `Built-in identities — retire > retiring keeps the row and shows Deprovisioned` | Active → Deprovisioned; history and references retained; slot not released |
| Delete blocked vs allowed | `Built-in identities — delete lifecycle > delete is blocked while an agent type references it, then succeeds` | 409 names the referencing agent type; after re-pointing delete frees the slot and the name |
| Quota 403 in dialog | `Built-in identities — quota 403 in dialog > a 403 at creation renders the structured QuotaBlockedAlert in the dialog` | Tier/limit/usage/next-step shown in-dialog. Demo cases: `docs/changes/builtin-agent-identities/demo-cases.md` |
| **Decision Model Providers** (decision-model-providers) | | |
| Terminology rename | `Decision Model Providers (mocked) > settings > navigation and page header show "Decision Model Providers" with no trace of "System One Providers"` | Renamed settings page — no user-facing "System One Providers" remains |
| Provider CRUD journey | `settings > admin creates a decision model provider and sees it appear without reload` | Create dialog → row appears instantly with vendor chip + credentials-set indicator, no reload |
| Model enable/disable + cascade | `settings > vendor-level disable cascades and per-model toggles call the availability APIs` | Vendor toggle cascades to all models; per-model switches persist via availability endpoints |
| Per-tool model selection | `decision tools > model selector lists only enabled models and submits the availability id` | Authoring form lists only enabled decision models; selection persisted with the tool |
| **Multi-Tenancy** (multi-tenant-support) | | |
| Single-tenant regression | `Single-Tenant Regression (switch OFF) > CS-01: /platform/* routes are absent — navigating there lands on dashboard` | With tenancy off, `/platform/*` deep links land on the dashboard — unchanged single-tenant product |
| Platform settings toggle | `Platform Settings Toggle (mocked) > toggle requires the typed ENABLE confirmation and reflects server state` | Typed ENABLE confirmation; button disabled on wrong input; state reflects server immediately |
| Tenant lifecycle | `Platform Tenant Management Lifecycle (mocked) > CS-07/CS-09: create → edit → suspend → resume → delete → slug reusable, all without page reload` | Platform console CRUD with typed-confirmation delete; parent table refreshes without reload |
| Multi-org tenant picker | `Multi-org picker — one session = one tenant > multi-org user sees the picker; single selection binds the session` | Multi-org user picks an org at sign-in; session binds and survives reload |
| Platform audit | `Platform Audit View (mocked) > lists events with tenant attribution and exposes filters; no business data` | Cross-tenant audit events with tenant attribution and filters |
| Sign-up off (switch OFF) | `Self-Serve Sign-Up (mocked) > CS-29: switch off — no entry link on login, /signup inert` | No sign-up link on login; /signup renders an unavailable note with no form |
| Self-serve sign-up journey | `Self-Serve Sign-Up (mocked) > CS-26: full journey — entry link → wizard → lands in onboarding as root` | Two-step wizard (account → organization); new root lands in guided onboarding, no platform-admin action |
| Duplicate email blocked | `Self-Serve Sign-Up (mocked) > CS-27: duplicate email blocked with a clear inline error` | Inline "already exists" error; user stays on /signup, no session |
| **Token Expiry Alerting** (token-expiry-alerting) | | |
| Dashboard alerts + remediation | See `docs/changes/token-expiry-alerting/demo-cases.md` (Grep Patterns) | Expired/expiring indicators for agent identities + MCP sessions; click-through to remediation; warnings clear after refresh |
| Execution preflight blocking | See demo-cases.md | Expired token (incl. subagent) BLOCKS execution with a message naming the identity — no session created |
| Execution warn path | See demo-cases.md | Expiring (≤7 days) token WARNS but execution PROCEEDS |
| Topology badges | See demo-cases.md | Expired identity renders an error badge; expiring renders a warning badge on the topology container |
| One-tenant-per-user | `Self-Serve Sign-Up (mocked) > CS-28: one-tenant-per-user message on a second registration attempt` | Second registration attempt blocked with the dedicated message |
| Quota-blocked invitation | `Quota Enforcement (mocked) > CS-35/CS-41: blocked invite shows tier/limit/usage/upgrade; unblocked once the license is raised` | Structured block alert (tier, limit, usage, upgrade path); raising the license unblocks with no reload |
| License usage panel | `Quota Enforcement (mocked) > CS-34: the tenant usage panel mirrors tier and limits` | Tenant settings shows the tier chip and usage against limits |
| Real-backend tenant isolation | `Real Backend Integration - Multi-Tenant Isolation > isolation contract holds against the live backend` | ⚠️ Requires a live running stack (see `/start-app`); auto-skips otherwise |
| Real-backend self-serve registration | `Real Backend Integration - Self-Serve Registration & Quotas > registration + one-tenant block + usage read against the live backend` | ⚠️ Requires a live running stack (see `/start-app`); auto-skips otherwise |
| **Control Center Assistant** (control-center-chatbot) | | |
| Assistant entry + chatbot journey | See `docs/changes/control-center-chatbot/demo-cases.md` (Grep Patterns) | FAB launcher opens the conversational surface; natural-language create updates the Agents lists |
| `is_system` protection | See demo-cases.md | System badge on the assistant agent type; Edit/Delete disabled in Agent Types UI |
| OAuth-gated MCP surface | See demo-cases.md | ⚠️ Live backend: user JWT session + permission-filtered management `tools/list` |
| External MCP client parity | See demo-cases.md | ⚠️ Live backend: user's OAuth creds via an external MCP client — same filtered catalog + authorized calls |
| No-delete / permission boundary | See demo-cases.md | Unauthenticated `/mcp` → 401; delete-shaped and out-of-scope calls declined in-band |
| **CC Assistant tool coverage** (cc-assistant-management-tool-coverage) | | |
| Full agent-type update via assistant | `Control Center Assistant — agent-type update journey (mocked WS/API) > preview is presented, approval is sent, and the list reflects the update` | Chat preview (old → new incl. role/I/O config) → approve → Agent Types list reflects the update. Demo cases: `docs/changes/cc-assistant-management-tool-coverage/demo-cases.md` |
| **CC assistant Integrations / System / Tenant Admin coverage** (expand-cc-assistant-tool-coverage) | | |
| Preview → approve → created channel | See `docs/changes/expand-cc-assistant-tool-coverage/demo-cases.md` (Grep Patterns) | Mocked chat journey: canonical preview (`Create Notification Channel`) → approve → Notifications shows the channel |
| Real-backend tool coverage | See demo-cases.md | ⚠️ Live stack (CC :8000 + CH :8002) + dev admin: idempotent channel create/read-back, dashboard read-only answer, API-key mint/revoke with no secret, in-band refusals (deletion/out-of-scope) |
| **Agent Type Scripts tab** (agent-type-scripts-tab — change `software-3.0-agent-framework`) | | |
| Scripts tab list | `Agent Type Scripts tab — agent-owned script governance > Scripts tab lists the agent type script with description, lifecycle and health` | Agent Type dialog Scripts tab: script with description, lifecycle chip (Compiled), health chip (Degraded) |
| Version lineage & evidence | `Agent Type Scripts tab — agent-owned script governance > version lineage with repaired_from and verification evidence are visible` | Versions with derived / repair-of lineage badges; Promoted verdict; fallback reason |
| Repairs (self-improvement) | `Agent Type Scripts tab — agent-owned script governance > Repairs list shows repair attempts recorded after fallback (E10)` | Repairs sub-tab: diagnosis, retry outcome, applied diff after fallback |
| Promote version | `Agent Type Scripts tab — agent-owned script governance > operator promotes a version from the Scripts tab (asserted payload)` | Promote request sent with `target_status: verified` |
| Retire version | `Agent Type Scripts tab — agent-owned script governance > operator retires a version from the Scripts tab` | Retire action sent for a version |
| Plan-step script link | `Agent Type Scripts tab — agent-owned script governance > plan review shows a script link on the script-backed step and opens the Scripts tab (E4a)` | Agent Preview shows a Script link on the script-backed step; clicking lands in the Scripts tab |
| Permission gating | `Agent Type Scripts tab — agent-owned script governance > permission-gated promote surfaces via the dialog error pattern without crashing` | Permission Denied alert inside the dialog instead of a crash |
| **Delegation Depth Configuration & Log Scoping** (remove-delegation-depth-cap) | | |
| Depth above the former ceiling | `Delegation Depth Configuration (mocked API) > create dialog accepts a depth above 32 and submits it unchanged` | Create an agent with Max Delegation Depth 40 — configured value is submitted unchanged, no platform cap |
| Depth edit persists | `Delegation Depth Configuration (mocked API) > Agent Properties panel accepts a depth above 32 and persists it unchanged` | Edit an existing agent's Max Delegation Depth to 40 and verify it is saved |
| Parent log scoping | `Execution Log Scoping (mocked API) > parent log shows direct delegation only and the peek hides the child’s own delegation` | Parent log shows its own work + direct delegation; no grandchild activity leaks into the peek |
| Drill-in to child log | `Execution Log Scoping (mocked API) > View Execution Logs drills into the child log, which shows the child’s own delegation` | "View Execution Logs" opens the delegated agent's own log, which shows its own sub-delegation |
| Configured depth indicator | `Delegation Depth Status Display (mocked API) > shows the configured maximum for each agent type (3 and 7), not a fixed 1` | Guardrail usage shows each agent type's configured maximum, not a fixed platform value |

Demo cases for this change: `docs/changes/software-3.0-agent-framework/demo-cases.md` — run with `--cases docs/changes/software-3.0-agent-framework/demo-cases.md`.

Delegation-depth demo cases: `docs/changes/remove-delegation-depth-cap/demo-cases.md` — run with `--cases docs/changes/remove-delegation-depth-cap/demo-cases.md`.

Unified Agent I/O Contract demo cases: `docs/changes/unified-agent-io-contract/demo-cases.md` — run with `--cases docs/changes/unified-agent-io-contract/demo-cases.md`. Journeys: data type editor (child/list + source view), agent contract form (declared result type + conversational fixed markdown), structured launch (repeatable child rows), envelope result rendering (semantic vs scriptable).

Platform email integration demo cases: `docs/changes/platform-email-integration/demo-cases.md` — run with `--cases docs/changes/platform-email-integration/demo-cases.md`. Journeys: configure + test send, configured≠working, derived failing closes registration, registration gate/check-email, blocked sign-in + resend, verification link states, tenant boundary.

Password reset demo cases: `docs/changes/platform-user-password-reset/demo-cases.md` — run with `--cases docs/changes/platform-user-password-reset/demo-cases.md`. Journeys: neutral request, expired/used link panels, reset then signed out, unverified reset still blocked, change password stays signed in, wrong-current inline error, federated notice.

API Integrations & Skill Tool Picker demo cases: `docs/changes/api-to-mcp-integration/demo-cases.md` — run with `--cases docs/changes/api-to-mcp-integration/demo-cases.md`.

| Feature | Test | What You'll See |
|---------|------|-----------------|
| **API Integrations** (api-to-mcp-integration) | | |
| Integration list | `API Integrations — mocked flows > lists integrations with counts, status chips and active-version indicators` | List summary counts, status/version indicators, row actions, and management surfaces |
| Create wizard full journey | `API Integrations — mocked flows > create → initial import → curate → sessions → activate` | Basic info → OpenAPI import (version 1) → full-catalogue curation → session (secret never shown) → activation |
| Catalogue in-place toggling | `API Integrations — mocked flows > operation catalogue toggles exposure in place without creating a version and reports preserved bindings` | Enable/disable operations without re-import or a new version; bindings preserved; availability updates immediately |
| Upgrade, activation & rollback | `API Integrations — mocked flows > upgrade compare → save new version → Not now → activate v2 → rollback to v1` | Changed-operations-only list, save new version, Activate/Not now prompt, versions list, rollback to v1 |
| Edit active integration | `API Integrations — mocked flows > editing an active integration updates the current version in place and never replaces the spec` | Read-only spec snapshot with Upgrade entry; edits update current version in place |
| Delete integration | `API Integrations — mocked flows > deletes an integration with an impact warning and refreshes the list` | Impact confirmation dialog, list refresh without reload, slug-reuse notice |
| Real-backend version lifecycle | `Real Backend Integration - api integrations > create → import v1 → toggle → session → activate → upgrade save v2 → activate → rollback` | ⚠️ Requires live Control Center :8000 + migrated PostgreSQL; auto-skips otherwise |
| **Skill Tool Picker** (api-to-mcp-integration) | | |
| Search, filter, grouping & bulk select | `Skill tool picker — mocked flows > search, owner filter, grouping, description toggle, bulk selection and unavailable bound tools` | Search name/description, owner display-name filter, grouped badges, description toggle without selection change, bulk select, unavailable bound tools |

## Prerequisites

- App must be running (see `/start-app`)
- E2E dependencies installed: `cd e2e && npm install`
- Playwright browsers installed: `npx playwright install chromium`
- `playwright.demo.config.ts` exists in `e2e/`

## After Demo

Report results: which scenarios passed/failed.
