# Skill Management

## Overview
Skill Management allows administrators to define, organize, and govern Skills as reusable business capabilities. It supports AI-assisted workflow authoring so teams can generate a first draft from selected tools and a short business description, then review and refine the workflow before publishing. This improves authoring speed while preserving governance and auditability.

## Who Uses It
- Enterprise Admins: Define and assign Skills, manage permissions
- AI Workflow Authors: Draft and refine Skill workflows quickly
- System Administrators: Configure the generation model used for workflow drafting
- AI Agents: Execute Skills as part of workflows
- Business Users: Trigger Skills through the Web UI

## What It Does
- Enables creation of Skills with a business-facing workflow definition
- Supports AI-assisted workflow draft generation from selected tools and author-provided descriptions
- Provides preview of the final formatted workflow content before save or publish
- Organizes Skills for assignment to roles and agents
- Controls which users and agents can access each Skill
- Supports permission assignment and auditability for all Skills
- Skills can be bound directly to Agent Types (in addition to SOPs), giving agent designers the flexibility to reference skills at any granularity
- Skill creation is also available inline from the Agent Management Panel, which reuses the same create/edit dialogs — with no change to standalone Skill Management behaviour
- A Skill can only invoke the tools bound to it — there is no implicit tool access, so the binding is the skill's actual capability
- Skills load on demand: an agent holds only skill summaries (name and description) until it loads a skill, at which point that skill's full instructions and its bound tools' details become available. A skill's tools are reachable only through that skill, and permission is re-checked each time a skill's tool is used — the binding, not a tool name, decides what is reachable
- This on-demand pattern applies equally to inherent platform skills and user-defined skills; SOP content is not loaded this way, because an SOP is a procedure rather than a capability
- The Skills list shows each skill's bound tools (grouped by owning server), and a skill with no bound tools carries an explicit "No tools bound" indicator instead of appearing ready to use
- The tool picker in the skill editor stays scannable: each tool row shows the tool's name, and a tool's description is available from an info control beside it rather than printed inline. A tool with no description shows no info control, and opening a description never changes that tool's selection
- Adding tool bindings is additive: existing bindings are never silently removed when a skill is updated
- Skills can be created and updated conversationally through the [Control Center Assistant](control-center-assistant.md), which discovers a server's available tools and binds the needed ones at creation
- The [MCP Demo App](mcp-demo-app.md) airline scenario ships demo skills (flight search, booking, payment link, ticket status, check-in, seat selection, cancellation) bound to a demo agent role, including a restricted variant that omits a tool so role-level denial can be demonstrated deliberately

## Key Concepts
- **Skill**: A reusable, permission-controlled action wrapping one or more tool calls. Each skill carries a last-modified time that changes whenever the skill definition is modified.
- **Workflow Authoring**: Defining the business workflow text that guides how a Skill should be executed
- **AI-Assisted Drafting**: Generating an initial workflow draft that authors can edit before publication
- **Workflow Preview**: Reviewing the final formatted content that will be loaded at execution time
- **Skill Assignment**: Granting access to Skills for users, agents, or roles
- **MCP Tool Wrapping**: Encapsulating tool calls within Skills for governance. Binding is exclusive: a skill can only invoke the tools bound to it, and a skill with zero bindings is inert
- **On-Demand Skill Loading**: Only skill summaries are held in an agent's context by default; a skill's full instructions and its bound tools' details load when the skill is used. Visibility is structural — a tool is reachable through its owning loaded skill, never by name
- **Tool Binding Visibility**: Bound tools are shown as entries grouped by owning server (display name, owning server, canonical name); binding a tool the user cannot browse (e.g. a permission-gated integration tool already referenced by the skill) keeps it visible as a read-only pinned entry so a save never silently drops it
- **Permission Control**: Restricting Skill execution to authorized entities
- **Skill Version Tracking**: A skill's last-modified time lets external agents cache skills locally and re-download only those that have changed since their last sync. Skill loading supports an incremental refresh, returning only the skills updated since the previous load.

## Acceptance Criteria
- Admins can define new Skills and edit existing ones
- Skill create and edit experiences use workflow terminology consistently
- Authors can generate a workflow draft from selected tools and a short description
- Generated workflow text is editable before save
- Authors can preview the final formatted workflow content before save or publish
- Preview clearly shows which configured generation model produced the draft
- If no generation model is configured, generation and preview show a clear user-facing error and authors can continue manual editing
- Skills can be assigned to roles, users, or agents
- Only authorized entities can execute each Skill
- All Skill usage is logged and auditable
- Skills are discoverable and manageable from the UI
- Each skill displays its bound tools in the Skills list, or an explicit "No tools bound" indicator
- The skill editor's tool picker lists tool names only by default; each tool with a description has an info control that reveals that tool's description on demand, without toggling the tool's selection
- Tools without a description show no info control, and no tool description is lost — it remains available from the info control
- A skill with no bound tools cannot invoke anything and is flagged rather than presented as ready to use
- An agent starts from skill summaries only; a skill's full instructions and its bound tools become usable only after that skill is loaded
- A tool bound to a skill is reachable only through that skill; there is no name-based path to a tool, and permission for a skill's tool is re-checked on every use
- Bound SOP instructions remain fully present in the agent's context rather than being loaded on demand
- Updating a skill adds bindings without silently removing existing ones
- A bound tool the user cannot browse stays visible and pre-selected as read-only, so saving never drops it
- Skills can be created and updated conversationally through the Control Center Assistant, subject to the same permission enforcement
- Demo skills for the airline booking scenario are grantable through a demo agent role; a restricted role variant that omits one skill/tool produces a clear access-denied outcome when the agent attempts it, and that path is intentional (used to demonstrate role-based governance)

## Out of Scope
- SOP composition and sequencing (covered by SOP Management)
- MCP server registration and tool sync (covered by MCP Hub)
- Decision model vendor configuration and per-decision-tool model selection (covered by [Decision Model Providers](decision-model-providers.md))
- Low-level execution runtime implementation details

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), skills, skill bindings, and seeding are tenant-scoped: skills are tenant-owned, skill permissions are grantable only within the owning tenant, and seeded skills are planted into a target tenant (the root tenant for platform defaults) rather than a global slot. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
