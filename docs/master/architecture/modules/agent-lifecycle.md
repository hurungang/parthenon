# Agent Lifecycle

## Overview

An agent progresses through a well-defined lifecycle: an admin **defines** an agent type (with a role, model reference, and identity), the platform **provisions** its identity in the `ai_agents` realm, and callers **launch** sessions asynchronously through the Agent Session Queue. The Agent Runtime (powered by the **LangChain deep agent** framework) executes each session via an observe → reason → act loop, coordinating permission evaluation, model resolution, skill execution, and execution log capture.

## Session Definition, Enqueue, and Dispatch

```mermaid
sequenceDiagram
    participant Admin as Platform Admin
    participant API as Platform API
    participant IdP as ai_agents Realm
    participant AJQ as Agent Session Queue
    participant AR as Agent Runtime
    participant APM as Permission Manager
    participant MCS as Model Config Service
    participant ELS as Execution Log Store

    Admin->>API: Define agent type (role + model_id + identity)
    API->>IdP: Provision agent user identity
    IdP-->>API: Identity created
    Note over API: Agent type ready for execution

    API->>AJQ: Enqueue session (type + input)
    AJQ-->>API: Session ID (accepted async)
    AJQ->>AR: Dispatch session
    AR->>APM: Evaluate role permissions
    APM-->>AR: Allowed skills and tools
    AR->>MCS: Resolve provider for model_id
    MCS-->>AR: Provider endpoint and credentials
    AR->>ELS: Write system instruction and user prompt
```

## Execution Loop and Completion

```mermaid
sequenceDiagram
    participant AR as Agent Runtime
    participant LLM as LLM Provider
    participant SE as Skill Engine
    participant ELS as Execution Log Store
    participant RS as Result Store
    participant AJQ as Agent Session Queue

    loop LangChain observe-reason-act loop
        AR->>LLM: Inference call
        LLM-->>AR: Response or tool calls
        AR->>SE: Execute skill (if tool call)
        SE-->>AR: Skill result
        AR->>ELS: Append reasoning step
    end
    AR->>RS: Persist result envelope<br/>(status · declared result type · payload · validation)
    AR->>AJQ: Mark session complete
```

## Lifecycle Phases

### 1. Type Definition (Admin)

An administrator defines an agent type through the Platform API, specifying the linked agent role, the `model_id` referencing a Model Config, the assigned agent identity, and behavioural constraints. The platform provisions a dedicated user identity for the agent type in the `ai_agents` realm of the identity provider.

### 2. Session Enqueue

A caller (Web UI or internal service) launches an agent session by submitting the agent type and input to the Platform API. The API enqueues the request in the Agent Session Queue, which immediately returns a Session ID. Execution is fully asynchronous — the caller polls for status and result.

### 3. Dispatch and Permission Evaluation

The Agent Session Queue dispatches the session to the Agent Runtime. Before any LLM or tool call, the runtime:

1. Validates that the agent identity is explicitly assigned to the agent role (queries `agent_role_identities`).
2. Calls the Agent Permission Manager to evaluate the role's SOP and Skill assignments and resolve the complete allowed tool set.
3. Calls the Model Config Service to resolve the provider endpoint and the call-scoped credential material matching the agent type's `model_id` via the `enabled_models` lookup. Decryption happens inside Control Center; nothing is stored in Agent Runtime.
4. Receives the run's **resolved I/O contract** as a read-only snapshot: the declared result type, the input contract and the output contract from the data type registry, all resolved in Control Center. The snapshot is not re-resolved mid-run, so a data type edited during execution is evaluated consistently for that run.

Structured input is validated against the input contract **before** dispatch — invalid input is rejected with field-level errors and no run starts.

If identity-role validation fails, the session fails immediately with a permission error — no LLM or tool calls are made.

### 3a. Optimized-Plan Check and Scripted Execution

At dispatch, the Script-First Dispatcher checks for a serving optimized
composition (`OptimizedImplementationPlan`):

- If a **fresh** plan exists (ready, fresh, and not marked `requires_fix`),
  the run follows the model-authored composition: `fully_scripted` plans
  execute as a zero-LLM sandboxed script; otherwise the composition's scripts
  are exposed as invocable tools the LLM orchestrates. Sandbox violations and
  resource-cap terminations are **unconditional LLM-fallback triggers** with
  the reason recorded — a run never fails solely because a script failed. A
  fallback attributed to an optimized artifact marks the plan `requires_fix`
  with recorded feedback, so it is never re-served as healthy.
- If no fresh plan exists, the run proceeds on the base plan's LLM path
  (below). Plan authoring is a **separate, explicit Optimize action** (see
  below) — a normal Run never optimizes.

See [Sandboxed Scripting](sandboxed-scripting.md).

### 3b. Plan Authoring and Optimize (Separate Actions)

Plan authoring and optimization are operator actions, never phases of a run:

| Action | Preconditions | Model |
|---|---|---|
| **Run** | The agent type is executable | The agent type's runtime model |
| **Generate plan** (explicit) | Not a conversational agent type; an authoring model is configured | The workspace authoring model |
| **Optimize** (one-shot) | At least one successful execution; an authoring model is configured | The workspace authoring model |
| **Optimization conversation** | Operator may view/optimize the agent type; a usable optimizer or authoring model | The optimizer model, falling back to the authoring model |

When a precondition fails the action is disabled with an explanation and
nothing is authored — there is no fallback model. Optimization runs as a
dedicated command execution on Agent Runtime, reading a bounded state window
and verifying script syntax and tool invocation; the agent type's identity,
role, and grants are unchanged, and no separate optimizer agent exists.

### 3c. Token Preflight (Execution Gate)

Before any execution is dispatched (including delegated subagents), the Communication Hub Agent Gateway runs a token-health preflight against Control Center: expired tokens **block** the execution (422, re-auth message), tokens expiring within 7 days **warn** without blocking, healthy tokens proceed. No token material ever reaches Agent Runtime. See [Communication Hub Architecture](communication-hub/architecture.md#execution-preflight-gate) and [Token Refresh Service](token-refresh.md).

### 4. Execution Log Capture

Before the first LLM inference call, the Agent Runtime writes the full system instruction and user prompt to the Execution Log Store, keyed by `session_id`. This ensures the log reflects exactly what was sent to the model. Subsequent reasoning steps and tool calls are appended throughout the LangChain executor loop.

### 5. LangChain Observe → Reason → Act Loop

The Agent Runtime drives the LangChain deep agent executor. In each loop iteration:

- **Observe** — The agent receives the current context (messages, tool results).
- **Reason** — The LLM produces a response or a structured tool call.
- **Act** — The runtime routes tool calls to the Skill Engine, which executes the permitted MCP tools and returns results.

The loop continues until the LLM produces a final answer or a session limit is reached.

### 5a. Human-in-the-Loop Intervention — Suspend and Resume

During the observe-reason-act loop, an agent may call the `human_intervene` system tool to pause execution and request human input. When this occurs:

1. The Agent Runtime pauses the turn and writes its paused state as an **opaque checkpoint to Control Center** (through the Communication Hub), keyed by the conversation session.
2. The Communication Hub routes the tool call to Control Center for persistence.
3. Control Center persists the `InterveneRequest` record with `status=pending`, the resume index entry (validity window, claim), and the authoritative activity state `waiting_for_human`; it emits an `intervene_request_created` notification event.
4. The turn pauses — no further LLM or tool calls are made on that instance, and nothing about the pause depends on that instance staying alive.
5. An operator (or business user viewing the live execution log stream) views the request through the Web UI and submits a response (approval Yes/No, choice selection, or free-form text).
6. The response flows: Web UI → Communication Hub → Control Center, where the response is persisted, the request status becomes `responded`, and the activity state moves out of waiting in the same transaction.
7. Control Center signals resume through the Communication Hub to **an Agent Runtime instance able to load the checkpoint** — not necessarily the one that paused it.
8. That instance claims the turn, reloads the checkpoint, and injects the response value as the `human_intervene` tool's return value.
9. The observe-reason-act loop resumes with the human input available to the agent; the confirmed write applies at most once.

This suspend/resume cycle also applies to the inline intervene popup on the execution log streaming page — when a user is viewing live logs and the agent triggers an intervene request, a popup appears directly on the log page. After the user responds, the popup closes and the stream resumes automatically.

### 5b. Non-Conversational Delegation with HITL

When a **delegated sub-agent** in a non-conversational session calls `human_intervene`, the intervention request follows a different routing path:

1. The sub-agent's `human_intervene` call arrives at the Communication Hub without a `conversation_session_id`.
2. CH's `InterventionRouter` detects the absence of a `conversation_session_id` and falls through — the request is not routed to a conversation WebSocket client.
3. Instead, CH's **Task Delegation Event Router** pushes a `task_intervene_request` event through the parent agent's execution log NDJSON stream.
4. The parent `AgentJob` transitions to `waiting_for_human` status.
5. The execution log viewer renders an inline intervention dialog (approval, choice, or text) at the point of the intervention event.
6. The operator responds inline — the response flows: execution log viewer → CH → CC for persistence.
7. CC signals resume through CH to AR, which restores the sub-agent's execution with the response value.
8. The parent agent's delegation loop resumes and emits a `delegation_resumed` event.

Delegation depth is bounded **only** by the agent type's configured maximum — for conversational and task agents alike. A delegated run inherits its recorded depth from the parent job and may delegate further while `current depth + 1` stays within that configured maximum, so a chain can extend as deep as the operator configured. The **Delegation Depth Guard** in Agent Runtime blocks a call that would exceed the configured limit and emits a `delegation_depth_blocked` event that names the configured limit; there is no platform cap and no forced single level. Cycle detection, the delegated-step budget, the iteration budget, timeouts, and token budgets are unaffected.

### 6. Result Persistence and Completion

Every completion — success, failure, termination, or conversational turn — yields the **Agent Result Envelope** (status, declared result type, payload, contract reference, validation status). The runtime validates the payload against the output contract and hands the envelope to Control Center, which persists it with its declared result type and validation status alongside the full conversation history and complete execution log; the Agent Session Queue then marks the session as complete. A failed run produces a failed envelope with an error category and no synthesised payload.

```mermaid
sequenceDiagram
    participant CC as Control Center
    participant AR as Agent Runtime
    participant DB as Platform DB

    CC->>AR: Dispatch session + read-only contract snapshot
    AR->>AR: Execute · normalize outcome into the envelope
    AR->>CC: Validate payload against the output contract
    CC-->>AR: Validation verdict
    AR->>CC: Persist envelope (status · result type · payload · contract)
    CC->>DB: Store result with declared type and validation status
    AR->>CC: Mark session complete
```

The Agent Instance Dashboard surfaces session status, filtering by state (running / waiting_for_human / completed / failed / cancelled) and time range. See [Agent Instance Dashboard](agent-instance-dashboard.md) and [Execution Logs](execution-logs.md).

## Conversational Activity & Pause Lifecycle

A conversational turn has two lifecycles that must always agree: what the assistant is *doing*, and whether a pause is *answerable*. Both are owned by Control Center, so both survive a restart, a reconnect, a rolling deploy, or a different serving instance.

### Activity State Lifecycle

```mermaid
stateDiagram-v2
    [*] --> thinking : turn starts
    thinking --> using_tool : tool call
    thinking --> delegating : delegation
    using_tool --> thinking : result
    delegating --> thinking : result
    thinking --> waiting_for_human : pause for input
    using_tool --> waiting_for_human : pause for input
    waiting_for_human --> thinking : answer accepted
    thinking --> finished : reply delivered
    using_tool --> finished : reply delivered
    waiting_for_human --> timed_out : window closed
    thinking --> failed : error
    thinking --> timed_out : heartbeat stopped
    finished --> [*]
    failed --> [*]
    timed_out --> [*]
```

- **One authoritative record** — Control Center writes it; Agent Runtime originates transitions and Communication Hub forwards them. A reconnecting client is hydrated from it rather than from a live socket.
- **Freshness is heartbeat-driven** — a working state stays truthful because the heartbeat refreshes it, so a live-but-quiet turn is not mistaken for a dead one.
- **Terminal always terminates** — `finished`, `failed`, and `timed out` are terminal. A working state whose heartbeat stopped (crash, restart, abandoned turn) resolves as an unexpected termination with an actionable message, never as an eternal spinner.

### Intervention & Resume Lifecycle

```mermaid
flowchart LR
    A[Turn pauses] --> B["Awaiting human input<br/>answerable on any instance"]
    B -->|approved| C["Resumed<br/>claimed by one instance"]
    B -->|denied| R["Resolved · nothing written"]
    B -->|"window closed or work ended"| E["No longer resumable<br/>one actionable message"]
    B -->|"service restart or failover"| B
    C -->|"write applied once"| D["Resolved · outcome recorded once"]
    D --> F["Confirmation folded read-only<br/>input re-enabled"]
    R --> F
    E --> F
```

| Situation | Outcome |
|---|---|
| Approved inside the validity window | Resumed on an instance that can load the pause; the confirmed write lands once |
| Denied, or answered with free text | Turn continues on the agent's model-driven path; nothing is written for a denial |
| Answered outside the window, or the work was ended | Terminal and not resumable, with the reason and a "repeat the request" path |
| Duplicate response | Returns the stored outcome; no second dispatch and no second write |
| Service restart or failover while waiting | The pause stays actionable — the state is durable, not process-local |
| Turn dies mid-flight | Resolved to a terminal failure; the operator can resend immediately |

A displayed pause is always backed by a live resume record, so "waiting for your input" can never coexist with an unresumable turn, and a dead confirmation is never offered as an actionable dialog.

## Conversational Session Lifecycle

For **conversation-type agents** (agents with `input_type = 'conversation'`), the platform provides persistent, user-named sessions with extended lifecycle management beyond the core agent execution lifecycle.

### Conversation Session State Machine

```mermaid
stateDiagram-v2
    [*] --> active : User creates session
    active --> closed : User ends session
    active --> archived : User archives session
    active --> error : Unrecoverable error
    closed --> [*]
    archived --> [*]
    error --> [*]
```

### Conversation Session Manager

The **Conversation Session Manager** orchestrates session lifecycle transitions and enforces ownership validation:

| Operation | Lifecycle Transition | Validation |
|---|---|---|
| **Create** | `null → active` | Authenticated user; validates agent type is conversation-type; sets `triggered_by_user_id` from JWT |
| **Resume** | (no transition) | User must own the session; returns full turn history with tool call records |
| **End** | `active → closed` | User must own the session; session no longer accepts new messages |
| **Archive** | `active → archived` | User must own the session; session excluded from default active listing |

All session management operations are user-scoped — users can only access their own sessions.

### Session Auto-Naming

When a new conversation session is created, the session starts with `title: null`. After the first user message is received and stored, the Communication Hub triggers the **Session Auto-Namer** as a background task:

1. Auto-namer constructs a title-generation prompt from the first user message
2. Calls the agent type's configured LLM via Model Config Service
3. Writes the generated title to the `ConversationSession` record
4. Pushes a `title_update` WebSocket event to the active client

Title generation is asynchronous and does not block the user's message processing. If the LLM call fails, the auto-namer falls back to a truncated version of the first user message (first 50 characters).

### Relationship to Agent Session Queue

The `ConversationSession` record is promoted from an internal execution detail to the primary user-facing session entity. It carries:

- `agent_job_id` — foreign key to the active `AgentSession` record (nullable; set when an execution is spawned)
- `title` — auto-generated session title (nullable until first turn completes)
- `triggered_by_user_id` — foreign key to the platform user who started the session
- `updated_at` — timestamp of last turn or status change; used for sorting sessions by recency

The Agent Session Queue continues to manage the core execution lifecycle (pending → running → complete / failed), while the Conversation Session Manager extends this with user-facing session persistence and lifecycle state (active → closed / archived).
