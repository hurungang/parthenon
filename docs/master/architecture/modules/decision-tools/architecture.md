# Decision Tools Architecture

## Overview

Decision tools are user-definable decision-making modules that behave exactly like Parthenon's built-in system tools. They are the second decision-making pathway alongside LLM skills — a skill, an agent, or an external MCP client invokes a decision tool instead of routing the judgment to an LLM. Decision tools resolve through the same system-tool registry, naming convention (`decision____<name>`, four-underscore separator shared with `system____`), permission model, and grants as system tools. Skills themselves are unchanged. All decision-tool records, lookups, grants, and invocations are tenant-contained: names are unique per tenant, and `decision` is a reserved MCP server slug alongside `system`. Provider configuration and execution live in Control Center; for the provider/model side, see [Decision Models Architecture](../decision-models/architecture.md).

## Component Architecture

```mermaid
flowchart LR
    FE[Frontend Authoring UI]
    ADMIN[Platform Admin]
    CH[Communication Hub<br/>MCP registry bridge]
    AR[Agent Runtime]
    MCP[External MCP Clients]
    subgraph CC["Control Center"]
        DTR[Decision Tool Registry<br/>AgentDataType refs, tenant-scoped names]
        AI[AI Authoring Assistant<br/>reuses skill draft generation]
        PCS[Provider Config + Test Connection]
        DEE[Decision Execution Engine<br/>confidence gate]
        DRS[Decision Result Store]
    end
    DB[(PostgreSQL)]
    TS[TypeSafe API]

    ADMIN -->|provider key write-only| PCS
    FE -->|author tools, draft questions| DTR
    AI --> DTR
    FE -->|tool picker for skills<br/>decision____ alongside system____| CH
    AR -->|call decision____tool| CH
    MCP -->|tools/list + tools/call| CH
    CH -->|forward via system-tools path| DTR
    DTR --> DEE
    PCS --> DEE
    DEE --> TS
    DRS --> DB
    DTR --> DB
```

## Key Properties

- **Tool registry** — CRUD for decision tools: question sets (Choice / Score / Noul), state preset, and an **input** reference to an existing Agent Data Type record (no ad-hoc schemas). A selected data type contributes its full resolved definition — one-level child references, list fields, and the source view — so the input a tool consumes matches what agent-type I/O contracts use. Selection stays a **read-only registry choice**: decision tools never define their own schema. Definitions are validated, and the tool description is auto-generated from the purpose, the input type and the contract fields. Authoring is gated on a configured decision provider.
- **Explicit returned shape** — on save the decision tool service **materialises the answer contract** (one field per question: key, type, required, options or rubric) and a **signature of the input data type**, and persists both with the tool. Readiness is `input data type + non-empty contract`; a legacy output data type seeds a contract for tools authored without questions and is otherwise retired from readiness, execution, description and deletion protection.
- **Callability** — a single `Enabled` switch gates invocation; there is no separate lifecycle-status dimension.
- **Tenant containment** — tool names are unique per tenant; identical names in different tenants never collide. The `decision` MCP server slug is reserved so no external MCP server can shadow the namespace.
- **Authoring assistance** — the authoring form detects backtick-quoted state placeholders in question instructions and suggests state mappings; an AI-assisted endpoint (the same generation mechanism behind the skill editor) drafts questions and state mapping from the tool description and the chosen input data type.
- **Execution engine** — resolve tool → apply state preset → dispatch all questions in one parallel evaluation → normalize typed answers → confidence gate (high = auto, medium = confirm, low = escalate).
- **Result storage** — every execution is persisted (tool, state snapshot, answers, probabilities, confidence, gate outcome) and auditable like existing tool executions.
- **Segregation respected** — Control Center is the only component that decrypts the provider key (call time only, through the credential vault) and calls the external vendor; Communication Hub brokers only; agents receive structured answers, never credentials.

## Output Contract, Input Signature & Plan Expiry

The contract is the tool's **returned shape**, derived from its questions and persisted on save; the editor previews it live from the questions on the form and compares it with the saved contract. The input signature records the referenced input data type at save time, so the editor can warn that the input has **drifted** (fields added, removed, or re-typed) and ask for a deliberate re-save — the warning clears when the signature is re-captured. Execution derives questions from the stored contract when no manual questions exist; the contract is descriptive, and provider answers are not re-validated against it.

Changes propagate as **plan expiry**, not silent staleness: creating, editing or deleting a decision tool expires the authored plans of every agent that reaches it — through a direct skill binding, a role grant, or an SOP step. Editing a data type a decision tool consumes does the same through the tool, and refreshes the generated descriptions of the tools that reference it. Stamping only marks plans out of date; regeneration stays an explicit operator action, and a stale plan's optimized plan and compiled scripts are neither served nor advertised. Decision tools appear in the plan-authoring context and topology as `decision____<name>`.

```mermaid
flowchart LR
    EDIT["Create · edit · delete<br/>decision tool"] --> DTS["Decision tool service<br/>contract · input signature · description"]
    DTS --> TOOL[("Decision tool<br/>persisted contract")]
    DTYPE["Referenced data type edit"] --> FAN
    EDIT --> FAN["Plan-expiry fan-out<br/>skill · role grant · SOP step"]
    TOOL --> FAN
    FAN --> STAMP["Stamp config-changed<br/>(Control Center)"]
    STAMP --> STALE["Authored plans stale<br/>serving refused · explicit re-author"]
```

## Invocation Flow

```mermaid
sequenceDiagram
    participant A as Agent / MCP Client
    participant CH as Communication Hub
    participant CC as Control Center
    participant V as Decision Vendor

    A->>CH: tools/call decision____<name>
    CH->>CC: forward via system-tools path (tenant-scoped)
    CC->>CC: resolve tool definition + provider config, decrypt key
    CC->>V: evaluate (state + all questions, parallel)
    V-->>CC: typed answers, probabilities, confidence
    CC->>CC: confidence gate
    CC->>CC: persist execution result
    CC-->>CH: structured result
    CH-->>A: structured result (no credentials)
```

## Data Model (business entities)

```mermaid
erDiagram
    TENANT ||--o{ DECISION_TOOL : "owns (name unique per tenant)"
    DECISION_TOOL }o--|| AGENT_DATA_TYPE : "input contract (input only)"
    DECISION_TOOL ||--|| DECISION_CONTRACT : "returns persisted answer contract"
    DECISION_TOOL }o--o| AGENT_DATA_TYPE : "legacy output reference (seed only)"
    DECISION_TOOL ||--o{ DECISION_QUESTION : "question set"
    DECISION_TOOL }o--o{ DECISION_MODEL : "targets one enabled model"
    DECISION_TOOL ||--o{ DECISION_EXECUTION_RESULT : "executions"
```

- **Decision Tool** — tenant-scoped tool module with auto-generated description; grantable like any system tool.
- **Decision Contract** — the persisted answer shape derived from the tool's questions (one field per question, with options or rubric) plus the input signature captured at save time.
- **Decision Question** — Choice / Score / Noul question with instructions, criteria, and state placeholders.
- **Agent Data Type** — consumed as **input only**; the legacy output reference seeds a contract for tools authored without questions and no longer blocks data-type deletion.
- **Decision Execution Result** — auditable record of one invocation (answers, probabilities, confidence, gate outcome).
- **Skills are unchanged** — skill definitions reference decision tools through the existing tool binding, listed as `decision____<name>` in the skill-editor tool picker.
