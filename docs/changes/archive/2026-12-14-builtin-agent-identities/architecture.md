# Architecture Changes: Built-in Agent Identities

Evaluation-only agent identities are added as a **second identity kind on the existing agent-identity principal**, not as a parallel identity system and not as a new service. Role binding, agent-type binding, permission resolution, audit and tenant scoping are reused unchanged. The only genuinely new behaviour is (a) an identity that carries no tokens and therefore has no token-health state, and (b) a credential-requirement boundary declared at configuration time so a built-in identity is refused **before** a run rather than during one.

Service boundaries, trust paths and the "Control Center is the sole database gateway" rule are untouched.

---

## 1. Changed Components

| Component | Change | Invariant preserved |
|---|---|---|
| **Identity Management** | Principal gains an identity **kind** — provider-backed or built-in. Built-in principals are created, edited, listed and retired through the same lifecycle and the same tenant scoping. | Identity → role → permission chain unchanged |
| **Permission Engine** | No semantic change; a built-in identity is an ordinary principal in the chain | Authorization is identical to any other identity |
| **Token Health Service — classification and target selection (Control Center)** | Classifies built-in identities as **not applicable** and skips them entirely when selecting credential targets for validation; excluded from health targets, counts and dashboards; never emits an "unknown" state or token audit row | Provider-backed classification, warnings and remediation unchanged |
| **Execution Preflight Gate (Communication Hub)** | Owns the blocking gate before dispatch: calls Control Center, waits for the verdict and refuses to dispatch when it fails. Holds no credentials and validates none itself | Expired provider-backed credentials still block execution |
| **Licensing & Quota** | Adds an identity-count dimension enforced only at Control Center, following the existing structured-refusal pattern (tier / limit / usage / next step) | One exhausted quota never blocks unrelated actions |
| **Agent Type & MCP Session configuration** | Validates the declared credential requirement against the assigned identity kind at save time | Existing provider-backed configurations are unaffected |

```mermaid
flowchart TB
    subgraph CC["Control Center — sole DB gateway (boundary unchanged)"]
        IM["Identity Management<br/>kind: provider-backed | built-in"]
        PE["Permission Engine<br/>identity to role to permission"]
        TH["Token Health Service<br/>classification + target selection<br/>built-in = not applicable, skipped"]
        Q["Licensing & Quota<br/>identity-count dimension"]
        SV["Binding Save Gate<br/>credential requirement declared"]
    end
    subgraph CHG["Communication Hub — verify-and-forward"]
        PG["Execution Preflight Gate<br/>blocks dispatch until verdict"]
        INJ["Credential Injection<br/>platform-held, per call"]
    end
    DB[("Identity, role and audit records")]
    AR["Agent Runtime<br/>holds no credentials"]
    TOOL["MCP servers and tools"]
    FE["Management UI<br/>identity list · creation · health cards"]

    IM --> DB
    IM --> PE
    Q --> IM
    SV --> IM
    IM --> TH
    PG -->|asks before dispatch| TH
    TH -.->|verdict| PG
    PG -->|dispatch| AR
    AR -->|tool call, no credentials| INJ
    INJ -->|injected platform-held credential| TOOL
    FE --> IM
    FE --> TH
```

---

## 2. New Components

No new deployable, no new service class, no new datastore. Three **capability units** are added inside Control Center's existing boundary; each reuses existing state and existing internal channels.

```mermaid
flowchart LR
    subgraph CC["Control Center — existing deployable"]
        BI["Built-in Identity Provisioning<br/>token-free principal, no expiry"]
        CB["Credential Requirement Boundary<br/>declared once · enforced on save"]
        UP["Provider Upgrade Path<br/>re-point agent types, no dual runtime"]
    end
    IM["Identity Management (existing)"]
    CFG["Agent types and MCP sessions (existing)"]
    IDPC["Tenant identity provider configuration (existing)"]

    BI --> IM
    CB --> CFG
    UP --> IDPC
    UP --> IM
```

| Capability unit | Responsibility |
|---|---|
| **Built-in Identity Provisioning** | Creates and retires evaluation identities owned entirely by Parthenon: no external provider, no tokens, no expiry, no refresh duty |
| **Credential Requirement Boundary** | Records once, per tool and per MCP session, whether the connection needs per-identity credentials; refuses incompatible bindings when configuration is saved |
| **Provider Upgrade Path** | Later connection of the tenant's own provider; built-in identities stay as internal historical principals and agent types are re-pointed to provider-backed identities |

---

## 3. Integration Points

No new integration point, no new trust path. Control Center remains the only database-connected service and the only signing origin; Agent Runtime and Communication Hub continue to receive signed tenant context over existing mTLS channels and stay verify-and-forward.

| Integration | Before | After |
|---|---|---|
| Management UI → Control Center | identity CRUD, token-health views | same, plus identity kind, evaluation guidance and quota refusal feedback |
| Communication Hub → Control Center (preflight gate) | Communication Hub owns the blocking gate and asks Control Center to validate every credential the execution will use | same gate and call; Control Center's target selection skips built-in identities, so the target list arrives empty instead of misclassified |
| Communication Hub → tool call (token injection) | resolves and injects tokens per call | nothing to inject under a built-in identity; the situation is prevented at configuration time rather than discovered at run time |
| Control Center → tenant IdP | token refresh, re-authentication | never invoked for built-in identities; provider-backed path unchanged |
| Agent Runtime → Control Center | permission resolution by signed tenant context | unchanged |

```mermaid
flowchart LR
    CC["Control Center<br/>sole signer · sole DB gateway"]
    CH["Communication Hub<br/>verify-and-forward"]
    AR["Agent Runtime<br/>no identity tokens"]
    TOOLS["MCP servers and tools"]
    IDP["Tenant IdP<br/>provider-backed only"]

    CC -->|signed tenant context| CH
    CC -->|signed tenant context| AR
    CC -->|same mTLS path| IDP
    CH -->|tool calls| TOOLS
    AR -.->|never holds tokens| TOOLS
```

---

## 4. Data Flow Changes

### 4.1 Creating a built-in identity

Quota is consulted in Control Center before the principal is written; no provider is contacted at any point.

```mermaid
sequenceDiagram
    actor Admin as Tenant Admin
    participant UI as Management UI
    participant CC as Control Center
    participant Q as Licensing and Quota
    participant DB as Database (CC-only)

    Admin->>UI: Create built-in identity
    UI->>CC: tenant-scoped request
    CC->>Q: identity-count quota check
    alt within tier limit
        Q-->>CC: allowed
        CC->>DB: persist token-free principal
        CC-->>UI: identity available, no token state
    else over tier limit
        Q-->>CC: refused
        CC-->>UI: tier, limit, usage, next step
    end
    Note over CC: no provider contacted, no token issued
```

### 4.2 Execution under a built-in identity

Preflight has nothing to validate for a built-in identity, so Control Center returns an empty target list and the gate proceeds; tool traffic still leaves through Communication Hub, where platform-held credentials are injected.

```mermaid
sequenceDiagram
    participant User as User or Scheduler
    participant CH as Communication Hub
    participant CC as Control Center
    participant AR as Agent Runtime
    participant Tool as MCP tool

    User->>CH: start execution
    CH->>CC: preflight request with signed tenant context
    CC-->>CH: no credential targets, proceed
    CH->>AR: dispatch execution
    AR->>CH: tool call request, no credentials
    CH->>Tool: proxied call with injected platform-held credential
    Tool-->>CH: result
    CH-->>AR: result
    AR-->>CH: result envelope
    CH-->>User: result
    Note over CC: no token audit row, no health entry
```

### 4.3 Capability boundary is decided at configuration time

The question "does this tool or session need credentials belonging to the identity?" is answered once and enforced on save, so refusal is never a mid-run surprise.

```mermaid
flowchart TD
    CFG["Agent type or MCP session configuration"] --> ASK{"Any bound tool or session<br/>requires per-identity credentials?"}
    ASK -->|no| OK["Save allowed<br/>built-in identity eligible"]
    ASK -->|yes| REF["Save refused<br/>reason named + provider route shown"]
    OK --> RUN["Runs under built-in identity"]
```

### 4.4 Upgrade path

Built-in identities never coexist with a provider in a shared runtime chain. When a tenant connects its own provider, agent types are re-pointed; the built-in principals remain as internal historical principals for audit continuity.

```mermaid
flowchart LR
    B["Built-in identities<br/>internal historical principals"]
    T["Agent types bound<br/>to built-in identities"]
    N["Tenant's own OIDC identities<br/>provider-backed"]
    LOG["Audit and execution history"]
    MCP["Tenant MCP servers<br/>and third-party APIs"]

    B --> LOG
    T -->|re-pointed| N
    N -->|tokens, pass-through auth| MCP
```

---

## 5. Master Arch Update Instructions

- **`docs/master/architecture/modules/identity.md`**
  - Add a **built-in agent identity** subsection: second identity kind on the same principal, evaluation-only, no provider, no tokens, no expiry, full permission parity, no pass-through authentication.
  - Qualify the agent-identity framing so "agent identity" is no longer written as unconditionally provider-dependent; state that the identity → role → permission chain is identical for both kinds.
  - Add the token-health scope note under "Agent Identity Token Health": built-in identities are **not applicable** and are excluded from preflight targets, health counts and expiry warnings; they must never produce an "unknown" state or audit row.
  - Add the upgrade path: connecting the tenant's own provider later leaves built-in identities as internal historical principals and re-points agent types to provider-backed identities; no dual-provider runtime and no shared provider chain.
  - Add the capability boundary to the agent-authentication section: per-identity credential requirements are declared at configuration time and enforced on save.

- **`docs/master/architecture/modules/multi-tenancy.md`**
  - Add the built-in identity count to **Quota governance** and the License Tiers summary as a fourth dimension alongside users, agent types and monthly executions; enforcement stays in Control Center only, with the same structured tier/limit/usage/next-step refusal and the same "one exhausted quota does not block unrelated actions" rule.
  - Extend the **Integration Summary** quota row to name the identity-count dimension.

- **`docs/master/architecture/modules/token-refresh.md`**
  - Where expiry classification and the preflight gate are described, add the exclusion: identities with no token (built-in) are **not applicable** — they are never classified, never appear in preflight targets, and never enter the `healthy` / `expiring-within-7-days` / `expired` table.
  - Note that no refresh, re-authentication or status surfacing duty exists for them, and that the "no refresh token" fallback rule continues to apply only to provider-backed identities.

- **Cross-check after updating** — `docs/master/architecture/README.md` Identity row still describes providers and principals accurately with both kinds named; no change to `system-overview.md` service topology or trust paths is required, because none changed.
