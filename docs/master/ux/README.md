# Master UX — Index

Canonical user-experience documentation for Parthenon. Everything here describes **what the
product looks like and how it behaves** — not how it is implemented.

## Contents

| Path | What it is |
|---|---|
| [`prototype/index.html`](prototype/index.html) | **The hub of the master interactive prototype.** Landing screen (Dashboard), the real sidebar/topbar chrome, and a *Prototype map* that links to every module page. |
| [`prototype/modules/`](prototype/modules/) | One page per independently changing module area (see the table below). Every screen of the product lives on exactly one of these pages. |
| [`prototype/shared/`](prototype/shared/) | Shared assets: `styles.css` (all design tokens and component classes), `app.js` (navigation, dialogs, hub routing), `assistant.js` (Control Center Assistant), plus small feature bundles. |
| [`agent-session-log-ui.md`](agent-session-log-ui.md) | Business requirements for the agent session log UI — what an execution log must show and how it is organised. |
| [`conversation-sessions.md`](conversation-sessions.md) | Current-state UX for conversation sessions — the Sessions tab, chat header, activity indicator and resume vocabulary. |

## About the master prototype

The prototype is a clickable walkthrough of the shipped UI: the sidebar and top bar are the real
navigation chrome, and each nav entry opens a working screen populated with realistic placeholder
data. There is no backend — every interaction is simulated in the page.

It is split into a hub and one page per module area so that no page exceeds the documented size
limit.

**How to use it**

- Open `prototype/index.html` in any modern browser. No build step, no server, no install.
- Move between modules with the left-hand navigation (real links, e.g.
  `modules/agents.html#view-agent-roles`) or with the *Prototype map* on the hub.
- Inside a module page the sidebar switches between that page's screens; screens that live on
  another page are ordinary links to it.
- The login screen (workspace picker, IdP sign-in, break-glass super admin, setup wizard, tenant
  picker) is part of the hub and is reachable from the prototype map, so the hub itself opens on the
  Dashboard.

**Conventions to follow when extending it**

- **File layout.** `index.html` = hub (chrome + landing screens + map). `modules/<module>.html` =
  one module area. `shared/` = everything shared. Never duplicate a `view-*` block: every view id
  appears exactly once in the tree, on the page that owns it.
- **Relative assets only.** Module pages reference `../shared/styles.css` and `../shared/*.js`;
  the hub references `shared/…`. Classic `<script src>` and `<link rel="stylesheet">` only — no
  `fetch`, no `type="module"`, no absolute paths, no CDNs, no web fonts, so every page opens from
  `file://`.
- **Navigation is links, not view switching across documents.** Sidebar entries are
  `<a class="nav-item" href="page.html#view-x">`. A same-page entry is `href="#view-x"`. Legacy
  in-page handlers still work: `showView('x')` for a view on another page navigates there, and
  `openModal('y')` for a dialog owned by another page opens that page and then the dialog
  (`?modal=y`).
- **Sizes.** Keep every file under 2,500 lines / 200 KB. If a module page grows past that, split it
  by sidebar area rather than moving a view back into the hub.
- **Styling.** Reuse the design tokens and existing component classes in `shared/styles.css` rather
  than introducing new ones. Page-specific CSS stays a small inline block in that page only.
- **Configuration clarity.** Configuration surfaces show status, the primary selector/toggle and the
  primary action inline; the long explanation sits behind the shared `?` control — `class="help-q"`
  plus `protoHelp(this, title, html)` from `shared/app.js`, which renders `styles.css`'s `.help-pop`.
  Blocking warnings (something the user must fix) stay inline and are never hidden behind `?`.
- **Copy.** Keep user-facing text identical to the strings shipped in the product (i18n values), so
  the prototype stays an accurate reference.

## Module pages

| Page | Screens it owns |
|---|---|
| `index.html` | Dashboard (MCP count excludes built-in entities), Project Showcase, Setup Wizard, login / auth states, prototype map |
| `modules/agents.html` | Agent Types (incl. Run vs Optimize, Run / structured-input launch, Plan / Optimized Plan dialog, optimizer conversation), Agent Roles |
| `modules/agent-identities.html` | Agent Identities (built-in vs provider-backed, tier quota, create / retire) |
| `modules/agent-panel.html` | Agent Management Panel (canvas, contract slots, pickers, fullscreen) |
| `modules/executions.html` | Agent Executions (incl. scoped delegation log, result-envelope variants), Agent Runtime Monitor, Agent Trails, Agent Logs |
| `modules/skills-sops.html` | Skills (incl. tool picker: name + per-tool `?` description), SOPs (editors and previews) |
| `modules/data-results.html` | Data Types (guided fields + schema source, child/list contract), Agent Outputs, Result Repository |
| `modules/schedules.html` | Schedules (create/edit dialog, execution history, details) |
| `modules/integrations.html` | MCP Hub, Notification Integration, **Platform Email Integration** (four-state derived availability, test send, delivery record, tenant-notification boundary), API Keys, Agent Client, Agent Gateway |
| `modules/system.html` | System Config (optimizer, plan & workflow authoring and assistant models — status, selector and action inline, detail behind `?`, and *Manage model configurations* when the workspace catalogue is empty), Model Configs, Permissions, Observability, Security Audit |
| `modules/decision.html` | Decision Tools, Decision Model Providers |
| `modules/tenancy.html` | Tenant Settings, Members, Identity Providers, Platform Settings (incl. platform email status), Tenants, Platform Security Audit, **Workspace Sign-In** (branded `/workspace/login`, remembered workspace, finder, recovery, chooser, unverified refusal), **Check Your Email**, **Verify Email**, **Password Reset & Change** |
| `modules/chat.html` | Chat (conversation + activity + resume states), Conversational Intervention, Intervene Requests |

## Key flows in the prototype

A short pointer list; each linked page and doc carries the detail.

- **Agents and plans** — Run vs Optimize, the Optimized Plan dialog and conversational optimizer
  ([`modules/agents.html`](prototype/modules/agents.html)), plus identity and role assignment
  ([`modules/agent-identities.html`](prototype/modules/agent-identities.html)).
- **Conversation sessions** — chat header, one activity indicator, and the shared resume /
  intervention vocabulary ([`modules/chat.html`](prototype/modules/chat.html),
  [`conversation-sessions.md`](conversation-sessions.md)).
- **Results and logs** — unified typed/text I/O contract, result envelope, and configuration-scoped
  delegation depth ([`modules/data-results.html`](prototype/modules/data-results.html),
  [`modules/executions.html`](prototype/modules/executions.html),
  [`agent-session-log-ui.md`](agent-session-log-ui.md)).
- **Integrations** — MCP session re-authentication and token state, plus the platform-scoped email
  sender and its tenant-notification boundary
  ([`modules/integrations.html`](prototype/modules/integrations.html)).
- **Sign-in and account access** — shareable workspace sign-in, the post-credential workspace
  chooser, email verification and password reset/change
  ([`modules/tenancy.html`](prototype/modules/tenancy.html)).
- **Configuration clarity** — status, selector and action inline with the explanation behind the
  shared `?` control ([`modules/system.html`](prototype/modules/system.html),
  [`modules/integrations.html`](prototype/modules/integrations.html)).
