# Tool Execution

## Overview

When an LLM response includes a tool-call request, the Agent Engine delegates execution through a three-layer chain: **Skill Engine → MCP Hub → External MCP Server**. This separation keeps agent logic decoupled from tool implementation and allows tools to be registered, versioned, and secured independently.

For external MCP clients (Copilot, Claude, Cursor, custom agents), the standard `tools/list` and `tools/call` methods reuse this same **Skill Engine → MCP Hub → External MCP Server** chain via the Communication Hub's Tool Registry Bridge — no separate execution path is introduced.

## Single-Tool Execution

```mermaid
sequenceDiagram
    participant AE as Agent Engine
    participant SE as Skill Engine
    participant MCP as MCP Hub
    participant CS as Credential Store
    participant EXT as MCP Server

    AE->>SE: Execute skill (role check)
    SE->>MCP: Invoke tool
    alt Standard session
        MCP->>CS: Decrypt named session credentials
        CS-->>MCP: Session credentials
        MCP->>EXT: Tool call (stored credentials)
    else Passthrough session
        Note over MCP,EXT: Forward agent JWT as Bearer token
        MCP->>EXT: Tool call (Authorization: Bearer agent JWT)
    end
    EXT-->>MCP: Tool result
    MCP-->>SE: Result
    SE-->>AE: Skill output
```

## SOP Orchestration Sequence

```mermaid
sequenceDiagram
    participant AE as Agent Engine
    participant SE as Skill Engine
    participant SOPORCH as SOP Orchestrator
    participant MCP as MCP Hub
    participant CS as Credential Store
    participant EXT as MCP Server

    AE->>SE: Execute SOP skill
    SE->>SOPORCH: Execute ordered steps
    loop Each step
        alt Skill-invocation step
            SOPORCH->>SE: Invoke skill step
            SE->>MCP: Invoke tool
            MCP->>CS: Decrypt session credentials
            CS-->>MCP: Session credentials
            MCP->>EXT: Tool call
            EXT-->>MCP: Tool result
            MCP-->>SE: Result
            SE-->>SOPORCH: Step result
        else Agent-delegation step
            SOPORCH->>AE: Delegate to sub-agent
            AE-->>SOPORCH: Delegation result
        end
    end
    SOPORCH-->>SE: SOP result
    SE-->>AE: Skill output
```

## System Tools — Suspend-on-Call Pattern

Most system tools execute synchronously and return a result to the agent's loop. The `human_intervene` tool follows a different pattern:

1. **Suspend-on-call** — When the agent calls `human_intervene`, execution suspends immediately. No result is returned at call time.
2. **Out-of-band response** — An operator responds through the Web UI. The response is persisted to the `InterveneResponse` table.
3. **Resume with result** — The Agent Runtime restores the suspended execution and injects the operator's response as the tool's return value.

This suspend-on-call vs return-on-response difference is unique to `human_intervene` among system tools. The tool call still flows through the standard Communication Hub routing chain, but the response arrives asynchronously through a separate resume signal rather than inline in the tool execution path.

When a **delegated sub-agent** in a non-conversational execution calls `human_intervene`, the response arrives through the execution log viewer path rather than the conversation WebSocket or dashboard poll path. The CH `InterventionRouter` detects no `conversation_session_id` and falls through to the log stream delivery path, where the Task Delegation Event Router pushes the intervention request as an NDJSON event to the parent agent's log viewer.

For SOP executions, the **agent-delegation step** passes through the Delegation Depth Guard before the sub-agent is spawned. The check compares the caller's recorded depth plus one against the agent type's **configured maximum** — never a fixed single level — so a chain may extend as deep as the operator configured. A call that would exceed the configured maximum is blocked and a `delegation_depth_blocked` execution event naming that limit is emitted; cycle detection and the step, iteration, timeout, and token guardrails are unaffected.

## Execution Chain

### Skill Engine

The Skill Engine is the first handler. It resolves the requested skill by name, enforces role-based access (checking the caller's role membership before proceeding), and determines whether the skill maps to a single tool call or a multi-step SOP. Skills bind one or more tools using server-slug-prefixed tool names (e.g. `github/create_issue`), allowing a single skill to span multiple MCP servers.

### SOP Orchestrator

The SOP Orchestrator executes an ordered sequence of steps defined on a SOP skill. Each step carries a type: **skill-invocation** steps route back through the Skill Engine to invoke a named skill (with its own tool bindings); **agent-delegation** steps hand off to the Agent Engine to run a sub-agent. Per-step instruction guidance is applied before each step executes. The Orchestrator collects step results and returns a consolidated output to the Skill Engine.

### MCP Hub

The MCP Hub acts as a proxy and session manager for all registered MCP tool servers. It supports two session types:

- **Session-based** — each server has one or more named sessions with credential bindings. Credentials are stored as tenant-bound protected envelopes at registration time and decrypted only in Control Center at tool-call time; they are never returned in plaintext and never reach Agent Runtime or the hub's transport.
- **Passthrough** — the executing agent's JWT is extracted from the request context and forwarded as the `Authorization: Bearer` header. The Credential Store is bypassed entirely; the receiving MCP server performs its own identity validation against the Keycloak `ai_agents` realm.

The hub also maintains a bidirectional tool-to-skill index, enabling both skill → tools lookup and reverse tool → skills membership queries.

### External MCP Servers

Admin-registered tool servers that implement the Model Context Protocol. Each server exposes one or more tools. The MCP Hub proxies requests to the appropriate server under the correct named session and returns the tool result back up the chain.

## Script-Initiated Tool Calls (Software 3.0)

Sandboxed scripts in Agent Runtime call tools through the **same chain** as the LLM agent loop — Skill Engine → MCP Hub → External MCP Server — via the injected session-bound tool client. There is no separate script tool path: identical permission resolution, identical per-call token injection, and the same dual identities as the owning agent session. Each script-originated call carries a **provenance tag** (`script` vs `llm`) and, where applicable, the script version, recorded for audit.

```mermaid
sequenceDiagram
    participant SR as Sandboxed Script
    participant SE as Skill Engine
    participant MCP as MCP Hub
    participant EXT as MCP Server

    SR->>SE: Tool call (provenance=script,<br/>session identities)
    SE->>MCP: Invoke tool (same resolution path)
    MCP->>EXT: Per-call token injection
    EXT-->>MCP: Result
    MCP-->>SR: Result (audit: script provenance)
```

### Tool-Result Outcome: `partial_failure`

A tool call has two failure planes, and the chain treats them differently:

- **Transport failure** — tool not found, HTTP error, timeout. The chain
  raises a typed error, the sandbox surfaces it as a script failure, and the
  unconditional LLM fallback reacts (recorded as `fell_back`).
- **Semantic failure** — the MCP server answers HTTP 200 but the payload is
  an error report (upstream service failed, business rule rejected).
  Transport reports success; only the payload is wrong.

Script execution records carry the outcome enum `success` /
`validation_failure` / `fell_back` / `partial_failure`, and
`partial_failure` is the designated home for the semantic case.
**Status: recorded-but-not-auto-detected** — the enum value shipped, but no
component inspects successful envelopes for error reports yet, and the
fallback / repair / re-optimization reactions keyed on that value were
deferred by product decision. The accepted mitigation is defensive script
authoring: a script inspects the payload it receives and raises on an error
report, which routes the run through the existing fallback path.

```mermaid
flowchart LR
    C["Tool call<br/>(script or LLM)"] --> CH["Skill Engine → MCP Hub"]
    CH --> EXT["External MCP Server"]
    EXT -->|"HTTP error / timeout"| TE["Typed error<br/>→ unconditional LLM fallback<br/>outcome = fell_back"]
    EXT -->|"HTTP 200 + error report"| SEM["Semantic failure"]
    SEM --> DEF["Script raises on payload shape<br/>(defensive authoring)"]
    DEF --> TE
    SEM -.->|"would record"| PF["outcome = partial_failure<br/>shipped · detection deferred"]
    EXT -->|"HTTP 200 + good payload"| OK["outcome = success"]
```

## Multi-Turn Tool Use

The sequence above shows a single tool-call round-trip. In practice, the LLM may request multiple tool calls in succession — each one traverses the same Skill Engine → MCP Hub → MCP Server chain before the final response is returned to the user.
