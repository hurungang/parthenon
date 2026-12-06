

# Agent Gateway (Unified AI Agent Navigation)

## Overview
The Agent Gateway provides a centralized, secure, and observable entry point for agent execution, session tracking, and asynchronous result delivery. With the unified "AI Agent" menu, all agent execution, monitoring, and log features are accessible from a single navigation structure. The gateway enforces permission logic, validates identity-role assignments, and routes results to users and systems. All references to old, disconnected navigation patterns have been removed.

## Third-Party Client Invocations
Third-party [clients](third-party-agent-integration.md) enter through the Agent Gateway as an additional caller class: a client authenticates with its own secret or publishable credential and invokes only the bound agent type's input interface (a stateful conversation or a typed request/response). Client invocations are tenant-scoped, rate-limited, and audited, and can never reach tools, the MCP hub, or an agent identity. Existing identity-based invocation is unchanged.

The [MCP Demo App](mcp-demo-app.md) airline booking scenario is exercised through exactly this client integration path (the agent client demo app) as well as the in-product chat; it demonstrates the existing gateway behaviour and introduces no gateway change.

## Who Uses It
- Platform Administrators: Configure agent exposure, monitor interactions, and manage gateway policies
- Business Users: Launch and interact with agents through supported protocols
- Developers/Integrators: Integrate with the gateway to trigger agent sessions and receive results
- Compliance & Audit Teams: Monitor agent activity, review session histories, and validate compliance


## What It Does
- Exposes agent types via a standard lifecycle protocol (init, request, question, answer, close)
- Supports both HTTP and MCP transports for agent communication
- Manages secure, auditable agent interactions and session tracking, including passthrough session type for compatible MCP servers
- Validates identity and role authorization for all agent actions
- Provides real-time updates for conversational agents and asynchronous result delivery for task agents
- Ensures all lifecycle events, system instructions, and user prompts are tracked and accessible
- Filters available tools and actions based on agent role permissions
- Routes delegated intervention requests from Agent Runtime back to parent sessions — to the conversation UI for conversational agents, and to the execution log view for non-conversational agents — via the Communication Hub, preserving service segregation and certificate-based authentication boundaries


## Key Concepts
- **Agent Gateway**: Central entry point for agent execution and result routing
- **Lifecycle Protocol**: The standardized sequence of agent interaction events
- **Session Tracking**: Monitoring agent activity, status, and results, including passthrough session type
- **Session Type**: Either traditional (named session) or passthrough (direct agent identity propagation to MCP server)
- **Identity-Role Validation**: Ensuring only authorized identities perform actions
- **Execution Logging**: Capturing system instructions and user prompts for audit
- **Delegation Depth Limit**: Delegation depth is bounded solely by each agent type's configured Max Delegation Depth, for conversational and task agent types alike; an attempt beyond the configured limit is blocked and recorded in the execution log. This is configuration-driven and separate from recursion/cycle prevention
- **Declared Result Type**: Every delivered result carries the same shape and declared result type (typed or text) that the product itself shows, so a caller never has to guess how a result is structured


## Acceptance Criteria
- Agent types are accessible via both HTTP and MCP transports
- All lifecycle events (init, request, question, answer, close) are tracked
- Interactions are secure, permission-controlled, and validated against identity-role assignments
- Lifecycle protocol is enforced for all agent communications
- Supports both traditional and passthrough session types for MCP servers; passthrough enables direct agent identity propagation without explicit session selection
- All interactions, system instructions, and user prompts are auditable and accessible from the UI
- Real-time updates are provided for conversational agents; asynchronous result delivery for task agents
- Delegated intervention requests are routed from sub-agent sessions to the parent session — conversation UI for conversational agents, execution log view for non-conversational agents — without requiring direct database access from Agent Runtime, preserving service segregation
- Non-conversational agent delegation is limited only by the agent type's configured Max Delegation Depth; a delegated task agent may delegate onward within that limit, and an attempt beyond it is blocked and recorded
- Delegated hand-offs carry the delegated agent's declared result type, and delivered results use the same result shape (status, declared result type, payload, validation status) as the in-product experience

## Out of Scope
- Direct database access or bypassing the gateway for agent execution
- Custom agent code or plugin upload

## Dependencies & Constraints
- Requires OIDC-compliant identity provider
- Relies on asynchronous session system for agent execution and result tracking
- All changes must comply with Parthenon’s security, audit, and observability conventions

## Multi-Tenancy Note

When multi-tenancy is enabled (see [Multi-Tenancy](multi-tenancy.md) and [Strict Tenant Isolation](strict-tenant-isolation.md)), tenant context travels with every verified request, agent sessions are tenant-bound, and an external agent's access is confined to its owning tenant's resources and decision tools. Internal service calls require a valid signed tenant context and fail closed when it is missing. With multi-tenancy disabled (the default), behavior is unchanged — the deployment operates as the root tenant's workspace.
