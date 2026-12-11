# MCP Hub

## Overview
The MCP Hub enables Parthenon to connect with external tool servers, synchronize available tools, and manage secure, identity-bound sessions for tool execution. It centralizes tool integration and session management, ensuring that all tool usage is governed and auditable. The MCP Hub also accepts connections from third-party AI agents (such as Claude Code or Cursor) via API key authentication, granting external agents access to the same skills, SOPs, and tools under the same role-based permission model used for internal agents. Tools proxied from registered MCP servers are now reachable by external MCP clients over the standard MCP protocol (initialize / tools/list / tools/call), in addition to internal Agent Runtime tool calls.

## Who Uses It
- Enterprise Admins: Register and configure MCP servers, manage sessions and credentials
- AI Agents: Access tools via authorized sessions
- Compliance Auditors: Review tool usage and session mappings


## What It Does
- Registers external MCP servers with unique identifiers
- Synchronizes available tools from each server into a central repository
- Supports multiple named sessions per server, each with identity and credential binding
- **Supports "passthrough" session type:** Admins can designate an MCP server as passthrough, enabling direct agent identity propagation (no explicit session selection required)
- Supports designating a default session per server for predictable tool routing
- Automatically treats a server's sole session as the default, requiring no manual action
- Detects when a session's stored credential can no longer be refreshed because the provider reports the refresh token as gone, marks that session as needing re-authentication, and keeps the failure reason with the session
- Maps sessions or passthrough configuration to agent identities or roles for secure tool access
- Server and session credentials — including OAuth client secrets entered at server registration or captured during session authorisation — are tenant secrets: unreadable at rest without the platform protection, bound to the owning tenant and record, and shown on every surface only as a configured / not-configured indicator (see [Secret Protection](secret-protection.md))
- Each session declares whether its credentials belong to the platform or must belong to the calling identity, so an agent bound to a built-in identity (which holds none) is refused before a run starts, while platform-held sessions run normally (see [Agent Identity](agent-identity.md))
- Exposes proxied MCP server tools to external MCP clients over the standard MCP protocol (initialize / tools/list / tools/call), in addition to internal Agent Runtime tool calls — both governed by the same role-based permission resolution
- Exposes user-defined [decision tools](decision-tools.md) as MCP tools under the same permission model; decision tools carry a reserved "decision" naming prefix (mirroring the "system" prefix) and "decision" is reserved as an MCP slug namespace word so no registered server slug can conflict with it
- Server and session management — including adding, renaming and adjusting sessions, binding a session to an identity or role, designating the default session, and toggling passthrough — can also be performed conversationally through the [Control Center Assistant](control-center-assistant.md), covering the same create/read/update capability set as this module (with the slug fixed after creation and credentials never echoed) — under the same permission, preview-and-approve, and no-deletion rules
- The [MCP Demo App](mcp-demo-app.md) airline scenario adds a second fictional toolset that registers, syncs, and is governed through this existing flow; it changes no MCP Hub behaviour, and slug/tool namespacing, sessions, and permission resolution are exactly as described here



## Key Concepts
- **MCP Server**: An external tool hub registered with Parthenon
- **Tool Sync**: Importing and updating available tools from MCP servers
- **Session Management**: Creating and managing named sessions with identity bindings, or configuring passthrough session type for compatible servers. Supports designating one session per server as the default for predictable tool routing and sync behavior.
- **Default Session**: The session used for sync and tool calls when no specific session is specified. Each MCP server has exactly one default session — explicitly set by the admin, or automatically assigned when only one session exists.
- **Passthrough Session**: A session type where agent identity is automatically forwarded to the MCP server, eliminating manual session selection
- **Credential Binding**: Associating credentials with sessions for secure access (not required for passthrough). Stored credentials are protected tenant secrets — unreadable at rest, tenant- and session-bound, and never displayed back.
- **Needs Re-Authentication**: A session state for credentials that cannot be recovered automatically — the provider no longer recognises the refresh token. The session stays visible and actionable rather than silently failing; the stored failure reason explains what happened, and re-authenticating restores the same session.
- **Session-to-Role Mapping**: Assigning sessions or passthrough configuration to specific agent roles or identities; performed inline within the Edit Agent Role dialog via dynamic dropdowns that appear based on selected SOPs/Skills — no separate popup dialog
- **Agent Identity Validation**: All MCP apps must support provider-backed agent identities as first-class OIDC principals. The MCP Demo App serves as a reference implementation and validation artifact, now validating both dual-identity propagation (agent and user identities forwarded independently by the Communication Hub) and per-identity `mcp_role` claim-based tool access control.


## Acceptance Criteria
- Admins can register MCP servers and view their status
- The MCP server list shows exactly one System entry, visually distinct from user-registered servers
- Admins can configure an MCP server to use a passthrough session type (no explicit session selection required)
- All available tools are synchronized and listed in the platform
- User-defined decision tools appear in MCP tool listings alongside system and proxied server tools, visually distinguishable by their reserved "decision" naming prefix, and are invocable by permitted external MCP clients under the same permission model
- Sync succeeds when tools/list works, even if the initialize handshake has warnings
- The sync action is only available when at least one session is configured for the server
- Sessions can be created, named, and bound to identities or roles, or passthrough can be enabled for compatible servers
- Admins can designate a default session; sole sessions are automatically the default
- The default session is visibly indicated and used for sync and tool calls
- Credentials are protected at rest and auditable; every credential surface reports only configured or not-configured, a newly supplied or replaced secret is never echoed back, and session authorisation never persists a secret in readable form
- Tool usage is tracked per session or passthrough configuration and accessible for audit
- When passthrough is enabled, agent identity is automatically forwarded to the MCP server
- UI clearly distinguishes passthrough session type from traditional session selection
- A session whose credential cannot be recovered automatically shows a "Needs re-authentication" status with the recorded failure reason, instead of appearing healthy or silently failing
- Administrators can re-authenticate from the affected session; completing it restores the same session in place and clears the status and reason
- Only the affected session is flagged — other sessions on the same server, and other servers, continue unaffected
- Ordinary transient refresh failures (temporary provider unavailability, retryable errors) do not flag a session; automatic refresh continues as before
- No regression in existing session-based workflows
- Server and session configuration — including session identity/role binding, default-session designation and passthrough — can be completed conversationally at parity with this module's forms, under the same permissions and approval step, with no credential value ever shown in the conversation
- MCP Demo App is available as a reference for validating dual-identity propagation (both agent and user identities), passthrough session type, per-identity `mcp_role` claim-based tool access control, and tool registration flows

## Token Health States

Each named MCP session exposes a visible **refresh-token** health state — **valid**, **expiring within 7 days**, or **expired** — derived from its credential/identity binding, with the refresh-token expiry shown explicitly. An expired access token is not an error while the session can refresh; when no refresh-token expiry is recorded, the access-token expiry is the fallback. Session listings serve as the remediation target for dashboard token-expiry warnings: an administrator clicking a warning lands on the session page to re-authenticate, and warnings clear automatically once re-authentication completes. (See [Token Expiry Alerting](token-expiry-alerting.md).)

## Session Re-Authentication State

Beyond the time-based health states, a session can be in a state that automatic refresh cannot fix — the identity provider reports that the stored refresh token no longer exists (for example, because it was revoked or expired at the provider).

- Such a session is marked **"Needs re-authentication"**, and the failure reason is stored and shown with the session, so an administrator does not have to read logs to understand what happened.
- The session manager offers the re-authentication action on the affected session; completing it updates the same session in place and clears the state and reason — no duplicate session is created and no routing configuration has to be redone.
- Only the affected session is flagged. Other sessions on the same server and other servers are unaffected, and their automatic refresh continues normally.
- Transient refresh failures are unaffected: they are still retried automatically and never flag a session.
- A flagged session is surfaced as an actionable credential state rather than an unexplained agent error; its credential must be restored (via re-authentication) before dependent tool calls can succeed again.

## Out of Scope
- Changes to underlying authentication protocols or OIDC/OAuth2 flows
- Support for passthrough with legacy MCP servers that do not accept agent identity via JWT
- Backend implementation details, API specifications, or database schema changes

## Dependencies & Constraints
- Requires MCP servers to support agent identity propagation via JWT (e.g., mcp-demo-app)
- Relies on existing OIDC/OAuth2 infrastructure and agent identity management
- UI/UX changes must maintain clarity for both passthrough and traditional session types
- Some credential failures are not automatically recoverable: a refresh token the provider has discarded requires a human to re-authenticate, so this state is always surfaced rather than hidden

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), hubs, slugs, sessions, and credential bindings are tenant-owned; slug uniqueness is enforced per tenant — not platform-wide — tool names are resolved within the calling tenant's namespace, and tool permission grants are evaluated within the granting tenant only. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
