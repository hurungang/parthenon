# Identity

## Overview

Identity is a foundational concern that controls authentication for all users and agent types. The platform supports two authentication paths for agents:

- **mTLS Certificates** — Used by internal Agent Runtime instances. Certificates are issued by the Control Center CA.
- **API Keys** — Used by external third-party AI agents connecting to the Communication Hub MCP endpoint. Keys are provisioned by platform administrators and validated via mTLS-secured internal calls from CH to CC.

The platform ships with a bundled Keycloak for self-hosted deployments, but **provisioning is an operator action, never a startup side effect**. The operator runs the setup tool (which invokes the public identity provisioning endpoint) before the runtime services start, creating the realm, clients, and admin user; runtime containers hold no Keycloak admin credentials and only validate that the provider is reachable. For external providers (Keycloak, Azure Entra ID, or any standards-compliant IdP), an administrator configures the provider **after signing in**, via System Config / Tenant Settings — there is no pre-sign-in setup screen. All OIDC configuration is stored in the database as the source of truth; the legacy `config/identity.yaml` file is not read at runtime and remains only as a historical artifact for releases that shipped file-based configuration.

Multiple OIDC providers can be configured concurrently — one for human users and one for agent identities — each with its own issuer URL, client credentials, and claims mapping. Provider configuration is stored **per tenant**: the registry is keyed by tenant, and a credential issued by tenant A's provider cannot authenticate to tenant B. Resolution is **strict per-tenant**: a tenant's token is validated against its **own provider slot only** — there is no shared/root fallback chain, so a credential from another tenant's (or the root tenant's) provider can never authenticate into a tenant. With the tenancy switch off, all providers resolve from the **root slot**. Runtime token validation uses per-provider JWKS keys cached in memory by the Per-Tenant OIDC Provider Registry for hot-reload without service restart, and binds the JWT tenant claim to the resolved tenant. A separate, OIDC-independent credential path exists for self-serve: the **owner platform account** (email + password issued by the platform itself). A platform account is **tenant-independent** — it carries memberships rather than belonging to one workspace. Email verification is a **hard gate**, not an advisory state: registration returns a verification-required result with no token and no session, and sign-in refuses an unverified account with a distinct `email_not_verified` outcome plus a resend affordance. Sign-in uses a single unified topology: a workspace address routes to that tenant's challenge or the platform-issued password path, and super-admin break-glass remains at the root workspace sign-in. Password sign-in targets **any active membership** — one membership (or an explicitly addressed workspace) yields a tenant-bound session immediately, several memberships yield a chooser backed by a short-lived, single-purpose selection credential, and the chosen workspace is re-checked before a session is bound. Federated users receive no platform verification or credential mail and are directed to their provider, which owns their address and password.

Regardless of which authentication path is used (mTLS cert, API key, or OIDC JWT), the **identity → role → permission resolution chain is unchanged**. Each path adds a new entry point but does not alter the underlying permission model.

An agent identity itself is not unconditionally provider-dependent: it comes in two kinds — **provider-backed** (an OIDC principal with tokens) and **built-in** (owned entirely by Parthenon, token-free). See [Agent Identity Kinds](#agent-identity-kinds).

## Authentication Pipeline

Four authentication concerns coexist: super-admin break-glass, OIDC JWT, public fallback, and the **platform-account path** — sign-in admission, workspace selection, and the password lifecycle — which sits outside the per-tenant OIDC provider registry by design, because a platform account is tenant-independent.

```mermaid
flowchart TD
    REQ[Inbound Request] --> TRM[Tenant Resolution Middleware<br/>resolve once · fail-closed]
    TRM --> AM[Auth Middleware]

    AM --> SA{Super Admin<br/>enabled & token?}
    SA -->|yes| SAR[Super Admin Auth Service]
    SAR --> SAC[(super_admin_credentials)]
    SAR -->|short-lived JWT| ID[Resolved Identity]

    SA -->|no| OIDC{OIDC Bearer<br/>token?}
    OIDC -->|yes| OPR[Per-Tenant OIDC Provider Registry<br/>own slot only · root slot when off]
    OPR --> IPC[(identity_provider_configs)]
    OPR -->|JWKS validation| ID

    OIDC -->|no| PUB{Public Path?}
    PUB -->|yes| ANON[Anonymous access<br/>registration · verification · reset · sign-in]
    PUB -->|no| DENY[403 Forbidden]
```

### Tier 1: Super Admin Auth

- Validates username/password against bcrypt-hashed credentials in `super_admin_credentials` table
- Issues short-lived JWT (configurable expiry, default 15 minutes) signed with Control Center's internal key
- Toggleable: when disabled via system config, all super admin login attempts are refused
- Credentials bootstrapped from environment variables on first launch

### Tier 2: OIDC JWT

- Auth Middleware determines provider type (user vs agent) from token claims or request context
- Queries OIDC Provider Registry for active provider config and JWKS keys
- Validates JWT signature, audience, expiry, and claims mapping per provider
- Supports concurrent user and agent providers from different issuers

### Tier 3: Public Fallback

- Routes marked public (identity provisioning endpoint, OIDC callback, health checks) skip authentication entirely. The provisioning endpoint is operator/setup-tool invoked and is never reached by a first-run UI. The public account surfaces — registration, verification, resend, password reset request and redemption, sign-in — are public and throttled but still tenant-context-free by design.

### Tier 4: Platform Account Sign-In & Lifecycle

The platform-account path handles email + password credentials issued by the platform itself, for accounts that are **tenant-independent and carry memberships**. It is deliberately **not** part of the per-tenant OIDC provider registry: no provider slot is consulted, and a tenant's provider is neither required nor reachable from it. Two properties make it a distinct concern rather than a variant of the public fallback — an **admission gate** on sign-in and a **credential lifecycle** (reset, change) that invalidates sessions platform-wide.

```mermaid
flowchart TB
    UI["Web UI<br/>workspace sign-in route · global sign-in"]
    LP["Platform password sign-in<br/>credential verified in Control Center"]
    GATE{"Email verified?"}
    MEM{"Active memberships?"}
    SEL["Chooser + selection credential<br/>short-lived · single purpose<br/>subject + permitted workspaces only"]
    TK["Tenant-bound session"]
    PL["Password lifecycle<br/>reset · change · account-wide"]
    GEN["Session validity generation<br/>invalidation effective on next validation"]
    MAIL["Platform email integration<br/>verification · reset · changed notice"]
    OIDC["Per-tenant OIDC registry<br/>not in the password path"]
    VER["Verifying services<br/>Agent Runtime · Communication Hub"]

    UI --> LP
    UI -.->|"federated"| OIDC
    LP --> GATE
    GATE -->|"unverified · no session"| MAIL
    GATE -->|"verified"| MEM
    MEM -->|"one · or workspace addressed"| TK
    MEM -->|"several"| SEL
    SEL -->|"membership re-checked"| TK
    PL -->|"replaces credential"| LP
    PL --> GEN
    PL --> MAIL
    GEN --> VER
```

- **Sign-in admission** — after the password is verified the account must be verified; an unverified account is refused with a distinct `email_not_verified` outcome and a resend affordance rather than a generic failure. A wrong password stays generic, so the gate widens no authentication oracle, and federated accounts never reach it.
- **Workspace sign-in and selection** — the workspace sign-in route resolves an address to a tenant for branding and continues into the same password sign-in; an unresolved address fails safe to recovery. Sign-in targets any **active membership**: one membership (or a matching addressed workspace) yields a tenant-bound session immediately, several yield a chooser backed by a **selection credential** that names only the authenticated subject and the permitted workspace ids, carries no tenant-bound claims, and is **rejected by the normal authentication path**. Membership is re-checked at selection, so the credential alone never authorizes a workspace. There is no workspace switching — one session is one tenant.
- **Credential lifecycle** — reset and change replace the stored credential and advance a **session validity generation**, so every previously issued token stops validating on its next validation; a reset ends **all** sessions including the requester's, and a change is account-wide even though the surrounding UX carries workspace context. Agent Runtime and Communication Hub gain no new path — they keep verifying Control Center-issued tokens and simply honour the invalidation.
- **Email dependency** — verification, reset and changed notices are carried by the **platform email integration** through Control Center, never a tenant channel, recipient group or tenant delivery log. When the integration cannot send, the affected steps degrade honestly and visibly; reset never bypasses the sign-in gate, so completing a reset on an unverified account still leaves sign-in blocked.

## Component Architecture

```mermaid
flowchart TB
    subgraph Provisioning["Provisioning & Config"]
        SETUP[Setup tool<br/>operator-invoked · idempotent]
        PROV[Identity provisioning endpoint<br/>operator-invoked · no first-run UI]
        SCAPI[System Config API<br/>post-sign-in administration]
        OCR[OIDC Config Service]
        BS[Bootstrap Service<br/>migration · seeding · validation]
        PLT[Platform email integration<br/>singleton · platform scope]
    end

    subgraph Runtime["Runtime Auth"]
        AM[Auth Middleware]
        SAR[Super Admin Auth Service]
        OPR[OIDC Provider Registry]
        SEL[Workspace sign-in & selection<br/>chooser · selection credential]
        PWD[Platform password lifecycle<br/>admission · reset · change]
    end

    subgraph External
        KC[Keycloak]
        EXT[External OIDC Providers]
    end

    subgraph Store["Config Store"]
        IPC[(identity_provider_configs)]
        SAC[(super_admin_credentials)]
    end

    SETUP -->|"provision realm, clients, admin user"| KC
    SETUP -->|invoke| PROV
    PROV -->|write config| OCR
    SCAPI -->|manage providers| OCR
    OCR -->|CRUD| IPC
    BS -->|one-time migrate| IPC
    BS -->|seed super admin| SAC
    SCAPI -->|configure + test send| PLT

    AM -->|1. super admin| SAR
    AM -->|2. OIDC JWT| OPR
    AM -->|3. platform account| SEL
    SEL --> PWD
    PWD -->|"verification · credential mail"| PLT
    SAR -->|read creds| SAC
    OPR -->|hot-reload| IPC
    OPR -->|OIDC discovery + JWKS| KC
    OPR -->|OIDC discovery + JWKS| EXT
```

## Component Responsibilities

| Component | Responsibility |
|---|---|
| **Setup Tool** | Operator-invoked, idempotent bootstrap that provisions the bundled provider's realm, clients, and admin user before runtime services start; it holds the only Keycloak admin credentials, which never live on a runtime container |
| **Identity Provisioning Endpoint** | Public endpoint invoked by the setup tool to record the provisioned provider's configuration; never triggered by a first-run UI |
| **System Config API** | JWT-protected REST endpoints for CRUD on identity providers, super admin enable/disable, OIDC connectivity test, and test-login validation |
| **OIDC Config Service** | Full CRUD for identity provider configurations in the database (replacing static `identity.yaml`); validates OIDC Discovery endpoints; stores client secrets as tenant-bound protected envelopes (decrypted only inside Control Center, returned as a configured indicator) |
| **Bootstrap Service** | Startup initialisation: one-time migration from `identity.yaml` to database, super admin credential seeding from environment variables, OIDC Provider Registry initialisation, and dependency reachability validation — it validates, it never provisions |
| **Auth Middleware** | Tiered pipeline: super admin local auth → OIDC JWT validation → public fallback, plus the platform-account path (sign-in admission, workspace selection, password lifecycle); per-request provider resolution |
| **Super Admin Auth Service** | Local credential validation against stored hashes; short-lived JWT issuance; enable/disable toggle |
| **OIDC Provider Registry** | Registry keyed by tenant; in-memory cache of provider configs from database; per-provider JWKS key cache with TTL refresh; hot-reload without restart; multi-provider resolution for Auth Middleware; JWT tenant claim bound to the resolved tenant; strict per-tenant resolution (own slot only; root slot when tenancy off; no shared/root fallback) |
| **Tenant Resolution Middleware** | Establishes the tenant context once per request from a verified source (address subdomain or tenant header); fail-closed in multi-tenant mode; bypassed (root tenant) when the tenancy switch is off |
| **Owner Platform Account** | Platform-issued email + password credential for self-serve accounts; tenant-independent with memberships; independent of the per-tenant OIDC registry; blocked at sign-in until the address is verified |
| **Workspace Sign-In & Selection** | Workspace-address sign-in route, active-membership resolution, the post-credential chooser, and the short-lived single-purpose selection credential that a tenant-bound session is only issued after re-checking membership |
| **Platform Password Lifecycle** | Reset and change for platform accounts: throttled and non-enumerable reset requests, hashed single-use expiring tokens, existing password rules, account-wide session invalidation through a session validity generation, and the changed-notice |
| **Platform Email Integration (platform scope)** | The single authoritative platform sender for verification and credential mail — its own platform-settings entity, platform-scoped credential envelope, derived availability, and per-attempt delivery record; never a tenant channel |

## Provider Modes

| Mode | Description |
|---|---|
| **Bundled Keycloak** | Keycloak runs as a Docker Compose service; the operator provisions its realm, clients, and admin user with the setup tool before the runtime services start, and runtime services only validate reachability |
| **External OIDC** | Operator configures any OIDC-compliant provider via System Config UI; no Keycloak container required |
| **Multi-Provider** | Separate user and agent OIDC providers can be active concurrently, each with independent issuer, credentials, and claims mapping |

## Data Flow: OIDC Configuration

```mermaid
sequenceDiagram
    actor SA as Super Admin
    participant UI as System Config UI
    participant SYS as System Config API
    participant OCR as OIDC Config Service
    participant DB as Database
    participant OPR as OIDC Provider Registry
    participant IDP as OIDC Provider

    SA->>UI: Configure identity provider
    UI->>SYS: POST/PUT provider config
    SYS->>OCR: CreateOrUpdate provider
    OCR->>IDP: Validate OIDC Discovery endpoint
    IDP-->>OCR: Discovery + JWKS info
    OCR->>DB: Persist provider config (encrypted secret)
    OCR->>OPR: Invalidate + reload config
    SYS-->>UI: Configuration saved
```

## Agent Authentication Paths

Both agent authentication paths converge at the same permission engine. The resolution chain — `identity → role → policy evaluation → allowed tools/skills/SOPs` — is identical regardless of whether the agent authenticated via mTLS certificate or API key. Per-identity credential requirements are declared once per tool and per session and enforced when configuration is saved, so a built-in (token-free) identity is never bound to a connection that would need credentials of its own — see [Capability Boundary at Configuration Time](#capability-boundary-at-configuration-time). For the full authentication architecture with Mermaid diagrams, see [Communication Hub Architecture](communication-hub/architecture.md#authentication-paths).

## Agent Identity Kinds

An agent identity is one principal with a **kind**. Both kinds sit in the same permission chain — same role assignment, agent-type binding, permission resolution, audit detail and tenant containment. They differ only in credential capability:

| | **Provider-backed** | **Built-in** |
|---|---|---|
| Provisioning | OAuth sign-in against the tenant's own OIDC provider | Created, edited and retired entirely inside Parthenon |
| Credentials | Access + refresh tokens; refreshed and health-classified by Control Center | None — no tokens, no expiry, no refresh or re-authentication duty |
| Pass-through authentication | Yes — can authenticate to MCP servers and third-party APIs as itself | No — refused where the connection requires per-identity credentials |
| Permission model | Identity → role → permission | Identical chain, no reduced path |
| Audit & execution logs | Full detail | Full detail |
| Quota | Counted as an agent identity | Counted against the tier's built-in-identity quota dimension |

```mermaid
flowchart TB
    subgraph IM["Identity management (Control Center)"]
        K["Identity kind<br/>provider-backed | built-in"]
        Q["Identity-count quota<br/>tier limit · usage"]
        BIND["Agent-type binding<br/>credential requirement declared"]
    end
    PE["Permission engine<br/>identity → role → permission"]
    TH["Token health<br/>built-in = not applicable"]
    IDP["Tenant OIDC provider<br/>provider-backed only"]
    AR["Agent Runtime<br/>no credentials · no tokens"]
    TOOL["MCP servers and tools<br/>platform-held credential per call"]

    Q --> K
    IDP -->|"provider-backed only"| K
    K --> PE
    K --> TH
    K --> BIND
    PE --> AR
    BIND --> AR
    AR -->|"tool call · no credential"| TOOL
```

### Capability Boundary at Configuration Time

Per-identity credential requirements are **declared once, enforced on save**. Each tool and each MCP session records whether the connection needs credentials belonging to the identity; an agent type or session that binds a credential-requiring tool to a built-in identity is **refused when configuration is saved**, naming the requirement and pointing to the tenant's provider route. Refusal therefore never arrives as a mid-run surprise. Connections that use platform-held credentials (server API keys, static session credentials) run normally under either kind, because nothing is injected on the identity's behalf.

### Provider Upgrade Path

Connecting the tenant's own provider later does not create a dual-provider runtime and never chains built-in identities to a provider: agent types are **re-pointed** to provider-backed identities, while built-in identities remain as internal historical principals so execution and audit history stays intact.

## Agent Identity Token Health

Every agent identity's **refresh token** is continuously classified by the Control Center **Token Health Service** into `healthy` / `expiring-within-7-days` / `expired` (see [Token Refresh Service](token-refresh.md)). The access token is renewed automatically, so its expiry alone never produces an alert; identities without a refresh token fall back to their access-token expiry. Two remediation entry points surface this state:

- **Dashboard token health cards** — per-category counts with click-through to the identity page, where an expired identity can be refreshed or re-authenticated.
- **Execution preflight** — before any execution starts, the Communication Hub asks Control Center (via the internal preflight endpoint over `internal_httpx_client`, signed tenant headers) to validate every refresh-token credential the execution will use, including subagents. An expired refresh token (or unrecoverable refresh failure) blocks the execution (422) with a re-auth message; expiring-soon proceeds with a warning; a refreshable access token that happens to be expired does not block. Agents never see tokens — only the outcome.

The identity → role → permission resolution chain is unchanged by token health.

**Built-in identities are not applicable.** They hold no token, so they are never classified, never selected as preflight credential targets, never counted in health totals, and never enter the `healthy` / `expiring-within-7-days` / `expired` table or an audit row. They surface no "unknown" state and have no refresh, re-authentication or expiry-warning duty. The "no refresh token → fall back to access-token expiry" rule continues to apply only to provider-backed identities.

## Inline Identity Provisioning (Agent Management Panel)

The [Agent Management Panel](agent-management-panel.md) provisions an agent identity inline by mounting the shared identity dialog, which reuses the **existing OAuth sign-in popup flow** end-to-end via Control Center only: the authorization URL is requested from the existing Control Center endpoint, the provider consent happens in the popup, and the existing popup callback route completes sign-in. No new authentication path is introduced; tokens remain stored as tenant-bound protected envelopes and refreshed automatically by Control Center, and the identity → role → permission resolution chain is unchanged. Creating a **built-in** identity inline uses the same dialog with no provider round-trip: the principal is persisted token-free, and the same save-time capability check applies.

## Sandboxed Scripts

Scripts never receive identity tokens or credentials. They bind to the
executing agent's session under the same dual identities (certificate +
per-call injected tokens handled by Communication Hub); the sandbox adds no
new identity surface — its single egress is the injected session-bound tool
client, and a secret-shape guard at validation keeps credential-shaped
strings out of script source.
