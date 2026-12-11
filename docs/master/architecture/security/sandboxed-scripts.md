# Sandboxed Scripts — Security

Model-authored scripts execute in a fail-closed sandbox inside Agent
Runtime. This page is the security view only — the execution model lives in
[Sandboxed Scripting](../modules/sandboxed-scripting.md).

## Invariants

- **No I/O of any kind** — filesystem, network, subprocess, and database
  access all fail closed; the only egress is the injected session-bound
  tool client (MCP-only).
- **Baseline-only** — restricted compile; runtime globals seeded wholesale
  from RestrictedPython's audited safe baseline (plus pre-bound safe
  modules) with only documented guards layered on top; no `import`
  statement, no dynamic-evaluation constructs.
- **Resource caps** — per-version CPU, memory, and wall-time limits with
  safe termination; a breach kills the execution safely, records the
  event, and falls back to the LLM path (a run never fails solely because
  a script failed).
- **No credentials reach scripts** — scripts bind to the agent session
  under the agent's dual identities; tokens are injected per call by
  Communication Hub and never handed to script code. A **secret-shape
  guard** at validation rejects credential-shaped strings in script
  source before anything runs.

## Failure Modes and Their Bounds

```mermaid
flowchart TB
    IN["Model-authored script source"]
    REJ["Rejected before execution<br/>stays draft · reason recorded"]
    SEC["Secret-shape guard<br/>credential-shaped content"] --> REJ
    IN --> C{"Restricted compile<br/>and safety scan pass?"}
    C -->|no| REJ
    C -->|yes| R["Audited baseline + documented guards<br/>no imports · no dynamic evaluation"]
    R --> E{"Attempt outside the<br/>capability contract?"}
    E -->|"filesystem · network<br/>subprocess · database"| X2["Fails closed<br/>typed violation"]
    E -->|"cap breach<br/>CPU · memory · wall time"| X3["Safe termination<br/>service and event loop stay healthy"]
    E -->|no| OK["Tool call only, through Communication Hub<br/>per-call token injected · never handed to script"]
    X2 --> FB["Unconditional LLM fallback<br/>a run never fails because a script failed"]
    X3 --> FB
    FB --> LOG["Recorded outcome<br/>+ human-readable log line"]
    OK --> LOG
```

Each failure is bounded the same way: nothing escapes the sandbox, the
owning run continues on the LLM path, and the reason is attributed in one
recorded shape. There is no degraded mode in which a violating script
continues.

## Sandbox Choice Rationale

An in-process hardened interpreter (RestrictedPython) was chosen over a
separate WASM-style runtime: no serialization boundary on every tool call
or model-backed step, direct integration with session binding, injected
client, caps, and observability, and no second supply chain — sufficient
given MCP-only egress and no untrusted-user scripting (out of scope).
