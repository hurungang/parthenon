# Sandboxed Scripting & LLM Mocking

Software 3.0 agent workflows can be executed as **sandboxed, model-authored
Python scripts** in Agent Runtime, with a first-class **LLM Mock Layer** for
zero-LLM test runs. This page covers the execution model, the runtime
boundary, and the security invariants. Engine internals, guard symbols,
settings and mock hooks belong to the
[technology reference](../../technology/modules/sandboxed-scripting/tech-spec.md).

## Sandboxed Script Engine (Agent Runtime)

Model-authored script source executes in a hardened, fail-closed sandbox that
exists only inside Agent Runtime:

- **Compile-time restriction** — disallowed constructs fail closed with a
  typed validation error before anything runs.
- **Audited baseline, seeded wholesale** — runtime globals come from
  RestrictedPython's own audited safe baseline (plus its required guard
  hooks), not from construct-by-construct allowlisting. This is what makes
  ordinary Python work inside the sandbox — tuple unpacking and augmented
  assignment included. There is **no `import` statement** and no
  dynamic-evaluation construct, and filesystem, network, database and
  subprocess access all fail closed.
- **Documented guards layered on the baseline** — nothing is patched in ad
  hoc; each guard is part of the capability contract and is covered by a test:
  - **MCP-only tools facade (egress)** — the script's ONLY external binding is
    an injected, session-bound tool client: the same mTLS path and dual
    identities as the agent loop, per-call token injection by Communication
    Hub, and script provenance tagging. Scripts never hold credentials.
  - **Read-only context binding** — workflow inputs are the only way data
    enters a script; the binding carries no credentials or identity tokens.
  - **Resource caps** — per-version CPU, memory and wall-time limits with
    platform defaults. A breach terminates the execution safely (the service
    process and event loop stay healthy), records a human-readable reason, and
    is marked as a sandbox termination.

```mermaid
flowchart TB
    subgraph AR["Agent Runtime — execution only, no datastore"]
        DISP["Script-First Dispatcher<br/>serves fresh · ready · not requires-fix"]
        SB["Sandbox<br/>restricted compile · audited baseline<br/>documented guards · resource caps"]
        LLM["LLM path<br/>unconditional fallback"]
        ENV["Agent Result Envelope<br/>one result shape"]
    end

    subgraph CC["Control Center — sole database owner"]
        VAL["Sandbox validation<br/>compile check · safety scan · secret-shape guard"]
        REG[("Script registry<br/>draft → verified → compiled → retired")]
        PLAN[("Implementation plan<br/>+ freshness · requires-fix")]
    end

    CH["Communication Hub<br/>session-bound tool client · per-call token"]
    TOOLS["MCP tools"]

    REG --> VAL
    VAL -->|"validated version"| DISP
    PLAN -->|"ready and fresh"| DISP
    DISP -->|"script path"| SB
    DISP -->|"no usable plan"| LLM
    SB -->|"only egress · no credential"| CH
    LLM --> CH
    CH --> TOOLS
    SB -->|"violation · cap breach · contract mismatch"| LLM
    SB --> ENV
    LLM --> ENV
    ENV -->|"attributed fallback"| PLAN
```

One audited baseline replaces incremental guard patching. Any future guard
must be added to the capability contract and given a test — the baseline
itself is never edited piecemeal.

Script contract: the source defines an entry point that receives the context
and the tool facade and returns a JSON-able dict.

## Model-authored composition (two-layer plan model)

The base implementation plan stays a plain high-level step list. The
workflow composition is authored by a **separate Optimize action** — never a
mode of Run. A normal run uses the agent's own system and skill instructions
on the agent type's runtime model and never becomes an optimization mission.

```mermaid
flowchart LR
    OP[Operator] -->|Run| EXEC[Execution<br/>script-first · LLM fallback]
    OP -->|"Generate plan<br/>(explicit only)"| AUTH{Authoring model<br/>configured?}
    OP -->|Optimize| GATE{Successful execution<br/>and authoring model?}
    GATE -->|no| OFF[Disabled with explanation]
    GATE -->|yes| OPT[Optimization command run<br/>bounded state read]
    AUTH -->|no| OFF
    AUTH -->|yes| PLAN[(Implementation plan)]
    OPT --> OPLAN[(Optimized plan<br/>+ authored scripts)]
    OPLAN -->|ready and fresh| EXEC
    EXEC -->|"optimized script falls back"| MARK[requires_fix<br/>+ recorded feedback]
    MARK -->|re-optimize| OPT
```

**Authoring happens on one workspace model, on request only.** Every
authoring path — Skill/SOP workflow generation, implementation plans, and
optimized plans — resolves the tenant's **authoring model** setting on
Control Center; the agent type's runtime model never authors plans, so a
cheap runtime model cannot cap plan quality. When the setting is unset,
disabled, or removed, generation and Optimize are unavailable with a clear
message and **no fallback model**. Nothing is authored on agent create or
update, on a configuration change, or on a schedule — the Plan Preview is an
explicit Generate action. Conversational agent types have no plan or
optimization surface.

**Bounded, realistic verification.** The optimization run reads the agent's
current plan and a bounded, latest-first window of execution logs, authors
the composition (sandboxed Python script segments, LLM bridges, decision
steps, and the fully-scripted mark), and verifies **script syntax plus
correct tool invocation** — not identical results — with an explicit
high-confidence stop rule. On success it persists a separate **optimized
plan**, distinct from the base plan.

**Plan status and requires-fix.** Status spans generating, ready,
needs-feedback, failed, requires-fix, and retired. A ready plan whose later
execution falls back is marked **requires-fix** with auto-recorded feedback:
it is never re-served as healthy, and execution stays on the model-driven
path. Re-optimization never reopens a plan — a new plan is authored and the
prior one is retained as retired. No unattended re-optimization runs.

**Conversational optimization.** The same flow is also reachable as an
**optimization-mode conversation on the agent type itself** — no separate
optimizer agent, identity, or role: the session *is* the agent type, so its
role and tool grants are inherently the scope and can never be widened. The
operator sees activity, can be asked what is missing, and replay against
recorded reference data stays the default. When replay cannot prove a script,
the only escape is a **single explicitly approved live test**: one saved
script version runs once in the sandbox under the agent's own identity, and
the approval is consumed in Control Center so no standing live access can be
inherited. Deny, silence, timeout, or expiry leaves the session replay-only.

The shipped Optimized Plan / Scripts UI is captured as an interactive
prototype in [docs/master/ux/prototype/](../../ux/prototype/index.html) — that
prototype, not an aspirational mock, is the reference for this module's UX.

**Script validation** in Control Center is a validator / normalizer of that
model-authored Python: restricted compile check, AST safety scan (no imports,
no I/O calls, no dunder traversal), secret-shape guard, and resource-cap
annotations. Validation failure keeps the candidate in draft with a recorded
reason. No step is ever auto-appended.

**Serving rule (freshness gate):** the Script-First Dispatcher serves the
optimized composition only while it is ready, fresh, and **not** marked
requires-fix: a fully-scripted plan runs with zero LLM; otherwise the scripts
are exposed as invocable tools and the LLM orchestrates. An absent, stale,
requires-fix, or failed optimized plan falls back to the base plan's LLM
path.

## Step Contracts & the Scriptability Verdict

Script steps and the boundaries between them are **contract-checked**, and
whether a step may run without a model is decided from its **declared**
result type — never from the appearance of a payload:

| Boundary result type | Classification | Consequence |
|---|---|---|
| Typed, JSON | Scriptable | A step may consume or produce it with no LLM |
| Text, markdown | Semantic bridge | No script step may parse it; an LLM step must interpret it |
| Conversational turn | Always a semantic bridge | Fixed to text; never scriptable, never a typed hand-off |
| Legacy auto | Normalised to text on read | Never silently becomes scriptable |

- **Contract mismatch is a fallback trigger, not a run failure** — a step
  whose input or output does not satisfy its declared step contract routes to
  the LLM path with the reason recorded, exactly like a sandbox violation or a
  resource-cap breach.
- **A fully-scripted run requires every boundary to be typed or JSON** — plan
  validation in Control Center is the binding authority; a single text or
  markdown step or hand-off rejects the claim, and no Agent Runtime path may
  assert scriptability on its own.
- **Envelope in outcome reporting** — each script step's result is reported
  inside the Agent Result Envelope, so the step result, the declared contract,
  and the run outcome are recorded in one shape rather than per-surface forms.

## Execution, fallback & accounting

- The Script-First Dispatcher runs whole-script versions in the sandbox or
  authored script segments inside step graphs; every tool call flows MCP-only
  through the injected client.
- Sandbox violations and cap terminations are **unconditional LLM fallback
  triggers** recorded against the execution — a run never fails solely
  because a script failed. Fallbacks attributable to an optimized artifact are
  reported so Control Center can mark that plan requires-fix.
- Script execution logs are **humanized one-liners** (step name, what ran,
  natural-language outcome summary) — no truncated JSON blobs.
- Token savings are **measured** against the reference LLM run's real usage
  where known; estimates exist only on historical rows.

### Outcome semantics — partial failure (recorded, not auto-detected)

The script-execution outcome carries four values: success, validation
failure, fell back, and partial failure.

Partial failure exists so that a semantic tool failure is *representable* on
the execution record: a tool can return an upstream error report inside a
**successful** transport envelope, and such a run must not be recorded as a
success. **What shipped is the outcome value itself.** Automatic
semantic-error detection (inspecting successful envelopes for error reports)
and the fallback / repair / re-optimization reactions were **explicitly
deferred by product decision** — nothing writes that outcome today.

The accepted mitigation is defensive script authoring: model-authored scripts
inspect the payload they receive and raise or branch on an error report
rather than assuming a happy shape. A raised script error is a script
failure, which already triggers the unconditional LLM fallback — so the
reaction path is preserved without the detector.

```mermaid
flowchart TD
    S["Script calls a tool"] --> R["Tool returns payload"]
    R -->|"transport error"| TE["Typed error"]
    R -->|"error report inside<br/>successful envelope"| DF["Script handles<br/>payload shape defensively"]
    DF --> TE
    R -->|"healthy result"| OK["outcome = success"]
    TE --> FB["outcome = fell back<br/>→ unconditional LLM fallback"]
    DF -.->|"would record"| PF["outcome = partial failure<br/>value shipped · detection DEFERRED"]
```

Partial failure is drawn as a **dashed** branch on purpose: the value is part
of the contract, but nothing populates it yet. When detection is
implemented, the fallback / repair / re-optimization reactions attach there.

## LLM Mock Layer

A deterministic mock model provider is selectable through configuration —
test environments only; production default is off:

- **scripted** — deterministic hand-authored responses keyed by prompt
  substring; unmatched prompts fail loudly.
- **record** — captures request, response and usage only (never API keys or
  identity tokens; credential-shaped payloads are rejected server-side) into
  mock recordings persisted by Control Center over its internal API. Agent
  Runtime never touches the database.
- **replay** — deterministic replay of a recorded interaction; unmatched
  calls fail loudly.

The Control Center semantic-bridge endpoint is served by the same mock layer
in mock modes, so model-backed script steps run zero-LLM in tests.
Prompt-assertion helpers support deterministic test assertions against
recorded request payloads.

## Compliance

Segregated services (sandbox and mock layer are in-process Agent Runtime
components; recordings persist through a Control Center internal endpoint);
scripts run only in Agent Runtime; only Control Center connects to
PostgreSQL; scripts receive no credentials; scripts' only egress is the
injected MCP client.

Optimization adds no privilege surface: plan authoring, the optimizer and
authoring model settings, the requires-fix flag, and the single-use live-test
approval ledger all live in Control Center, while Agent Runtime receives only
model and mission identifiers. An approved live test is one sandbox run of one
approved script version under the agent type's own identity and existing
grants — it grants no new tools, no credential, and no standing access.
