# System Overview

## Service Segregation Invariants

Four rules hold for every diagram and flow in this folder. They are not negotiable by feature design:

- **Three fully segregated backend services** — Control Center, Agent Runtime, and Communication Hub, each with one job.
- **Agents run only in Agent Runtime** — including every conversational turn, optimization-mode conversation, sandboxed script, and approved live optimization test.
- **Only Control Center connects to the database** — every other service reaches state through Control Center's internal API. Agent Runtime holds no datastore, and Communication Hub gains no data access.
- **Agents never receive sensitive data** — identity tokens, database credentials, provider secrets, encryption **key material and per-tenant data keys** stay outside Agent Runtime; tokens are injected per tool call by Communication Hub, and model/authoring identifiers cross service boundaries as identifiers only. No key, key fragment, or unwrapped secret ever reaches Agent Runtime or Communication Hub.

## Secret Protection at Rest

The rules above extend to stored credentials. Values a component must replay on an outbound call (provider keys, MCP client secrets, identity tokens, notification credentials, decision-vendor keys, the platform email credential) are stored only as **tenant- and record-bound envelopes** — one family binds to **platform scope** instead, because it belongs to no tenant; values that never need replaying (API keys, invitation tokens, passwords) are one-way hashed and unrecoverable. Four properties hold:

- **Control Center is the sole crypto holder** — it owns the key service and performs every encrypt/decrypt. Agent Runtime and Communication Hub hold no key, no key fragment, and no data key, and never decrypt.
- **The root key lives outside the database** — only *wrapped* per-tenant data keys are persisted, so a database copy or backup without the operator-held key yields nothing decryptable; a missing, placeholder, or weak key refuses startup in production, with no degraded mode and no plaintext fallback.
- **Every value is bound to its tenant, location and record** — ciphertext cannot be replayed into another tenant, field, or record, and loss of the key is unrecoverable by design. An envelope's scope may be **platform** rather than tenant: it is then bound to the platform settings record that owns it, with no tenant and no tenant parent.
- **Rotation is routine and responses never echo values** — re-wrapping and re-encrypting are resumable and non-blocking, legacy rows stay readable until upgraded, API responses return configured indicators, and omitting a secret on update preserves it.

See [Secret Protection & Key Custody](security/secret-protection.md) for the envelope and binding guarantees, key lifecycle, failure boundaries, and the protection audit.

## Infrastructure & Configuration

The setup tool is an operator-invoked component that provisions external infrastructure before the runtime services start. It is not part of the running system — it runs once during environment initialization and is safe to re-run (all operations are idempotent).

```mermaid
flowchart TB
    OP[Operator]
    SETUP[setup/ tool]
    KC[(Keycloak)]
    DB[(PostgreSQL)]
    RD[(Redis)]
    CA[Certificate Authority]

    OP -->|invokes| SETUP
    SETUP -->|provisions realm, clients, roles| KC
    SETUP -->|verifies schema, seeds data| DB
    SETUP -->|bootstraps root CA| CA
    SETUP -->|validates| RD
```

### Runtime Startup Validation & Configuration Resolution

At startup, each service validates that external infrastructure is reachable. Configuration is resolved in priority order: environment variables (primary), YAML config files (fallback), and built-in defaults (last resort). On startup, every service logs which source was used for each infrastructure connection.

The **platform email integration** is an outbound dependency, not a startup-blocking one: it is operator-configured in platform settings and is required for self-serve onboarding and password-lifecycle mail. Its absence never prevents Control Center from starting, never affects federated sign-in, and degrades only the email-dependent account steps — visibly and honestly. It adds no service, no endpoint and no trust path.

```mermaid
flowchart TB
    ENV[Environment Variables<br/>1. Primary]
    YAML[YAML Config Files<br/>2. Fallback]
    DEF[Built-in Defaults<br/>3. Last Resort]
    CC[Control Center]
    AR[Agent Runtime]
    CH[Communication Hub]
    KC[(Keycloak)]
    DB[(PostgreSQL)]
    RD[(Redis)]

    ENV -->|config resolution| CC
    YAML -->|config resolution| CC
    DEF -->|config resolution| CC

    CC -->|validates reachability| DB
    CC -->|validates reachability| KC
    CC -->|validates reachability| RD
    CC -->|seeds internal data| DB

    AR -->|validates CC reachability| CC
    AR -->|certificate bootstrap| CC

    CH -->|validates CC reachability| CC
    CH -->|validates reachability| RD
    CH -->|certificate bootstrap| CC
```

## Workflow Execution

Agent workflows execute through a script-first strategy with unconditional
LLM fallback: when a serving, sandbox-validated script version exists for
the workflow, Agent Runtime executes model-authored sandboxed Python
(RestrictedPython, MCP-only egress, resource caps) instead of the LLM loop;
any sandbox violation or resource-cap breach falls back to the LLM path with
a recorded reason — a run never fails solely because a script failed. The
composition follows a **two-layer plan model**: the base implementation plan
stays a plain high-level step list, while a **separate Optimize action** —
never an option on Run — authors the optimized composition (script segments,
LLM bridges, output decision) as a separate `OptimizedImplementationPlan`,
served only while fresh.

Run and Optimize are independent operator actions. A normal Run uses the
agent's own instructions on the agent's runtime model and never becomes an
optimization mission; Optimize is gated (a successful execution and a usable
authoring model are both required) and executes as a dedicated command
mission. All plan authoring — Skill/SOP workflow generation, implementation
plans, optimized plans — runs on **one workspace authoring model**, a
tenant-scoped setting resolved by Control Center and never the agent's
runtime model; generation happens only on explicit request. A ready plan
whose script later fell back is marked `requires_fix` with recorded feedback
and is never re-served. Absent, stale, retired, or requires-fix plans fall
back to the base-plan LLM path.

Optimization is also available as a human-gated **optimization-mode
conversation on the agent type itself** — no separate optimizer agent,
identity, or role: the conversation *is* the agent type, with its own role
and tool grants. It runs on a tenant-scoped **optimizer model** that falls
back to the authoring model when unset — never the agent's runtime model.
Reference-transcript replay is the default verification, and a live
verification is one explicitly approved script run under the agent's own
identity, consumed once. In test environments the LLM Mock Layer
serves deterministic model responses so runs complete with
zero LLM API usage.

```mermaid
flowchart LR
    OP[Operator] --> RUN[Run<br/>agent instructions · runtime model]
    OP --> OPT[Optimize<br/>gated · authoring model]
    OP --> GEN[Generate plan<br/>explicit request only]
    OP --> OC[Optimization conversation<br/>on the agent type]
    RUN --> EXEC[Execution<br/>script-first · LLM fallback]
    GEN --> AUTH[Workspace authoring model<br/>tenant setting]
    OPT --> AUTH
    AUTH --> PLAN[(Optimized plan)]
    PLAN -->|ready & fresh| EXEC
    OC -->|replay verify · one approved live run| PLAN
    EXEC -->|optimized script falls back| FIX[requires_fix<br/>+ recorded feedback]
    FIX --> OPT
```

See [Sandboxed Scripting](modules/sandboxed-scripting.md).

```mermaid
flowchart LR
    AU[Author or Reviewer]
    UI[Workflow Authoring UI]
    CFG[System Configuration]
    CH[Communication Hub]
    AR[Agent Runtime]
    EA[External AI Agent]
    CCA[Control Center APIs]
    CCTX[Governed Context]
    DB[(Platform DB)]
    OBS[Observability]
    AUD[Governance Audit]

    AU --> UI
    AU --> CFG
    CFG --> CH
    UI -->|Generate and preview workflow| CH
    UI -->|Runtime control dashboard| CH
    CH --> AR
    AR -->|Context request| CH
    CH --> CCA
    CCA --> DB
    CCA --> CCTX
    CCTX --> CH
    CH --> AR
    AR --> CH
    AR --> OBS
    CCA --> OBS
    CCA --> AUD
    UI -->|Terminate selected node| CCA
    CCA -->|Forward terminate| CH
    CH --> AR
    EA -->|API Key| CH
```

```mermaid
flowchart LR
    RQ[Workflow generation request]
    CH[Communication Hub]
    AR[Agent Runtime]
    PV[Pre-Execution Validator]
    RM[Runtime Guardrail Monitor]
    FS[Guardrail Fail-Safe Handler]
    CC[Control Center]
    DB[(Platform DB)]
    ST[Workflow status with stop reason]
    CL[Author or Scheduler]

    RQ --> CH
    CH --> AR
    AR --> PV
    PV -->|Fetch policy and governed context| CH
    CH --> CC
    CC --> DB
    CC --> CH
    CH --> AR
    AR --> RM
    RM -->|Any guardrail exceeded| FS
    FS --> ST
    CH --> ST
    ST --> CL
```

## Agent I/O Contract & Result Envelope

Two cross-cutting invariants hold on **every** execution path — one **contract unit** for input and output, and one **result shape** for what a run produces:

- **One contract unit** — a registry data type serves as an agent type's input contract, output contract, or both, and is the only place a contract is defined. Each non-conversational agent type declares one result type (`text` / `markdown` / `json` / `typed`); `typed` requires a data type and a data type requires `typed`. Conversational agent types declare nothing and are always `markdown`.
- **Only Control Center resolves contracts** — declared result type, input contract, and output contract are resolved once at dispatch, and Agent Runtime receives a **read-only contract snapshot**. A data type edited mid-run is evaluated consistently for that run; the snapshot is never re-resolved mid-execution.
- **One result shape on every path** — LLM loop, fully-scripted run, delegated step, conversational turn, and failure all hand their raw outcome to one normalizer that emits the **Agent Result Envelope** (status, declared result type, payload, contract reference, validation status). Per-surface result shapes do not exist, and a failure produces a failed envelope rather than a synthesised payload.
- **Consumers read the same facts** — execution logs, the result repository and exports, delegation hand-offs, optimization tools, and third-party delivery all render from the envelope plus its declared result type. The optimizer reads the reference execution's actual result and contract, so a scriptability verdict is evidence-based rather than inferred from payload appearance.
- **Transport is unchanged** — Communication Hub relays the envelope and its declared result type unchanged; it stays forward-only, gains no data access, and never inspects payload semantics.
- **Legacy definitions stay readable** — a backward-compat adapter normalises legacy `auto` to `text` and keeps legacy free-text schemas readable at read time; stored data is never rewritten and history is never retroactively revalidated.

```mermaid
flowchart LR
    subgraph CC["Control Center — sole database owner"]
        REG["Data Type Registry<br/>one definition · guided + source views"]
        CR["Contract Resolver<br/>declared result type · input/output contract"]
        VAL["Contract Validator<br/>input pre-run · output at completion"]
    end
    subgraph AR["Agent Runtime — execution, no datastore"]
        EXEC["Execution paths<br/>LLM · scripted · delegated · turn"]
        ENV["Envelope Builder<br/>one result shape"]
    end
    subgraph CH["Communication Hub — transport only"]
        RELAY["Delegation relay<br/>envelope + declared result type"]
    end
    UI["Operator surfaces<br/>schema preview · result rendering"]
    CONS["Consumers<br/>logs · repository · optimizer · third parties"]

    REG --> CR
    CR -->|"read-only snapshot at dispatch"| EXEC
    CR -->|input contract| VAL
    EXEC --> ENV
    ENV -->|"validate payload"| VAL
    ENV --> RELAY
    ENV --> CONS
    VAL --> CONS
    UI -->|"contract read"| CR
```

## Multi-Tenancy

One shared deployment serves many organizations (tenants) with hard logical isolation. A **tenancy platform switch** (default OFF) gates all tenant features; when off, the deployment resolves to the **root tenant** (workspace `root`) — a one-tenant world that preserves legacy behavior. The root tenant hosts platform staff and holds the migrated legacy global roles; it is a tenant like any other, not a separate plane. Tenant context is established once per request from a verified source (tenant address subdomain, or tenant header for API/MCP clients), enforced centrally in Control Center (the sole database gateway), and propagated read-only to Agent Runtime and Communication Hub over the existing mTLS channels as signed headers that cannot be widened. Self-serve registration is offered only while the platform email integration can send: it creates a tenant, a platform-issued owner account, and an immutable tenant root membership in one commit, issues **no session**, and leaves the account **unverified and unusable until the address is verified**. Platform lifecycle mail precedes any tenant context and never resolves a tenant. License tiers (free / team / enterprise) govern quotas for users, agent types, **built-in agent identities**, and monthly executions. Each tier carries one editable default limit set, a new tenant is seeded with an explicit licence from its tier, and a tenant's effective limit is its own override falling back to the tier default — Control Center remains the single decision point, and stored tenant secrets are bound to the tenant that owns them. For the full module architecture, see [Multi-Tenancy Architecture](modules/multi-tenancy.md).

### Strict Tenant Isolation (Cross-Cutting Property)

Tenant isolation is strict and **fail-closed** end to end (as-built):

- **Mandatory signed internal headers** — every CC↔CH↔AR internal call carries HMAC-signed `X-Internal-Tenant-Id/Slug/Timestamp/Signature` headers. On `/api/v1/internal/*` data-plane endpoints these are mandatory: missing, stale, or invalidly signed requests are rejected with 401 before any handler or database access (no verify-if-present fallback). With multi-tenancy off, header-less internal calls bind the root tenant instead of failing.
- **Single signing origin** — Control Center is the only origin that signs internal tenant headers. Communication Hub and Agent Runtime are **forward-only receivers**: they verify and forward, never sign. All CH/AR → CC internal HTTP goes through the shared `internal_httpx_client` egress choke point (`app/core/internal_http.py`), which automatically forwards the tenant headers. The WS chat path in CH authenticates both OIDC and platform-account tokens, binds the tenant context from the token's tenant claim, mints per-call signatures, and delegates to AR with forwarded headers.
- **Retired concepts** — the NULL-tenant "shared slot" (shared data types, NULL-tenant seeded skills, shared recipient groups) and the platform-wide MCP tool registry no longer exist; legacy NULL-tenant rows were adopted into the root tenant, and MCP server slugs are unique **per tenant** with tools namespaced per tenant (`tools/list` / `tools/call` on the CH MCP protocol server are per-tenant).
- **Login/identity plane** — per-tenant IdP resolution is strict: a tenant validates against its **own provider slot only** (no shared/root chain); tenancy OFF resolves the root slot. Decision-provider vendor differences are abstracted behind a multi-provider client factory, so provider backends are selected per resolved tenant and per selected model, not hard-wired.

For the full isolation invariants, see [Multi-Tenancy Architecture](modules/multi-tenancy.md).

```mermaid
flowchart LR
    REQ[Frontend / MCP Client Request]
    TRM[Tenant Resolution Middleware<br/>resolve once, fail-closed]
    AM[Auth Middleware<br/>JWT tenant-claim binding]
    TC[Immutable Tenant Context]
    PE[Permission Engine<br/>containment: session tenant only]
    TSR[Tenant-Scoped Repositories<br/>row-level filtering]
    CC[Control Center<br/>sole DB gateway]
    CH[Communication Hub<br/>tenant-bound routing]
    AR[Agent Runtime<br/>tenant-bound execution]
    DB[(PostgreSQL)]

    REQ --> TRM --> AM --> TC
    TC --> PE --> TSR --> CC --> DB
    CC -.->|signed tenant headers over mTLS<br/>mandatory, fail-closed| CH --> AR
```

For the MCP hub, tool naming (`server____tool` / `agent____<slug>` unchanged on the wire) and resolution are tenant-qualified at lookup time against the calling tenant's registry — see [MCP Hub Architecture](modules/mcp-hub/architecture.md).

## Authentication Paths

The Communication Hub serves as an MCP endpoint for both internal and external agents. Internal Agent Runtime instances authenticate via mTLS certificates; external third-party AI agents use API keys. A third path authenticates the MCP session **as the user** when a client presents the user's own OIDC Bearer token — that session's permission scope is the user's own scope, with no elevated identity. For external clients, CH exposes a standard MCP protocol endpoint (SSE + Streamable HTTP) in addition to the existing REST skills-loading endpoint — all fronted by the same authentication layer. In every case, identity tokens are held exclusively by the Communication Hub — agents never receive them directly. For full architecture, see [Communication Hub Architecture](modules/communication-hub/architecture.md).

### Agent Identity Kinds

An agent identity is one principal with **two kinds**. The **provider-backed** kind is an ordinary OIDC principal in the tenant's own provider: it holds access/refresh tokens, is refreshed and health-classified by Control Center, and can pass its identity through to MCP servers and third-party APIs. The **built-in** kind is created and owned entirely by Parthenon: no provider, no tokens, no expiry, no refresh duty — full parity in the identity → role → permission chain, audit and tenant containment, but it cannot authenticate to anything that requires per-identity credentials.

The two kinds are interchangeable where it matters and never coexist in a shared provider chain: a configuration that declares a per-identity credential requirement is checked at save time against the assigned identity kind, so an unsupported binding is refused before a run rather than failing partway through. Built-in identities are counted against a per-tenant quota dimension and are excluded from token-health classification, preflight credential targets, and expiry warnings.

```mermaid
flowchart LR
    ADM["Tenant admin"] --> IM["Identity management<br/>kind: provider-backed | built-in"]
    IM --> Q{"Identity-count quota<br/>(Control Center)"}
    Q -->|"over tier limit"| REF["Structured refusal<br/>tier · limit · usage · next step"]
    Q -->|"within limit"| PB["Provider-backed identity<br/>tokens · refresh · health"]
    Q -->|"within limit"| BI["Built-in identity<br/>no provider · no tokens"]
    PB --> PE["Identity → role → permission<br/>identical chain"]
    BI --> PE
    PB --> GATE["Execution preflight<br/>credential targets checked"]
    BI --> GATE
    GATE --> DISP["Dispatch to Agent Runtime"]
```

### Third-Party Agent Integration (Client Path)

A second, client-based external path lets third parties consume an agent type's *input interface* (conversational turn or typed submit) through the Communication Hub governed surface. It uses **client credentials** of two classes — `secret` (server-to-server) and `publishable` (browser-safe) — which are **distinct from API keys**: a client is not an identity, receives no agent identity token, cannot call MCP tools, and cannot impersonate an agent. The target agent type always runs with its own identity + role exactly as configured. For full architecture, see [Third-Party Agent Integration](modules/third-party-agent-integration/architecture.md).

```mermaid
flowchart LR
    TP["Third Party<br/>integrator or browser"]
    CH["Communication Hub<br/>integration gateway · governed surface"]
    CC["Control Center<br/>client management + resolution"]
    AR["Agent Runtime<br/>agent type runs as itself"]

    TP -->|"secret / publishable client credential"| CH
    CH -->|"mTLS · resolve client → agent type"| CC
    CH -->|"delegate input"| AR
```

## Example External MCP Server — Airline Booking Demo

The platform ships a standalone **MCP demo app** that registers itself with the MCP Hub like any third-party server and exposes a scenario-based airline booking toolset (search flights, book, payment link, ticket status, check-in, seat selection, cancel) over its own in-memory seed data. It is a demo/validation surface, not a platform component: no Parthenon database row describes a booking, the demo app's state lives and resets in its own process, and every call still travels the governed path (agent in Agent Runtime → Communication Hub → permission resolution in Control Center → the external server). The same scenario is driven from the platform chat surface and from the agent client demo app, and its multi-step check-in capability is the canonical example of a scripted/optimized plan executing in the sandbox while consuming MCP tools.

```mermaid
flowchart LR
    U[Presenter / User]
    CHAT["Parthenon chat UI"]
    AC["Agent client demo app"]
    CH["Communication Hub<br/>MCP proxy · permission gate"]
    AR["Agent Runtime<br/>agent and scripted plan"]
    CC["Control Center<br/>permission resolution"]
    MCP["MCP demo app<br/>airline booking tools"]
    MEM[("In-memory booking data")]
    DB[(PostgreSQL)]

    U --> CHAT
    U --> AC
    CHAT --> CH
    AC --> CH
    CH -->|"delegate turn"| AR
    AR -->|"server____tool"| CH
    CH -->|"resolve scope"| CC
    CC --> DB
    CH -->|"MCP tool call"| MCP
    MCP --> MEM
```

See [MCP Demo App](modules/mcp-demo-app/architecture.md) and [MCP Hub Architecture](modules/mcp-hub/architecture.md).

## Permission Authorization

Parthenon uses a **deny-by-default** authorization model with **policy-based allow**. The Permission Engine resolves effective permissions through a role → policy → resource type chain using the `module::submodule` naming convention. Permissions are **contained within the session's resolved tenant**: every grant (including wildcards) is evaluated only inside the session's tenant — global tenant-less roles no longer exist (legacy global roles migrated into the root tenant), so a tenant user can never hold `platform::` grants that exist only in the root tenant's role space. For the full authorization flow, wildcard evaluation rules, and policy management architecture, see [IAM Module Architecture](modules/iam.md).

## Control Center Assistant

The Control Center Assistant is a seeded, system-provided conversational agent type that performs management tasks from natural language across the **Agents, Integrations, System and Tenant Admin** families — create / update / read of skills, SOPs, agent types, roles, identities, model configurations, schedules, data types, MCP Hub servers and sessions, notification channels and recipient groups, agent clients and API keys, decision providers and model availability, system configuration, dashboard indicators, execution history, tenant settings, members and invitations, and the tenant's own identity-provider slot. It is an ordinary agent: it runs in Agent Runtime and reaches management capability only as MCP tools on a dedicated per-tenant Control Center entity, authenticated by the *user's* OAuth token, so its permission scope is the user's own scope. Every write is previewed and approved by the operator first, and deletion is not registered as a tool — the only state verb beyond create/update is a non-destructive revoke. Conversational management reaches **full parity with the web UI edit surface**: routing carries the complete field set each resource family accepts, payloads are validated with structured, actionable errors the agent can self-correct from, and per-tool permission parity is unchanged — the assistant is never looser than the REST route it mirrors. **Read-only observation families** (dashboard indicators, tool discovery, delivery logs, execution and session history) register no write verb, so no write path exists. **Credential-minting families** never carry a secret into the conversation: one-time material is delivered only by the existing web-UI reveal, which the assistant states before the write. The overall service topology is unchanged — no new service is introduced.

```mermaid
flowchart LR
    U[Control Center user]
    UI[Assistant chat panel]
    AR["Agent Runtime<br/>assistant agent · turn execution"]
    CH["Communication Hub<br/>MCP server · OAuth identity plane<br/>activity projection · resume relay"]
    EXT["External MCP client<br/>user's own credentials"]

    subgraph CC["Control Center — sole database owner"]
        MT["Management MCP tools<br/>Agents · Integrations · System · Tenant Admin<br/>full-field payloads"]
        ACT[("Activity state ·<br/>turn resume index ·<br/>checkpoint payload")]
        DB[(PostgreSQL)]
    end

    U --> UI
    UI -->|"conversation turn"| CH
    CH -->|"delegated turn"| AR
    AR -->|"tools/call cc____"| CH
    EXT -->|"tools/call cc____"| CH
    CH -->|"user-scope dispatch"| MT
    CH -->|"persist transition · hydrate"| ACT
    ACT --> DB
```

For the module detail see [Control Center Architecture](modules/control-center/architecture.md) and the layered model in [Control Center Assistant Security](security/control-center-assistant.md).

## Conversational Turn Ownership

A conversational turn is owned by Control Center, executed by Agent Runtime, and transported by Communication Hub — so a turn's state never lives only in a process that can restart.

- **One authoritative activity state** — Control Center is the sole owner and writer of what the assistant is doing right now (`thinking` / `using_tool` / `delegating` / `waiting for input` / `finished`, plus the terminal `failed` and `timed out`). Agent Runtime forwards transitions inside its response to the hub; only the hub forwards them to Control Center. Communication Hub keeps a read-through projection, hydrates the current state for a reconnecting or fresh client, and no longer holds the source of truth.
- **One durable pause** — a paused turn is a **Control Center-owned resume index** (lifecycle, pending intervention, validity window, terminal outcome) beside an **opaque checkpoint payload**; Agent Runtime produces and reloads that payload through the existing internal API and claims the turn before continuing, so any instance can resume and only one does. Agent Runtime remains a courier: no datastore, no credentials, no new dependency.
- **One dispatch** — duplicate operator responses collapse into a single resume, and a confirmed write applies at most once. A turn that genuinely cannot be continued resolves terminally with one actionable message, so "waiting for your input" never coexists with an unresumable turn.

```mermaid
flowchart LR
    UI[Conversation UI]

    subgraph CH["Communication Hub — transport"]
        WS[Chat socket]
        PROJ[Activity projection<br/>read-through]
        RT[Resume router<br/>single dispatch]
    end

    subgraph AR["Agent Runtime — execution"]
        TURN[Turn executor]
        CKPT[Checkpoint manager<br/>claim before continue]
    end

    subgraph CC["Control Center — sole database owner"]
        ACT[Activity state]
        IDX[Resume index<br/>+ checkpoint payload]
        REAP[Terminal resolver]
        DB[(PostgreSQL)]
    end

    UI <--> WS
    WS -->|delegate turn| TURN
    TURN --> CKPT
    CKPT -->|save / load payload| WS
    WS -->|persist · hydrate| ACT
    WS -->|persist · read| IDX
    PROJ --> ACT
    UI -->|approve · deny| RT
    RT -->|resume on any instance| TURN
    REAP -->|close unresumable turn| IDX
    ACT --> DB
    IDX --> DB
```

Because ownership is centralized, a paused confirmation survives a restart, failover, or instance replacement: it stays actionable on reconnect until its validity window closes, and a turn that dies mid-flight is resolved to a terminal failure with an actionable message rather than an endless indicator. The state and intervention lifecycles are in [Agent Lifecycle](modules/agent-lifecycle.md); the per-service views are in [Control Center](modules/control-center/architecture.md), [Agent Runtime](modules/agent-runtime/architecture.md), and [Communication Hub](modules/communication-hub/architecture.md).

## Authentication Pipeline

The Control Center establishes the tenant context once per request (fail-closed in multi-tenant mode), then applies a three-tier authentication pipeline — super-admin break-glass auth at the root workspace (top tier), per-tenant OIDC JWT validation (middle tier, tenant claim bound to the resolved tenant), and public path fallback (bottom tier; the public registration endpoint group is the only switch-gated exemption). Platform-issued owner accounts (email + password) authenticate independently of the per-tenant OIDC registry. A successful password verification is followed by a **sign-in admission gate**: an account whose email is unverified is refused with a distinct `email_not_verified` outcome plus a resend affordance and **no session**, while federated sign-in is unaffected. Registration itself mints no session at all — it returns a verification-required result. For the full pipeline architecture, component responsibilities, and OIDC provider modes, see [Control Center Architecture](modules/control-center/architecture.md) and [Identity](modules/identity.md).

## Platform Email Integration

Email has **two scopes that never mix**. Tenant notification channels stay tenant-owned and resolved from the workspace in which an action happens. Beside them, the platform itself is a first-class sender for the account-lifecycle messages that are produced *before any workspace exists*: one **Platform Email Integration**, its own entity in platform settings (not a settings key), independent of the tenancy switch and cluster-wide cached.

Four properties define it:

- **One authoritative sender** — a singleton, so a lifecycle message's origin is never ambiguous; it is configured and test-sent by a platform administrator and stores only non-secret settings plus an operator `enabled` switch.
- **Availability is derived, never asserted** — the integration stores objective facts (last success, last failure, last test time, failure reason) and the four states — *not configured*, *configured-not-verified*, *working*, *failing* — are computed from them together with the recorded outcomes of real attempts. There is no stored status a caller could set, so only a successful attempt can produce *working*, and unavailability degrades only email-dependent steps.
- **It is an admission input, not just a label** — the same derived fact closes self-serve registration and clarifies the email-dependent paths, so the operator's view and the visitor's view can never disagree.
- **Attempts are recorded without content** — a platform-scoped delivery record per attempt carries consumer, recipient, outcome, time and failure reason, and never a credential, message body, link or token.

The consumer set is closed: registration verification, password reset, password-changed notice, and operator test send. All of them run in Control Center before or without tenant context, so the platform mail path **never resolves a tenant, a tenant setting, a tenant credential or a tenant channel**. Its credential is protected as a platform-scoped envelope; Control Center remains the sole crypto holder and decrypts only at send time.

```mermaid
flowchart LR
    OP["Platform admin"]
    VIS["Visitor · signed-in account"]

    subgraph CC["Control Center — sole DB gateway · sole credential owner"]
        EI["Platform Email Integration<br/>singleton · platform scope"]
        GATE["Registration availability gate"]
        ADM["Sign-in admission gate"]
        MAIL["Platform mail dispatch<br/>no tenant resolution"]
        REC[("Platform email delivery record")]
    end

    EP["Email provider<br/>outbound only"]
    TEN["Tenant notification channels<br/>unchanged · separate path"]
    FED["Federated sign-in<br/>unaffected"]

    OP -->|"configure · enable · test send"| EI
    EI --> GATE
    GATE -->|"available"| VIS
    VIS -->|"register · verify · resend · reset"| MAIL
    ADM -->|"resend on unverified refusal"| MAIL
    ADM -.->|"not gated"| FED
    EI -->|"decrypt at send time only"| MAIL
    MAIL -->|"one outbound message"| EP
    MAIL --> REC
    TEN -->|"separate"| EP
```

For the module detail — provider reuse, the availability model, the admission gates and the delivery record — see [Platform Email Integration](modules/platform-email.md) and [Identity](modules/identity.md).

## Decision Model Providers

Decision tooling generalises the former single "System One Provider" into multiple **Decision Model Providers** (vendors). Provider configuration, reversibly protected credentials, model enablement, guardrails, budgets, and usage metering live **only in Control Center** — the sole database-connected service. Each Decision Tool references one enabled Decision Model; the Decision Engine resolves that per-tool selection at execution time, and execution logs capture provider/model identity for audit. Decision model evaluations pass the **same pre-call guardrail and budget/spend checks as regular agent model calls** (including guardrails attached via `model_guardrail_configurations` with the `decision_provider` config source); Agent Runtime and Communication Hub never touch provider credentials or the database — decision execution routes through Control Center internal endpoints. For the full module architecture, see [Decision Models Architecture](modules/decision-models/architecture.md).

### Decision Tools as a Second Decision-Making Pathway

Decision tools are the second decision-making pathway in Parthenon, alongside LLM-backed skills: instead of routing a judgment to an LLM inside a skill, a skill (or an agent, or an external MCP client) calls a user-definable **decision tool** that behaves exactly like a built-in system tool. Decision tools are authored per tenant (names unique per tenant), resolve through the same system-tool registry, permission model, and grants, and are exposed over MCP with the canonical `decision____<name>` prefix — sharing the `server____tool` four-underscore convention with `system____` tools. `decision` is a reserved MCP server slug alongside `system` and `cc`, so no external MCP server can collide with the namespace. Skills themselves are unchanged by this pathway. The TypeSafe System One API (and future decision vendors) is an external system reachable **only from Control Center**, for both execution calls and the lightweight test-connection probe; the provider API key is decrypted at call time in Control Center only and is never returned by any API.

```mermaid
flowchart LR
    FE[Frontend Authoring UI]
    CH[Communication Hub<br/>MCP tools/list + tools/call]
    AR[Agent Runtime]
    MCP[External MCP Clients]
    CC[Control Center]
    DB[(PostgreSQL)]
    TS[TypeSafe API]

    FE -->|author decision tools,<br/>attach to skills| CC
    AR -->|call decision____tool| CH
    MCP -->|tools/call decision____tool| CH
    CH -->|forward via system-tools path| CC
    CC -->|tool + provider config, results| DB
    CC -->|Bearer key, call-time decrypt| TS
```

```mermaid
flowchart LR
    subgraph CC["Control Center (sole DB owner)"]
        PCFG["Decision Provider Config<br/>(multi-vendor, protected credentials)"]
        MMGMT["Decision Model Catalogue<br/>(enable/disable per model)"]
        DE["Decision Engine<br/>(per-tool model resolution)"]
        GUARD["Guardrail & Budget<br/>Enforcement (pre-call)"]
        DB[("PostgreSQL")]
    end
    CH["Communication Hub<br/>(MCP decision____ tools)"]
    AR["Agent Runtime"]
    V1["Decision Vendor A"]
    V2["Decision Vendor B"]

    AR -->|"call decision____tool"| CH
    CH -->|"internal /decision/execute<br/>(signed tenant headers)"| DE
    DE --> GUARD
    DE --> PCFG
    DE --> MMGMT
    PCFG --> V1
    PCFG --> V2
    PCFG --> DB
    MMGMT --> DB
```

### Decision Contract & Plan Expiry

A decision tool's returned shape is **explicit and persisted**: on save, Control Center materialises an **answer contract** from the tool's questions — one field per question (key, type, required, options/rubric) — plus a **signature of the input data type** it consumes. The editor previews the derived contract, warns when the input data type has drifted since the last save, and a data type is consumed as **input only**.

Because a decision tool is part of what an agent composes, creating, editing or deleting one — and editing a data type it consumes — **expires the authored plans of every agent that reaches it** (direct skill binding, role grant, or SOP step). Expiry reuses the existing plan-staleness mechanism: stale plans and compiled scripts stop being served, and regeneration stays explicit. The contract is descriptive — provider answers are not re-validated against it at execution time.

See [Decision Tools Architecture](modules/decision-tools/architecture.md#output-contract-input-signature--plan-expiry) for the contract, drift and fan-out detail.

## Token Expiry Alerting

Control Center owns token expiry state end to end via the **Token Health Service** — the sole reader of token metadata — classifying agent identity and MCP session **refresh tokens** as expired, expiring-within-7-days, or healthy. Access-token expiry is not an alert state while the refresh token remains valid (access tokens renew automatically), entities with no refresh token fall back to access-token expiry, and an MCP session that needs re-authentication always maps to expired. A **preflight gate** in the Communication Hub Agent Gateway validates every refresh-token credential an execution (including subagents) will use before it starts: an expired refresh token **blocks** with a re-authentication message, expiring-soon **warns** without blocking. The dashboard shows token health cards and topology badges; agents never receive tokens, and built-in identities — which hold no token — are never classified.

See [Token Refresh Service](modules/token-refresh.md) for classification rules, the re-authentication flow, and preflight behaviour.

## Key Responsibilities

- **Control Center** — Central authority for configuration, authentication, tenant resolution and enforcement (sole database gateway, including tenant-scoped queries and quota usage counting, and tier-default licence resolution), per-tenant OIDC provider registry, permission resolution, certificate authority, API key management, **credential vault and key custody** (sole crypto holder: tenant- and record-bound envelopes, key rotation, protection audit, startup refusal of an unsafe root key), agent data type registry, agent outputs, **the agent I/O contract** (one registry data type as input and/or output contract, the sole origin of contract resolution, input validation before dispatch and output validation at completion, and persistence of the result envelope), the Software 3.0 **script registry** (lifecycle, lineage, serving of validated compositions to Agent Runtime), and scheduling. Owns the **conversational turn**: the persisted, authoritative activity state (with a terminal resolver that closes stale or unresumable work) and the durable **turn resume index plus checkpoint payload store** that make a paused turn answerable on any instance after a restart. Resolves the workspace **authoring model** and the **optimizer model** (tenant-scoped, optimizer falling back to the authoring model), enforces the Optimize gate, marks a plan `requires_fix` on fallback, and keeps the single-use audit ledger behind approved live optimization tests. Hosts the per-tenant **Control Center MCP entity** and its management MCP tools, which power the conversational assistant strictly within the signed-in user's permission scope at full web-UI parity across the Agents, Integrations, System and Tenant Admin families. Owns the **platform email integration** (its platform-scoped credential, the platform mail path for registration verification and password lifecycle mail, the platform email delivery record) and the two admission gates it drives — registration availability and sign-in email verification. Validates infrastructure dependencies at startup and fails fast. It is the **only signing origin** for internal tenant headers and the only issuer of new tenant bindings on internal calls.
- **Agent Runtime** — Deep agent execution via LangChain with tool call orchestration through Communication Hub. Executes workflows **script-first with unconditional LLM fallback**: a fresh, sandbox-validated optimized composition runs as a sandboxed script; any sandbox violation or resource-cap breach falls back to the LLM path with a recorded reason (see [Sandboxed Scripting](modules/sandboxed-scripting.md)). Runs a dedicated **Optimize command execution** separately from normal runs (the authoring model arrives as an execution-context identifier, never credentials), and reports a fallback attributed to an optimized artifact so Control Center can mark the plan `requires_fix`. Runs the seeded conversational assistant and every conversational turn, including **optimization-mode conversations** (routed to the conversational loop regardless of the agent type's input type; replay verification by default, one approved live script run under the agent's own identity). Produces and reloads **durable paused-turn checkpoints as a courier** and claims a turn before continuing it — no datastore, no credentials, no new infrastructure dependency. Injects the inherent self-context / workflow-optimization skills into every agent without per-agent configuration. Produces the **Agent Result Envelope** on every path — LLM loop, fully-scripted run, delegated step, conversational turn, and failure — validating payloads against the read-only contract snapshot resolved at dispatch. Enforces delegation depth from the agent type's configured guardrail (the sole depth limit; no platform cap) and emits delegation status events. Executes strictly within the signed tenant context received from Control Center — the tenant is resolved once from the signed execution context (fail-closed) and applied to **all** tool, MCP, and A2A resolution and every downstream internal call during the run; scope cannot be widened, and no quota logic runs here. Agents never hold identity tokens.
- **Communication Hub** — Message broker and agent gateway supporting parallel authentication (mTLS cert, tenant-bound API key, and the user's OAuth Bearer token for the management surface). Exposes a standard MCP protocol endpoint (SSE + Streamable HTTP) in addition to the REST skills-loading endpoint; the MCP protocol server's `tools/list` / `tools/call` are **per-tenant** — a client sees and calls only the namespaced tools its own scope permits. Runs the conversational WebSocket flow: binds the tenant from the verified token, delegates turns to Agent Runtime, keeps long turns alive with heartbeats and a turn watchdog, **projects and hydrates the authoritative activity state** owned by Control Center instead of holding status itself, and **routes interventions and resumes to any Agent Runtime instance able to load the paused turn**, collapsing duplicate responses into a single dispatch. It relays delegation hand-offs carrying the result envelope plus its declared result type without inspecting payload semantics, and gains no data access and no signing rights — it remains a forward-only receiver. Routes tool calls, agent sessions, and A2A messages strictly within the tenant context received from Control Center; cross-tenant routing is impossible.
- **Setup Tool** — Operator-invoked CLI (outside running system) for Keycloak provisioning, certificate authority bootstrap, and database seeding. All operations are idempotent.
