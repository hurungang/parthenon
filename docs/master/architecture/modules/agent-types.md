# Agent Types

```mermaid
flowchart TB
    ATE[Agent Type Editor]
    BME[SOP/Skill Binding Manager]
    CFG[System Configuration]
    AR[Agent Runtime]
    PGS[Plan Generation Service]
    BVS[Binding Validation]
    RR[Role Resolver]
    DB_Bindings[(SOP & Skill Bindings)]
    CH[Communication Hub]
    CC[Control Center]

    ATE --> BME
    BME -->|ordered entry list| CH
    CFG -->|Select workflow generation model| CH
    CH --> BVS
    BVS --> RR
    BVS -->|validated| CC
    CC --> DB_Bindings
    CC -->|config with curated bindings| CH
    CH --> AR
    AR --> PGS
    PGS --> DB_Bindings
    PGS -->|no bindings| CC
```

```mermaid
flowchart LR
    SI[System Instruction]
    B0{Bindings exist?}
    B1[Merged Ordered Binding List]
    B2[All Role-Assigned SOPs / Skills]
    P[Plan Context]
    R[Runtime Instruction]

    SI --> B0
    B0 -->|Yes| B1
    B0 -->|No| B2
    B1 --> P
    B2 --> P
    B1 --> R
    B2 --> R
```

## Execution Guardrails & I/O Contract

- **Max Delegation Depth** — no platform upper bound: the value is validated only as non-negative, and the per-agent-type setting is the **sole** depth limit for conversational and task agents alike. Agent types that never configured a value keep the platform default behaviour.
- **Declared result type** — every non-conversational agent type declares `text` / `markdown` / `json` / `typed`. `typed` requires a data type and a data type requires `typed`; the legacy `auto` state is read-only and normalises to `text`. Conversational agent types expose no result type and are always `markdown`.
- **Input contract slot** — a non-conversational agent type may be assigned an input data type; structured input is then validated against it before dispatch, and the launch surface offers a structured entry form derived from it. Conversational agent types keep their conversation input and carry no contract.
- **One contract unit** — input and output selection reference the same registry data type definition, so a data type edit changes both sides consistently.
- **In-dialog contract preview** — the agent type dialog shows a read-only preview of the selected input and output schema, expanded one level for child references and marked for list fields. The preview follows the current selection and issues no writes.

## Agent Preview Topology

The agent preview surfaces render the agent's effective topology through the shared topology renderer. Every preview includes the **Communication Hub** as a static platform node (broker · agent gateway · MCP) connected to the agent by a dashed platform-messaging edge — for both conversational and typed/plan topologies. The [Agent Management Panel](agent-management-panel.md) renders the hub instead as a vertical bar between the Capabilities and Tools zones of its zoned graph; the hub is a diagram element only, with no runtime call to the Communication Hub service.

```mermaid
flowchart LR
    ATD[Agent Type Details Dialog]
    CTX[Conversation Topology<br/>incl. hub node]
    APC[Agent Plan Content]
    PPM[Plan Preview Modal]
    HUBF[withCommunicationHub Helper]
    RDR[Shared Topology Renderer]
    PT[Panel Topology Canvas<br/>zoned mode]
    CH[Communication Hub<br/>node / bar]

    ATD --> CTX
    ATD -->|plan tab| APC
    APC --> HUBF
    PPM --> HUBF
    CTX --> RDR
    HUBF -->|append hub node| RDR
    PT -->|zoned graph with hub bar| RDR
    RDR --> CH
```

- **Agent Type Details Dialog** — conversation topology includes the hub node; the plan tab renders through the plan content component.
- **Contract slots** — the topology renders contract states deliberately rather than as blanks: a task agent's input slot shows its assigned input contract (or `None`), a conversational input shows `Conversation`, and the output slot shows the **declared result type** — except for conversational agent types, whose output is fixed to `Markdown` with no selector. Only genuinely unfilled slots use dashed placeholders.
- **Plan previews** — both plan surfaces append the hub node client-side at render time via the shared helper.
- **Agent Management Panel** — zoned composition of the draft, including the hub bar; see [Agent Management Panel](agent-management-panel.md).
- **Plan context** — a skill's non-MCP bindings resolve through the tenant-scoped virtual tool id, so decision tools appear in the plan prompt, step-type rules and topology as `decision____<name>` with their generated description. Creating, editing or deleting a bound decision tool — or editing a data type that tool consumes — expires the agent type's authored plans exactly like a skill or SOP edit (see [Optimization & Plans](control-center/optimization-and-plans.md)).

## Third-Party Exposure via Clients

An agent type may be exposed to third parties through one or more **clients**: each client is bound to exactly one agent type and grants access to its *input interface* (conversational turn or typed submit) via the Communication Hub integration surface. A client carries a `secret` or `publishable` credential and is **not** an identity — the agent type always runs with its own identity + role as configured. See [Third-Party Agent Integration](third-party-agent-integration/architecture.md).
