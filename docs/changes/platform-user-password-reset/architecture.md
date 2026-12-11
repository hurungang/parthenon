# Architecture Delta: Platform User Password Reset & Change

Adds a credential-recovery and password-change lifecycle for **platform-issued accounts only** (email + password issued by Parthenon for self-serve and trial tenants). Everything lives in Control Center plus the Web UI; account-lifecycle mail is carried by the singleton, operator-configured **platform email integration** through `PlatformMailDispatcher`, with no new dependency class. No new service, no new trust path, and no change for OIDC-federated users. (The earlier draft assumed a designated root-tenant notification channel; that design is superseded by the platform email integration and is retained here only as history.)

## 1. Changed Components

| Component | Change |
|---|---|
| **Control Center — platform account auth path** | Gains a full credential lifecycle (reset, change) beside the existing register / sign-in. Remains the sole owner of platform credentials and the sole database gateway. |
| **Control Center — platform session token issuance** | Tokens keep their shape (short-lived, tenant claim) but gain a validity generation so that previously issued tokens can stop validating. |
| **Control Center — token validation** | Every validation resolves whether the presented token is still valid for the account, so an invalidation takes effect on the next validation rather than after expiry. |
| **Web UI auth surfaces** | Sign-in page gains a reset entry point; account area gains a change-password surface; both reflect the account-wide (not workspace-scoped) effect and the federated-user alternative. |
| **Per-tenant OIDC provider registry** | Deliberately unchanged and **not** in the path — password reset works like the existing platform-account auth tier, outside the registry. |
| **Agent Runtime / Communication Hub** | Unchanged. They keep verifying Control Center-issued tokens and gain no new trust path. |

```mermaid
flowchart TB
    subgraph CC["Control Center — sole DB gateway · sole credential owner"]
        PA[Platform Account Auth Path<br/>register · sign in]
        PL[Password Lifecycle<br/>new: reset · change]
        TK[Platform Session Token Issuer<br/>short-lived JWT · tenant claim]
        VAL[Token Validity Check<br/>on every validation]
        CFG[Email Delivery Config<br/>platform email integration · operator-owned]
    end
    UI[Web UI<br/>sign-in · password surfaces]
    AR[Agent Runtime<br/>unchanged]
    CH[Communication Hub<br/>unchanged]
    OIDC[Per-Tenant OIDC Registry<br/>deliberately not in path]

    UI -->|reset · change| PL
    PA --> TK
    PL -->|replace credential| PA
    PL -->|invalidate all sessions · advance credential generation| TK
    PL -->|send email| CFG
    TK --> VAL
    VAL -->|still valid?| AR
    VAL -->|still valid?| CH
    OIDC -.->|not used| PL
```

## 2. New Components

All new components are internal to Control Center or are an external provider the operator configures — no new deployment unit.

```mermaid
flowchart TB
    subgraph CC["Control Center"]
        RQ[Reset Request Handler]
        TH[Abuse Throttle<br/>per account · per source]
        RI[Reset Token Service<br/>hashed at rest · single use · short TTL]
        PW[Password Update Service<br/>existing password rules]
        CP[Change Notification Composer]
        MAIL[Platform Mail Dispatch<br/>PlatformMailDispatcher · no tenant channel<br/>honest outcomes]
    end
    OP[Platform Operator]
    CFG[(Platform Email Integration<br/>singleton · platform-scoped)]
    EP[Email Provider<br/>SMTP or API-based]

    RQ --> TH
    TH --> RI
    RI --> MAIL
    PW --> CP
    CP --> MAIL
    OP -->|configures + tests| CFG
    CFG --> MAIL
    MAIL -->|outbound only| EP
```

| New component | Responsibility |
|---|---|
| **Reset Request Handler** | Accepts a reset request, always answers identically, and never reveals whether an address has an account — the single documented exception being a federated-only address, which is directed to its identity provider. |
| **Abuse Throttle** | Limits reset and change attempts per account and per source; refusal is explicit and actionable. |
| **Reset Token Service** | Issues, stores and consumes reset tokens: hashed at rest, single use, short-lived, superseded by a newer request. |
| **Password Update Service** | Applies the existing password rules unchanged and replaces the stored credential. |
| **Change Notification Composer** | Sends the "your password changed" email after a successful reset or change. |
| **Account-Lifecycle Mail Path** | A platform mail path (`PlatformMailDispatcher`) over the existing SMTP/SendGrid/Resend provider implementations, not a new email capability. The new work is (a) a password-lifecycle mail path built on the platform email integration, and (b) a visible operator health/config fact when the integration is not configured or failing. Operator-configured, outbound only, and honest when unavailable. |

**Security boundary properties (binding, not optional):** reset tokens hashed at rest and single use within a short TTL; rate limiting per account and per source; identical response wording, timing and next step for unknown addresses; no credential material, token material or reset links in logs or traces; a failed or unconfigured email send surfaces as a visible failure plus the documented administrator fallback, never as success.

**Platform-level sending, never tenant-scoped (binding):** password reset requests arrive **before** any authentication, and a platform account is tenant-independent — one account can belong to several workspaces. Account-lifecycle mail must therefore travel through the **singleton platform email integration** via `PlatformMailDispatcher`, recorded as a platform-scoped `PlatformEmailDelivery`, never a tenant-scoped channel or group, and the send decision must never depend on a resolved tenant. (This supersedes the earlier "designated root-tenant notification channel" design.)

## 3. Integration Points

| Integration | New / Changed | Property |
|---|---|---|
| Web UI → Control Center (public reset surfaces) | New | Unauthenticated request and redemption, throttled, non-enumerable response. |
| Web UI → Control Center (change password) | New | Authenticated, requires the current password, platform accounts only. |
| Control Center → Email Provider | Existing provider implementations, platform mail carriage | The platform email integration configures the sender; `PlatformMailDispatcher` sends password-lifecycle mail through the existing SMTP/SendGrid/Resend providers. Outbound only, operator-configured; unavailable email degrades only the email-dependent steps, visibly. |
| Control Center → Database | Unchanged mechanism | Still the only database gateway; reset tokens and account state live here. |
| AR / CH → Control Center (token validation) | Changed semantics | Same call path, but validity now reflects invalidation on the next validation. Any cached token validity must be reconciled with that. |
| OIDC providers | Unchanged / excluded | Federated users are told their credentials belong to their provider. |

```mermaid
flowchart LR
    WEB[Web UI]
    CC[Control Center]
    DB[(Database<br/>CC-only)]
    OIDC[Per-Tenant OIDC Providers]
    MAIL[Email Provider<br/>platform email integration · outbound]
    AR[Agent Runtime]
    CH[Communication Hub]

    WEB <-->|sign-in · reset · change| CC
    CC --> DB
    CC <-->|federated users only| OIDC
    CC -->|transactional email| MAIL
    AR -->|token validation| CC
    CH -->|token validation| CC
```

The Control Center → Email Provider hop reuses the existing provider implementations. Because resets arrive pre-authentication and accounts are tenant-independent, the mail is sent by `PlatformMailDispatcher` against the singleton platform email integration and never a tenant-scoped channel.

## 4. Data Flow Changes

**Self-service reset.** Identical confirmation for an address with no account and for a platform-issued account; the federated-only address is the one documented exception, directed to its identity provider. The email and the redemption are the only places the difference exists.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Web UI Sign-in
    participant CC as Control Center
    participant DB as Database (CC-only)
    participant EP as Email Provider

    U->>UI: Request reset for an email
    UI->>CC: Reset request
    CC->>CC: Throttle check (account + source)
    CC->>DB: Look up platform account
    CC->>DB: Store hashed reset token (single use, short TTL)
    CC->>EP: Send reset email
    CC-->>UI: Identical confirmation (account or not)
    UI-->>U: Same wording · timing · next step
    U->>UI: Redeem link with new password
    UI->>CC: Redeem token
    CC->>DB: Consume token · apply password rules · replace credential
    CC->>DB: Invalidate all sessions (including any current one)
    CC->>EP: Password-changed notification
    CC-->>UI: All sessions ended · no auto sign-in
```

**Reset ends every session, including the requester's.** A successful reset invalidates **all** sessions for the account — any session already open on the requesting browser included. There is no auto sign-in after reset: the user must sign in again with the new password.

**Signed-in change.** The change is account-wide while the surrounding UX carries the current workspace context — a deliberate, documented behaviour because accounts are tenant-independent with memberships, not a leak.

```mermaid
sequenceDiagram
    actor U as Signed-in User
    participant UI as Web UI Account
    participant CC as Control Center
    participant DB as Database (CC-only)
    participant EP as Email Provider
    participant AR as Agent Runtime / Comm Hub

    U->>UI: Current password + new password
    UI->>CC: Change request
    CC->>CC: Verify current password · apply existing rules
    CC->>DB: Replace credential · advance token validity generation
    CC->>EP: Password-changed notification
    CC-->>UI: This session stays signed in
    U->>AR: Request from another device with old token
    AR->>CC: Validate token
    CC-->>AR: No longer valid → re-authentication required
    AR-->>U: Signed out · sign in with new password
```

**Cross-cutting consequence:** Agent Runtime and Communication Hub verify tokens issued by Control Center, so session invalidation must be effective on the next validation without a new propagation path. Any caching of token validity — in Control Center's validation path or at a verifying service — must be accounted for so a stale "valid" answer cannot outlive the change.

## 5. Master Architecture Update Instructions

- **`docs/master/architecture/modules/identity.md`** — add a fourth authentication concern, **platform-account lifecycle** (reset, change, email dependency, session invalidation), alongside super admin, OIDC JWT and public fallback. State that it sits outside the per-tenant OIDC provider registry by design; extend the component and pipeline diagrams with the lifecycle components and the platform email integration as the outbound dependency (required for reset delivery and self-serve onboarding, not for deployment or federated sign-in); extend the component-responsibility table.
- **`docs/master/architecture/modules/multi-tenancy.md`** — record that a platform-account credential change is account-wide while the UX carries workspace context: accounts are tenant-independent with memberships, the change introduces no tenant resolution change, no new propagation path, and no cross-tenant data exposure.
- **`docs/master/deployment/services.md`** — note in the Control Center role text that the **platform email integration and its dispatcher are now on the password-lifecycle path**; add no new service row and no new dependency class, and keep the "three segregated services / CC-only database" rules unchanged.
- **`docs/master/deployment/environment-variables.md`** — document `FRONTEND_BASE_URL` (browser-facing origin for reset and verification links; default `http://localhost:5173`), the dependence on the platform email integration's configuration, and the visible degradation and administrator fallback when email is unavailable or failing. Do not describe tenant notification-channel configuration as the way this mail is sent.
- **`docs/master/deployment/operational-runbooks.md`** — add the documented administrator fallback for a locked-out user when email is unavailable.
- **`docs/master/architecture/system-overview.md`** — touch only the startup-validation / external-dependency note to place the platform email integration as an outbound dependency required for self-serve onboarding and reset mail; service segregation invariants and the "agents never receive sensitive data" property do not change.
- **Do not** modify the Agent Runtime or Communication Hub module pages: no new trust path, endpoint or credential surface is added there.
