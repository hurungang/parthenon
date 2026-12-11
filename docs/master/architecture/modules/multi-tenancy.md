# Multi-Tenancy Architecture

## Overview

Multi-tenancy turns the single-tenant deployment into a shared platform serving many organizations with hard logical isolation. Key invariants:

- **Root tenant = platform** — the workspace `root` is a tenant like any other (not a separate plane); it hosts platform staff, holds the migrated legacy global roles, and is the home of all `platform::` permission types. When the tenancy switch is off, the deployment resolves to the root tenant — a one-tenant world with legacy behavior preserved.
- **Single resolution point** — tenant context is established exactly once per request in Control Center, from a verified source (tenant address subdomain, or tenant header for API/MCP clients); fail-closed in multi-tenant mode.
- **Control Center is the sole database gateway** — every read and write (including quota usage counting) passes through tenant-scoped repositories; no other service touches the database.
- **Read-only propagation** — Agent Runtime and Communication Hub receive a signed, immutable tenant context over the existing mTLS channels; no new trust paths.
- **Strict tenant isolation (fail-closed)** — signed `X-Internal-Tenant-*` headers are **mandatory** on every `/api/v1/internal/*` data-plane hop; missing, stale, or invalidly signed requests are rejected with 401 before any handler or DB access (no verify-if-present). When the tenancy switch is off, every context (request, internal, scheduler, seeder) resolves to the root tenant — never tenant-less.
- **Quota governance** — license tiers (free / team / enterprise) with limits enforced only in Control Center across four dimensions: users, agent types, built-in agent identities, and monthly executions. Each tier carries one editable default limit set; a new tenant is seeded from its tier; and an effective limit is the tenant override falling back to the tier default. Over-quota actions are refused there and never dispatched.

### Strict Tenant Isolation

The isolation properties below are **as-built** cross-cutting invariants; they apply to every module documented under `modules/`.

- **Mandatory signed internal headers** — HMAC-signed `X-Internal-Tenant-Id/Slug/Timestamp/Signature` headers (per `backend/app/core/tenant_signature.py`) are required on all CC↔CH↔AR internal calls. Verification is fail-closed: absent or invalid signatures → 401 before any handler runs. Data-plane DB sessions without a resolved tenant are rejected (or bound to root when multi-tenancy is off) instead of running unscoped; every data-plane service additionally applies explicit tenant predicates as defense in depth.
- **Egress choke point** — all CH/AR → CC internal HTTP goes through the shared `internal_httpx_client` (`app/core/internal_http.py`), which automatically attaches the forwarding tenant headers on every outbound internal call, so no call site can forget them.
- **Signing origin** — **Control Center is the only signing origin** for internal calls. CH and AR are **forward-only receivers**: they verify and forward received tenant headers but never sign new ones. The WS chat path in CH mints per-call signatures from its already-verified tenant context (bound from the token's tenant claim).
- **Retired concepts** — the NULL-tenant "shared slot" on the data plane (shared data types, NULL-tenant seeded skills, shared recipient groups) and the platform-wide MCP tool registry no longer exist. All legacy NULL-tenant rows were adopted into the root tenant by an idempotent data migration; `tenant_id` is NOT NULL on data-plane tables and NULL tenant at dispatch/creation is a hard error.
- **Login/identity plane (strict)** — per-tenant IdP resolution uses the tenant's **own slot only** (no shared/root fallback chain); with tenancy OFF, providers resolve from the root slot. Vendor interactions go through the Control Center decision provider abstraction (multi-vendor client factory), so decision-provider backends are tenant-resolved, not hard-wired.
- **Secrets are tenant-bound** — every stored credential is a tenant- and record-bound envelope decrypted only in Control Center (see [Secret Protection & Key Custody](../security/secret-protection.md)). Data adoption re-protects adopted rows with the adopting tenant's key generation and binding, so ciphertext never carries another tenant's binding forward. One credential family is the exception by design: the **platform email integration** envelope binds to platform scope (no tenant, no tenant parent), because it serves mail that precedes tenant context.
- **Platform lifecycle mail is never tenant-resolved** — the **platform email integration** is a first-class platform entity configured in platform settings (not a `platform_settings` key, not a tenant setting) and behaves identically with `multi_tenancy_enabled` on or off. It consults no tenant channel, no recipient group and no tenant delivery log, and it records platform-scoped attempts in its own delivery record.

## Tenant Resolution and Token Validation

Tenant context flows through a single pipeline: resolve → validate → bind → propagate. Any mismatch between the resolved tenant and the token's tenant claim is a rejection; unresolvable tenants are rejected before reaching any feature logic. When the switch is off, resolution is bypassed and everything binds to the root tenant (the switch-gated public registration group is the only exemption).

```mermaid
flowchart TD
    REQ[Inbound Request<br/>browser subdomain or tenant header]
    SW{Tenancy Switch<br/>default OFF}
    ROOT[Root Tenant<br/>one-tenant world]
    TRM[Tenant Resolution Middleware<br/>resolve once · fail-closed]
    PUB[Public Registration Endpoints<br/>only unauthenticated group]
    AM[Auth Middleware]
    POR[Per-Tenant OIDC Registry<br/>own slot only · root slot when off]
    CHKC{JWT tenant claim<br/>== resolved tenant?}
    TC[Immutable Tenant Context]
    AR[Agent Runtime<br/>signed headers over mTLS]
    CH[Communication Hub<br/>signed headers over mTLS]

    REQ --> SW
    SW -->|off| ROOT --> TC
    SW -->|on| TRM
    PUB -.->|switch-gated exemption| SW
    TRM -->|unresolvable → reject| REQ
    TRM --> AM
    AM --> POR
    AM --> CHKC
    CHKC -->|mismatch → reject| REQ
    CHKC -->|match| TC
    TC --> AR
    TC --> CH
```

Sign-in uses a single unified topology: the workspace address routes to the tenant's OIDC provider or the platform-issued password path; signing in at the root workspace with platform roles leads to the platform console; super-admin break-glass remains available at the root workspace sign-in. Platform password sign-in **targets any active membership** of the account — one membership (or a matching addressed workspace) binds a session directly, several produce a chooser backed by a short-lived, single-purpose selection credential that is re-checked before any session is issued, and a non-member is refused. There is no workspace switching — one session = one tenant.

## Permission Containment and Row-Level Scoping

Permissions are evaluated **only within the session's resolved tenant** — the containment invariant. The permission engine has no global tenant-less role collection; legacy global roles (e.g., legacy `system_admin`) migrated into the root tenant as ordinary tenant roles at adoption. Cross-tenant protection is layered: session tenant + row-level scoping at the sole DB gateway + containment. Tenant root membership is immutable — no actor can demote or remove it; alias editing is root-only. Access to platform modules is granted purely by containment (session tenant is root **and** `platform::` grants held in the root tenant's role space) — no separate membership gate.

```mermaid
flowchart TD
    TC[Tenant Context<br/>immutable per request]
    RP[require_permission dependency]
    ENG[Permission Engine<br/>evaluate within session tenant only]
    MAN[Resource Type Manifest<br/>incl. platform:: · tenant-mgmt · license types]
    CONTAIN{Grant contained in<br/>session tenant?}
    GRANT[Tenant roles + policies<br/>incl. root tenant's platform:: space]
    TSR[Tenant-Scoped Repositories<br/>automatic row-level filter]
    DB[(PostgreSQL<br/>CC-only)]
    AUD[Audit + OTEL<br/>tenant attribution]
    XATT[Cross-Tenant Attempt<br/>not found / denied + security event]
    ROOTP[Tenant Root Protection<br/>immutable membership · root-only alias]

    TC --> RP --> ENG
    ENG --> MAN
    ENG --> CONTAIN
    GRANT --> CONTAIN
    CONTAIN -->|yes| TSR --> DB
    CONTAIN -->|no| XATT --> AUD
    TC --> ROOTP --> DB
```

## Root Tenant Platform Model

The root tenant is the platform plane implemented *as a tenant*. Platform modules (tenant lifecycle, licensing, tenant overview) are gated by `platform::` resource types that exist only in the root tenant's role/policy space — a tenant user, even a tenant root, can never hold them because their tenant's role space contains none. Platform surfaces expose tenant metadata only, never tenant business data.

```mermaid
flowchart TB
    subgraph ROOTW["Root Tenant (workspace root)"]
        PS[Platform Staff Roles<br/>hold platform:: grants]
        PM[Platform Modules<br/>tenant lifecycle · licensing · overview]
        TP[Tenant Provisioning Service<br/>onboarding · root-tenant adoption]
        LG[Legacy Global Roles<br/>migrated in at adoption]
    end
    subgraph TEN["Each Tenant"]
        TR[Immutable Tenant Root]
        MEM[Members · Roles · OIDC Config<br/>shared modules, tenant-scoped]
    end
    PACCT[Owner Platform Account<br/>platform-issued email + password]
    LIC[Licensing Service<br/>tier defaults · tenant overrides]
    QUOTA[Quota Usage Tracking<br/>calendar-month buckets per tenant]
    DB[(PostgreSQL<br/>CC-only)]

    PS --> PM --> TP
    LG --> PS
    PACCT --> TR
    TP --> TR
    TR --> MEM
    PM --> LIC --> QUOTA --> DB
    MEM --> DB
```

## Tenant Admin Surfaces

A tenant's own administration belongs to its members, not to the platform: tenant settings, members, invitations, role and status changes, and the tenant's **own identity-provider slot configuration** are all self-service surfaces inside the tenant. They are also manageable conversationally by an already-authorized member, at parity with the web UI and under that member's own permission scope — `tenant::identity_providers` (`read` / `manage`) is a declared manifest submodule precisely so that sign-in-policy rewiring cannot ride on path-only authentication. Two boundaries hold: no tenant-admin family names a platform resource type, so platform modules remain unreachable by construction; and with the tenancy switch off the same families operate on the root tenant, because that is the only workspace a session can bind to.

## Self-Serve Registration and Licensing

The public registration endpoint group (the only unauthenticated group, active only with the tenancy switch on, with basic throttling) is **gated on platform email availability**: when the platform email integration cannot send, registration is refused for every visitor before any write. When it can, registration creates the tenant, the owner's platform-issued account and the tenant root membership in **one commit**, issues **no session**, and leaves the account **unverified and unusable until the address is verified** — the response is a verification-required result, never a credential. A post-commit send failure leaves the account unverified and returns an honest failure with a resend affordance, so account existence never becomes a false success. Duplicate emails and users who already own a tenant (one owned tenant per user) are rejected with clear messages and no partial data. Accounts that existed before verification shipped are grandfathered as verified.

Provisioning also seeds an **explicit licence derived from the tenant's tier** (default free), so a new tenant has usable limits immediately and no manual licensing step is required. Plan limits are data, not constants: each tier's default set covers users, agent types, monthly executions and built-in agent identities, and an effective limit resolves as **tenant override → tier default**, with a platform-admin console that edits both. Editing a tier default applies to tenants created afterwards and to dimensions a licence does not override; explicit tenant values are never rewritten, and licence history keeps supersede semantics.

Quota gates sit at three existing integration points: auth middleware/request dependencies, tenant APIs (user invitation, agent-type creation, built-in identity creation), and execution submission — including the scheduler, which consults quota at dispatch time. Blocked actions return structured feedback (tier / limit / usage / upgrade path); quota-exhaustion events are audited and OTEL-attributed, visible to the platform admin, and one exhausted dimension never blocks unrelated actions.

## Integration Summary

| Concern | Mechanism |
|---|---|
| Tenant resolution | Address subdomain (browser) or tenant header (API/MCP), once per request, fail-closed |
| Token validation | Per-tenant OIDC registry (own slot only; root slot when tenancy off); JWT tenant claim must match resolved tenant |
| Data isolation | Tenant-scoped repositories at the sole DB gateway — automatic row-level filtering |
| Permission | Containment: grants evaluated only within the session tenant; no global roles |
| AR/CH propagation | Signed immutable tenant headers over existing mTLS; no new trust paths |
| Internal calls | Signed `X-Internal-Tenant-*` headers mandatory, fail-closed 401; CH/AR verify-and-forward only; CC is the sole signing origin; all CH/AR→CC egress via `internal_httpx_client` |
| Shared-slot legacy | Retired: NULL-tenant rows adopted into root; `tenant_id` NOT NULL on data plane; exact tenant matching only |
| MCP API keys | Issued per tenant; validation binds the session to that tenant |
| Third-party clients | Clients and their credentials (`secret` / `publishable`) are tenant-scoped under strict isolation: created, validated, and resolved within the owning tenant, never reaching another tenant's agent types or resources |
| A2A messaging | Broker never routes across tenants; pairs must share the tenant context |
| Quota | Single decision point in CC; four dimensions (users · agent types · built-in identities · monthly executions); scheduler consults at dispatch; usage never refunded |
| Licence resolution | Tenant override → tier default; new tenants seeded from their tier; defaults editable, explicit tenant values never rewritten |
| Stored secrets | Tenant- and record-bound envelopes, decrypted only in CC; adoption re-protects with the adopting tenant's key generation; the platform email credential binds to platform scope |
| Platform account credentials | Account-wide, not workspace-scoped: an account is tenant-independent with memberships, so a password reset or change affects every session the account holds while the UX carries workspace context. No tenant resolution change and no new propagation path — verifying services honour invalidation on their next validation |
| Platform lifecycle mail | Platform-scoped and never tenant-resolved: the platform email integration sends verification and credential mail, records platform-scoped attempts, and consults no tenant channel, group or delivery log |
| Observability | Tenant attribution on all traces, logs, and audit events; cross-tenant attempts are security events |
