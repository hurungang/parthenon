# Execution Logs

Execution and session history are also answerable **read-only** through the Control Center Assistant, under `agent::trails` `read`: status, timing, agent, and failure reason are returned as facts, with no preview, no approval and no write path — the observation family registers no write verb.

```mermaid
sequenceDiagram
    participant CHAT as Conversation UI
    participant UI as Instance Detail View
    participant CH as Communication Hub
    participant AR as Agent Runtime
    participant CC as Control Center
    participant DB as Platform DB

    CH->>AR: Start session
    AR->>CH: Request effective guardrail policy
    CH->>CC: Route policy request
    CC->>DB: Read policy and governance state
    DB-->>CC: Policy snapshot
    CC-->>CH: Effective policy
    CH-->>AR: Effective policy
    AR->>CH: Publish chat status events
    CH-->>CHAT: Forward status and delegation snippets
    AR->>AR: Append execution events and guardrail checks
    AR->>CC: Stream incremental execution-log entries
    CC-->>UI: Push live append-only execution updates
    alt Guardrail stop
        AR->>CH: Publish stop reason and terminal status
        CH->>CC: Route governance outcome
        CC->>DB: Persist governance event
        CH-->>CHAT: Display terminal timeout or failure state
        CH-->>UI: Display terminal guardrail stop
    else Completed
        AR->>CH: Publish completion status
        CH-->>CHAT: Display completion state
        CH-->>UI: Display completion
    end
```

```mermaid
sequenceDiagram
    participant LOG as Execution Log Viewer
    participant AR as Agent Runtime
    participant CH as Communication Hub
    participant CC as Control Center
    participant DB as Platform DB

    AR->>CH: Delegation status event + delegated declared result type
    CH->>CC: Persist delegation_started / waiting / resumed / blocked
    CC-->>LOG: Push delegation event via NDJSON stream
    AR->>CH: Delegation depth check against the configured maximum
    CH->>LOG: Push delegation_depth_blocked naming the configured limit
```

```mermaid
flowchart TB
    SR[Guardrail stop reason taxonomy]
    CYC[Delegation cycle detected]
    ITER[Cumulative iteration budget exceeded]
    DEP[Delegation depth exceeds configured maximum]
    DSB[Delegated-step budget exceeded]
    TMO[Execution timeout exceeded]
    TOK[Token policy terminal stop]
    DEN[Invalid or missing effective policy]

    SR --> CYC
    SR --> ITER
    SR --> DEP
    SR --> DSB
    SR --> TMO
    SR --> TOK
    SR --> DEN
```

## Result Rendering

Results are not shaped per surface: the execution log, the result repository, the exports, and the session view all **render from the Agent Result Envelope plus its declared result type**. The declared type is visible to the operator, and each result carries exactly one content type — `typed` / `json` render as structured JSON, `markdown` as markdown, `text` as text. A validation failure shows the recorded verdict with the raw output as fallback; a failed run shows the error with no payload; legacy results render with the type the backend resolves on read.

## Delegation Status Timeline

The execution log viewer includes a **Delegation Status Timeline** that renders delegation lifecycle events in real time. Events are emitted by the Agent Runtime for non-conversational agent executions:

- `delegation_started` — parent agent initiated delegation to a sub-agent (purple icon); the event carries the delegated result's **declared result type**
- `delegation_waiting` — sub-agent is executing, parent waiting (amber icon)
- `delegation_resumed` — sub-agent completed, parent resumed (green icon)
- `delegation_depth_blocked` — depth guard blocked a delegation attempt because it would exceed the agent type's **configured** maximum (red icon)
- `delegation_timeout` — sub-agent exceeded timeout (red icon)
- `delegation_failed` — sub-agent encountered runtime error (red icon)

These events are delivered through the existing NDJSON live log stream and require no manual refresh. Previously persisted events are replayed on stream reconnect.

A session's log stays **single-agent scoped**: it shows that agent's own plan, tool, and reasoning events, plus a delegation card whose progress peek covers **direct children only**. A delegated agent's own onward delegation is filtered out of the parent's peek, and deeper levels are reached one hop at a time by drilling into the delegated agent's log — there is no recursive aggregation and no chain-wide query. Because chains are bounded only by the configured guardrail, trees can be deeper than one level; the per-session scoping is what keeps them readable.

## Task Intervention Dialog

When a delegated sub-agent in a non-conversational execution calls `human_intervene`, the execution log viewer displays an **inline intervention dialog** at the event position in the timeline:

- **Approval mode**: Approve/Deny buttons
- **Choice mode**: Radio-button list with selectable options
- **Text mode**: Textarea with Submit button
- After response: "Response submitted" resolved state
- After expiry: "Request no longer valid" overlay with disabled controls

A persistent **Intervention Pending Banner** (sticky, top of log) appears when the inline dialog is dismissed or scrolled out of view while an intervention is pending. The banner includes a "Respond Now" button that scrolls to and focuses the inline dialog.
