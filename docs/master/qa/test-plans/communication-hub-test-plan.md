# Communication Hub Test Plan

## What to Test

### Message Routing
- Route messages from Web UI clients to the correct agent session
- Route agent-to-agent messages to the correct recipient agent
- Session context consistency: messages delivered in correct order within a session
- Dead-letter handling: undeliverable messages logged, not silently dropped

### WebSocket Delivery
- Two WebSocket clients both receive broadcasts correctly
- Client reconnect after disconnect: missed messages replayed from session context
- Hub restart: existing WebSocket connections gracefully disconnected with reconnect signal

### Agent-to-Agent Relay
- Inter-agent message delivery routed via Communication Hub (not direct)
- SOP delegation: parent agent delivers sub-task to child agent; result relayed back
- Relay preserves message integrity (no content modification)
- Target resolution by agent type slug; unavailable target can trigger runtime fallback provisioning path
- A2A deny path blocks requests when target slug is outside the derived allow-list

### Session Context Consistency
- Conversation history appended correctly for each message turn
- Session context retrieved correctly for resumed sessions
- Concurrent sessions do not bleed context across session boundaries

### Conversational Resume Dispatch & Checkpoint Relay (resumable-agent-turn-persistence)
- A conversational intervention answer is dispatched to Agent Runtime **once** and produces **one** outcome turn under duplicate or concurrent responses (stored-outcome short-circuit; no second reply pushed).
- The live socket receives exactly one reply per turn; a reply produced while the turn is re-pausing during resume is withheld until the new pause point is persisted.
- Checkpoint save/load payloads are relayed **byte-for-byte**; signed tenant headers are forwarded from CC and never minted or re-signed by CH.
- A payload above the configured byte cap is rejected with a typed relay error (413) and nothing is forwarded; CC 4xx/5xx repays as typed errors.
- CH persists none of the resume/checkpoint state (no DB access) and reaches CC only through the shared internal egress client.
- A dispatch failure caused by service unavailability is retryable (transient), never surfaced as a terminal turn failure while the confirmation is still valid.

**Test files:** `backend/tests/communication_hub/test_resume_router_dispatch.py`, `backend/tests/communication_hub/test_turn_checkpoint_relay.py`, `backend/tests/integration/test_multitenant_auth_chain.py`, `backend/tests/integration/test_internal_allowlist_partitioning.py`.

### Conversational Activity Status Pipeline (persistent-agent-activity-state)
- Every Agent Runtime activity transition is forwarded to Control Center and the normalized status is pushed to the live socket (a dropped forward = a stale bubble).
- On connect, CH hydrates the persisted activity record so a reconnecting client sees the in-flight state immediately.
- Status forwarding failures are swallowed and never break the turn; the activity routes are present in the CH internal allowlist (403 `endpoint_not_allowlisted` regression).

**Test files:** `backend/tests/unit/test_communication_hub_activity_client.py`, `backend/tests/unit/test_internal_allowlist_activity.py`.

### Tool Authorization Flow (Security Segregation)
- Communication Hub requests authorization from Control Center for every tool call (no bypass or caching of auth decisions)
- Communication Hub caller scope is enforced by Control Center allowlist (hub can call only hub-allowlisted internal endpoints)
- Communication Hub calling Agent Runtime-only internal endpoints is denied with explicit authorization failure and structured deny event
- Non-allowlisted internal endpoints are denied by default before handler execution
- Tool call with valid agent certificate and sufficient permissions: Control Center returns `authorized=true` with identity token; Hub executes tool using Control Center-provided token
- Tool call with valid certificate but insufficient permissions: Control Center returns 403; Hub returns 403 to Agent Runtime with reason `insufficient_permissions`; tool NOT executed
- Tool call with invalid or expired certificate: Control Center returns 401/403; Hub returns error to Agent Runtime; tool NOT executed
- Tool call with revoked certificate: Control Center returns 403 with "Certificate revoked: {reason}"; Hub returns 403; tool NOT executed
- All authorization outcomes logged before tool execution (authorization decision audit trail)

### Security Routing Guarantee
- Communication Hub forwards identity tokens to MCP tool servers (from Control Center), NOT to Agent Runtime
- Communication Hub does NOT accept identity tokens from Agent Runtime for tool calls; token must come from Control Center authorization response
- Metadata responses routed from Control Center to Agent Runtime do NOT contain identity tokens (hub validates before forwarding)

### Authorization Failure Handling
- Authorization failure produces explicit error with actionable message; no silent failure
- Token refresh failure (503 from Control Center): Hub returns 503 to Agent Runtime with "Identity token refresh failed: {reason}"
- All 4xx/5xx responses from Control Center propagated with correct status code and message

### Tool Routing (Name Resolver)
- `system____send_notification` routed to internal Notification Service handler, not to MCP Hub
- `system____save_data`, `system____get_data` and `system____get_output` routed to internal system-tool handlers, not to MCP Hub
- Retired `system____save_result` is not a registered system tool: it is rejected as an unknown system tool and never reaches a result handler
- `system____get_recipient_group` routed to internal Notification Service handler
- `<server>____<tool>` where server is a registered MCP server → routed to MCP Hub for proxying
- Unknown server name → 404 response to Agent Runtime with "Unknown tool server: {server}"
- Name with invalid format (wrong separator count) → 400 response
- `system____*` calls are not forwarded to any MCP server
- Routing decision logic is entirely within Communication Hub; no routing code exists in Agent Runtime

### Service Trust Boundaries (Communication Hub)
- Communication Hub attempts direct PostgreSQL connection → connection refused (no `DATABASE_URL` configured)
- Communication Hub fetches session data via Control Center data APIs only
- CommHub bootstrap: certificate issued by Control Center; subsequent requests use mTLS
- Certificate renewal: CommHub renews before expiry without connection interruption

### Guardrail Outcome Forwarding (add-agent-execution-guardrails)
- Forwarded runtime outcomes preserve guardrail stop metadata and do not remap stop reason values
- A2A forwarding paths preserve downstream guardrail terminal outcomes for parent-session triage
- Hub remains transport-only: no guardrail policy ownership and no guardrail persistence side effects

### MCP Protocol Server (add-mcp-protocol-server)
- Protocol handshake: external MCP client completes `initialize` over the CH MCP endpoint and receives negotiated server capabilities and version
- Protocol ordering: methods other than `initialize` are rejected until a session is initialized
- `tools/list` permission filtering: catalog filtered to exactly the tools permitted by the API key's bound role (system tools + proxied MCP tools), no more, no less
- `tools/call` routing & authorization: permitted system tools route to the CC system-tool endpoint; permitted proxied MCP tools route to the CC MCP proxy; unauthorized calls rejected before routing
- Canonical tool-name mapping: bare system-tool names vs. `slug____tool` namespaced proxied names resolved in both directions
- Dual-transport consistency: `initialize`/`tools/list`/`tools/call` behave identically over Streamable HTTP (POST JSON-RPC, session-header resolution, newline-delimited responses) and SSE (event-stream `endpoint` announcement + message-posting)
- Session lifecycle: state transitions, TTL/idle cleanup, identity-context isolation, cross-transport session reuse
- Identity-token & secret non-exposure: resolved identity token and credentials held server-side only; never serialized into any client-visible response
- `load_skills` over the protocol: available as a system tool, returns full definitions/schemas/`updated_at`; `since` incremental sync matches REST behavior
- No regression: existing internal mTLS cert path and REST `/mcp/tools/load_skills` unchanged

## Critical Scenarios

### Scenario: Authorized Tool Execution
- **WHEN** Agent Runtime sends a tool call with a valid client certificate, **THEN** the Hub forwards it to Control Center for authorization.
- **WHEN** Control Center validates the cert, resolves permissions, and returns `authorized=true` with a token, **THEN** the Hub executes the tool with that token and returns the result to Agent Runtime.

### Scenario: Unauthorized Tool Call Blocked
- **WHEN** Agent Runtime requests a tool not in its permission set, **THEN** Control Center returns 403.
- **WHEN** Control Center denies authorization, **THEN** the Hub returns 403 to Agent Runtime, does not execute the tool, and logs the outcome.

### Scenario: Certificate Revocation in Flight
- **WHEN** a tool call is in-flight and an admin revokes the agent certificate before the Hub validates it, **THEN** the Hub detects the revocation and returns 403.
- **WHEN** a revoked certificate is detected, **THEN** the tool is not executed.

### Scenario: Guardrail Stop Propagation
- **WHEN** a downstream runtime ends execution with a guardrail stop reason, **THEN** the Hub forwards the response without changing the stop reason or category fields.
- **WHEN** guardrail terminal outcomes are forwarded, **THEN** parent-facing session views receive the same terminal guardrail semantics.

### Scenario: MCP Protocol Handshake & Tool Invocation
- **WHEN** a client sends `initialize` with a supported protocol version, **THEN** the server returns a successful result with negotiated capabilities and version.
- **WHEN** a client sends `tools/list` before `initialize`, **THEN** the server rejects the request (protocol ordering error).
- **WHEN** an authenticated client invokes a permitted tool via `tools/call`, **THEN** the call routes to CC (system-tool endpoint or MCP proxy) and returns the result.
- **WHEN** a client invokes a tool outside its permitted set, **THEN** the server returns an authorization error and the tool is not executed.

### Scenario: Identity-token Non-exposure
- **WHEN** a client authenticates with a valid API key, **THEN** the resolved identity token and credentials remain server-side and appear nowhere in any response.

### Scenario: System Tool Routing and the Retired Result Tool
- **WHEN** Agent Runtime sends `system____save_data` (or `get_data` / `get_output`), **THEN** the hub routes it to the internal system-tool handler and no MCP server is contacted.
- **WHEN** Agent Runtime sends `system____save_result`, **THEN** the hub reports an unknown system tool and creates no result record; the run continues.
- **WHEN** the final result is produced, **THEN** the hub relays the completion envelope to Control Center byte-identically and stores nothing itself.

## Edge Cases
- Hub restart during active tool call: in-flight tool call fails with clear error; agent session transitions to failed
- Redis pub/sub failure: Hub logs error, attempts reconnect, active sessions surfaced as degraded
- Concurrent authorization requests: Hub handles concurrent cert validation + permission resolution without race conditions

## Test File References

### Backend — Unit Tests
- `backend/tests/unit/test_communication_hub.py` — message routing, WebSocket delivery, relay logic
- `backend/tests/unit/test_a2a_communication.py` — A2A message relay and slug-target request path coverage
- `backend/tests/unit/test_a2a_core_flow.py` — A2A requester/receiver lifecycle baseline behaviors
- `backend/tests/unit/test_control_center_comm_hub_client.py` — revocation contract path and internal client wiring between Communication Hub and Control Center
- `backend/tests/unit/test_mcp_protocol_server.py` — `initialize`/`tools/list`/`tools/call` JSON-RPC dispatch, capability negotiation, protocol ordering
- `backend/tests/unit/test_mcp_session_manager.py` — session state transitions, TTL/idle cleanup, identity-context isolation
- `backend/tests/unit/test_tool_registry_bridge.py` — permission-filtered catalog build, canonical tool-name mapping, system vs. proxy dispatch authorization
- `backend/tests/unit/test_mcp_streamable_http.py` — Streamable HTTP `POST` JSON-RPC handling, session-header resolution, newline-delimited responses
- `backend/tests/unit/test_mcp_sse_transport.py` — SSE event-stream `endpoint` announcement and message-posting path

### Backend — Integration Tests
- `backend/tests/integration/test_communication_hub.py` — integration-level routing, session context consistency, concurrent session isolation
- `backend/tests/integration/test_authorization_flow.py` — full authorization chain exercised through Communication Hub: certificate validation + permission resolution + token provision; `certificate_validation_log` population; denied and authorized outcomes
- `backend/tests/integration/test_internal_allowlist_partitioning.py` — caller-scoped allowlist enforcement for Communication Hub and deny on Agent Runtime-only endpoints
- `backend/tests/integration/test_internal_deny_audit_events.py` — deny-by-default evidence with structured deny event fields
- `backend/tests/integration/test_websocket_communication_hub.py` — websocket delivery integration path
- `backend/tests/integration/test_mcp_protocol_server.py` — full MCP handshake → list → call through the CH app with a mocked CC proxy (system + proxied tools)

### E2E Tests
- `e2e/tests/agent-security-segregation.spec.ts` — **Real Backend Integration**: tool call authorization with certificate, permission denial (403), revocation enforcement; verifies hub correctly routes authorization decisions
- `e2e/tests/service-segregation-security-audit.spec.ts` — **Real Backend Integration**: internal authorize and system-tools denial paths, revocation contract endpoint path, browser API/WS-only boundary assertions
- `e2e/tests/conversations.spec.ts` — message routing and conversation history
- `e2e/tests/agent-runtime.spec.ts` — execution trigger path coverage through hub forwarding boundaries
- `e2e/tests/comm-hub-websocket.spec.ts` — communication hub websocket coverage
- `e2e/tests/websocket-communication-hub.spec.ts` — websocket routing and delivery checks

---

## strict-tenant-isolation Update (2026-10)

Communication Hub verifies and forwards signed tenant context on all hops: WS chat, tool routing, conversation dispatch, and internal HTTP egress; MCP protocol `tools/list` / `tools/call` served per tenant for API-key clients.

Test files added (verified present):

- `backend/tests/communication_hub/test_ws_chat_signed_tenant_forwarding.py` — signed tenant context verification and forwarding on the WS chat path
- `backend/tests/communication_hub/test_tool_routing_tenant_forwarding.py` — tool routing stamps/verifies the bound tenant on forwarded calls
- `backend/tests/communication_hub/test_conversation_dispatch_tenant_forwarding.py` — conversation dispatch forwards tenant context
- `backend/tests/communication_hub/test_internal_http_egress.py` — internal HTTP egress carries signed tenant headers

E2E: N/A — backend-only change.

---

## unified-agent-io-contract Update (2026-11)

The hub stays **transport-only** while relaying the universal Agent Result Envelope: it forwards delegation hand-offs and session results byte-identically and interprets no payload semantics.

- A completed or failed delegation envelope crosses the hub unchanged (shape-preserving relay), and the hub stores no result state of its own.
- The delegated **declared result type** travels with the hand-off so the parent can classify the boundary without parsing.
- Child input is validated before dispatch upstream; an invalid child input never creates a session.
- No database access, no contract interpretation, and no tenant-header minting are introduced (forward-only receiver).

**Test files (verified present):**
- `backend/tests/communication_hub/test_a2a_envelope_passthrough.py` — completed + failed envelope pass-through, no stored state
- `backend/tests/test_service_segregation_structure.py` — structural proof that the hub holds no DB/contract dependency
