# Identity

## Overview

Identity is a foundational concern that controls authentication for all users and agent types. The platform supports two authentication paths for agents:

- **mTLS Certificates** — Used by internal Agent Runtime instances. Certificates are issued by the Control Center CA.
- **API Keys** — Used by external third-party AI agents connecting to the Communication Hub MCP endpoint. Keys are provisioned by platform administrators and validated via mTLS-secured internal calls from CH to CC.

The platform ships with a bundled Keycloak instance that is provisioned automatically on first run. Operators may configure any external OIDC-compliant provider (Keycloak, Azure Entra ID, or any standards-compliant IdP) via the System Config UI or Setup Wizard. All OIDC configuration is stored in the database as the source of truth; a one-time migration from the legacy `config/identity.yaml` file runs on startup when upgrading from an earlier version.

Multiple OIDC providers can be configured concurrently — one for human users and one for agent identities — each with its own issuer URL, client credentials, and claims mapping. Provider configuration is stored **per tenant**: the registry is keyed by tenant, and a credential issued by tenant A's provider cannot authenticate to tenant B. Resolution is **strict per-tenant**: a tenant's token is validated against its **own provider slot only** — there is no shared/root fallback chain, so a credential from another tenant's (or the root tenant's) provider can never authenticate into a tenant. With the tenancy switch off, all providers resolve from the **root slot**. Runtime token validation uses per-provider JWKS keys cached in memory by the Per-Tenant OIDC Provider Registry for hot-reload without service restart, and binds the JWT tenant claim to the resolved tenant. A separate, OIDC-independent credential path exists for self-serve: the **owner platform account** (email + password issued by the platform itself), valid only in its own tenant. Sign-in uses a single unified topology — the workspace address routes to the tenant's OIDC provider or the platform-issued password path; super-admin break-glass remains at the root workspace sign-in.

Regardless of which authentication path is used (mTLS cert, API key, or OIDC JWT), the **identity → role → permission resolution chain is unchanged**. Each path adds a new entry point but does not alter the underlying permission model.

An agent identity itself is not unconditionally provider-dependent: it comes in two kinds — **provider-backed** (an OIDC principal with tokens) and **built-in** (owned entirely by Parthenon, token-free). See [Agent Identity Kinds](#agent-identity-kinds).

## Authentication Pipeline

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
    PUB -->|yes| ANON[Anonymous Access]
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

- Routes marked public (setup wizard, OIDC callback, health checks) skip authentication entirely

## Component Architecture

```mermaid
flowchart TB
    subgraph Setup["Setup & Config"]
        WZ[Setup Wizard UI]
        SW[Setup Wizard API]
        SCAPI[System Config API]
        OCR[OIDC Config Service]
        BS[Bootstrap Service]
    end

    subgraph Runtime["Runtime Auth"]
        AM[Auth Middleware]
        SAR[Super Admin Auth Service]
        OPR[OIDC Provider Registry]
    end

    subgraph External
        KC[Keycloak]
        EXT[External OIDC Providers]
    end

    subgraph Store["Config Store"]
        IPC[(identity_provider_configs)]
        SAC[(super_admin_credentials)]
    end

    WZ -->|setup| SW
    SW -->|write config| OCR
    SCAPI -->|manage providers| OCR
    OCR -->|CRUD| IPC
    BS -->|one-time migrate| IPC
    BS -->|seed super admin| SAC

    AM -->|1. super admin| SAR
    AM -->|2. OIDC JWT| OPR
    SAR -->|read creds| SAC
    OPR -->|hot-reload| IPC
    OPR -->|OIDC discovery + JWKS| KC
    OPR -->|OIDC discovery + JWKS| EXT
```

## Component Responsibilities

| Component | Responsibility |
|---|---|
| **Setup Wizard UI** | React multi-step wizard shown on first run; guides admin through provider selection and credentials entry |
| **Setup Wizard API** | Unauthenticated REST endpoints for first-run identity configuration; delegates persistence to OIDC Config Service |
| **System Config API** | JWT-protected REST endpoints for CRUD on identity providers, super admin enable/disable, OIDC connectivity test, and test-login validation |
| **OIDC Config Service** | Full CRUD for identity provider configurations in the database (replacing static `identity.yaml`); validates OIDC Discovery endpoints; stores client secrets as tenant-bound protected envelopes (decrypted only inside Control Center, returned as a configured indicator) |
| **Bootstrap Service** | Startup initialisation: one-time migration from `identity.yaml` to database, super admin credential seeding from environment variables, OIDC Provider Registry initialisation |
| **Auth Middleware** | Three-tier pipeline: super admin local auth → OIDC JWT validation → public fallback; per-request provider resolution |
| **Super Admin Auth Service** | Local credential validation against stored hashes; short-lived JWT issuance; enable/disable toggle |
| **OIDC Provider Registry** | Registry keyed by tenant; in-memory cache of provider configs from database; per-provider JWKS key cache with TTL refresh; hot-reload without restart; multi-provider resolution for Auth Middleware; JWT tenant claim bound to the resolved tenant; strict per-tenant resolution (own slot only; root slot when tenancy off; no shared/root fallback) |
| **Tenant Resolution Middleware** | Establishes the tenant context once per request from a verified source (address subdomain or tenant header); fail-closed in multi-tenant mode; bypassed (root tenant) when the tenancy switch is off |
| **Owner Platform Account** | Platform-issued email + password credential for self-serve tenants; independent of the per-tenant OIDC registry; valid only in its own tenant |

## Provider Modes

| Mode | Description |
|---|---|
| **Bundled Keycloak** | Keycloak runs as a Docker Compose service; provisioned automatically on first run |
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
