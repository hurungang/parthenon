# Architecture Delta: Platform Email Integration

Parthenon gains a **second, platform-scoped email sender** beside the tenant notification channels. Email today only exists as a tenant-owned channel resolved from the workspace in which an action happens — but the two most important account-lifecycle messages are produced *before any workspace exists*. This change makes the platform itself a first-class sender: one platform email integration — its own entity configured in platform settings, **not** a `platform_settings` key — used by every platform-level consumer, with a four-state availability (not configured / not yet verified / working / failing) **derived** from stored facts rather than asserted.

Because verification email is now mandatory, the integration is also an **admission dependency**: self-serve registration is offered only when the integration can send, and a platform-issued account cannot sign in until its address is verified. Registration creates the account, workspace and root membership in one commit but mints **no session**; verification is a hard gate at sign-in, not an advisory banner.

All new work lives in **Control Center** (plus Web UI surfaces and the operator's mail provider). No new service, no new trust path, no change to Agent Runtime or Communication Hub, and tenant notification channels are untouched. This change **supersedes** `platform-user-password-reset`'s assumption of "a designated root-tenant notification channel": the predecessor keeps its reset and change flows and becomes a consumer of this mail path. `PasswordResetRequest` and the credential-version / session-invalidation fields stay **owned by the predecessor** and are not duplicated here.

## 1. Changed Components

| Component | Change |
|---|---|
| **Control Center — platform settings** | Gains a first-class singleton **Platform Email Integration** entity beside the tenancy switch: its own record and protected property rows, **not** a `PlatformSetting` key. Tenant-agnostic, cluster-wide cached, audited, and fully independent of `multi_tenancy_enabled`. |
| **Control Center — platform settings API** | Gains a dedicated email-integration route group (read / save / remove / test-send) guarded by the platform-level settings permission. Existing keys are unchanged. |
| **Control Center — ownership of the secret-borne credential** | The integration's secret property is envelope-encrypted with a **platform-scoped, tenant-agnostic** context, registered in `backend/app/core/secret_registry.py`. Control Center remains the sole decryptor, and only at send time. |
| **Control Center — registration availability gate** | **New decision point.** Self-serve registration is offered only while the integration is configured, enabled and not known-failing. When it is not, registration is refused **before any account, tenant or membership write**, with one message for every visitor. |
| **Control Center — self-serve registration path** | Creates account, workspace and immutable root membership in **one commit**, then opens a verification request. The account starts **unverified** and the response is a **verification-required result carrying no platform token and no session** — the Web UI routes to a check-email screen, not onboarding. A post-commit send failure leaves the account unverified and returns an honest failure with a resend affordance. |
| **Control Center — platform account auth path** | Sign-in becomes an **admission gate**: after successful password verification the account must be verified, otherwise sign-in is refused with a distinct **`email_not_verified`** outcome (never the generic auth failure) plus a resend affordance. Federated accounts are unaffected. The reset entry point keeps deployment-level availability messaging. |
| **Control Center — notification dispatch** | The existing provider implementations (SMTP, SendGrid, Resend), the encrypted-property handling and the delivery-outcome reporting are **reused unchanged**; a platform send path is added that does not require a channel row or a recipient group. |
| **Control Center — account-lifecycle mail path (predecessor)** | Re-resolved: instead of designating a root-tenant channel through a platform setting, it addresses the platform email integration. Its reset/change flows are otherwise untouched. |
| **Web UI — platform settings** | Gains the integration management surface: provider family, sender identity, credential **configured** indicator, availability state, test send, disable/remove. |
| **Web UI — account & sign-in surfaces** | Sign-up is replaced by a **check-email screen** (never onboarding) with a resend action; the sign-in page gains the **email-not-verified** refusal with resend; the reset completion surface points unverified users to verification/resend. The advisory unverified banner in account settings is **removed** — unverified users cannot reach that surface. |
| **Tenant notification channels, recipient groups, tenant delivery log** | **Deliberately unchanged.** Platform email is not a channel, is not listed among tenant channels, is never routed by a tenant, and never writes the tenant delivery log. |
| **Agent Runtime / Communication Hub** | **Unchanged.** No new endpoint, no new trust path, no credential or key material. |

```mermaid
flowchart TB
    subgraph CC["Control Center — sole DB gateway · sole credential owner"]
        PS["Platform Settings<br/>integration entity · not a settings row"]
        PSA["Platform Settings API<br/>integration · test send"]
        GATE["Registration Availability Gate<br/>refuse before any write"]
        REG["Registration Path<br/>no session · verification required"]
        SG["Sign-in Admission Gate<br/>verified required · email_not_verified"]
        PLM["Account-Lifecycle Mail<br/>no tenant channel"]
        NDS["Notification Dispatch<br/>providers reused"]
        DEL[("Platform Email Delivery Record<br/>new · platform-scoped")]
    end
    UI["Web UI<br/>platform settings · check-email · sign-in"]
    EP["Email Provider<br/>SMTP · SendGrid · Resend"]
    TCH["Tenant Notification Channels<br/>unchanged · not on this path"]
    DB[("Database<br/>CC only")]
    AR["Agent Runtime<br/>unchanged"]
    CH["Communication Hub<br/>unchanged"]

    UI -->|"configure · test"| PSA
    UI --> GATE
    GATE -->|"available"| REG
    UI --> SG
    PSA --> PS
    REG -->|"post-commit request"| PLM
    SG -->|"resend · reset entry"| PLM
    PSA -->|"test send"| PLM
    PLM --> NDS
    NDS -->|"single outbound send"| EP
    PLM --> DEL
    TCH -->|"unchanged"| EP
    PS --> DB
    DEL --> DB
```

## 2. New Components

**Binding decisions**

- **A dedicated platform email delivery record replaces reuse of the tenant delivery log for these emails.** The tenant delivery record is channel-bound (a channel and recipient group are mandatory) and tenant-scoped; a platform lifecycle send has neither. Reusing it would force a fake channel/tenant attribution, expose platform attempts in a tenant-owned surface, and require a redacted-body workaround. The dedicated record is platform-scoped and carries only: consumer, recipient address, outcome, attempt/completion time, failure reason. It never carries a credential, message body, link or token.
- **Exactly one integration is authoritative** — a singleton, enforced at the data layer, so there is never ambiguity about which sender a lifecycle message used.
- **Availability is derived, never asserted** — the integration stores only objective facts (`enabled`, last success / failure / test time and failure reason); the four states are computed from those facts together with the recorded outcomes of real attempts. There is no stored status a caller could set, so the display cannot lie: only a successful attempt can produce "working", and "configured" can never render as "working".
- **Availability is also an admission input, not just a label.** The same derived fact that the operator sees decides whether self-serve registration is offered and whether email-dependent steps degrade honestly. One source, two consumers — settings surface and admission gate can never disagree.
- **Verification is a hard gate, not an advisory state.** The account's verification fact is read at sign-in admission and at reset completion; no workspace capability, and no persistent account-settings banner, exists for an unverified session because no such session is ever issued.
- **No session is produced anywhere on the verification path.** Registration, resend and confirmation each return a result, never a credential: confirmation flips the account's email status to verified and the result page directs the user to sign in. The single authentication event in the whole lifecycle remains a passed sign-in gate.

```mermaid
flowchart TB
    OP["Platform Admin"]
    subgraph CC["Control Center"]
        EI["Platform Email Integration<br/>provider family · sender identity<br/>singleton"]
        CR[("Credential Envelope<br/>platform scope · configured indicator only")]
        SEND["Platform Mail Dispatch<br/>no tenant resolution"]
        TEST["Test Send<br/>operator-chosen recipient"]
        VT["Verification Token Service<br/>digest at rest · single use · expiring<br/>throttled resend"]
        AVAIL["Availability Resolver<br/>not configured · untested · working · failing"]
        REC[("Platform Email Delivery Record<br/>consumer · recipient · outcome · reason")]
        RAG["Registration Availability Gate<br/>available only when configured + enabled<br/>and not known-failing"]
        ADM["Sign-in Admission Gate<br/>verified required · email_not_verified"]
    end
    VIS["Visitor / new account"]
    EP["Email Provider<br/>outbound only"]

    OP -->|"configure · disable · remove"| EI
    OP -->|"test send"| TEST
    EI --> CR
    TEST --> SEND
    SEND -->|"decrypt at send time only"| CR
    SEND -->|"one outbound message"| EP
    VIS -->|"register · resend · confirm"| VT
    VT -->|"verification message"| SEND
    SEND --> REC
    TEST --> REC
    REC --> AVAIL
    EI --> AVAIL
    AVAIL -->|"opens or closes registration"| RAG
    AVAIL -->|"honest state"| OP
    AVAIL -->|"deployment-level fact"| VIS
    RAG -->|"refuse before any write"| VIS
    ADM -->|"refuse unverified · offer resend"| VIS
```

| New component | Responsibility |
|---|---|
| **Platform Email Integration** | The single authoritative platform sender: provider family, sender identity, non-secret settings, operator `enabled` switch, and the facts of the last real send (last success / failure / test time, failure reason). Its own entity in platform settings — not a `platform_settings` row — and independent of the tenancy switch. |
| **Platform-scope credential envelope** | Holds the relay password or API key envelope-encrypted to the same standard as tenant credentials, but with a **platform-scoped (tenant-agnostic) context** bound to the integration record and registered in the secret registry. Decrypted only inside Control Center at send time; every surface reports configured / not-configured only. |
| **Platform Mail Dispatch** | The one outbound path for platform lifecycle mail. Selects the reused provider implementation, decrypts the credential for that single call, sends, and reports the true outcome. Requires no tenant, no channel row and no recipient group. |
| **Test Send** | Operator-initiated message to an address of the operator's choosing; updates last-test time and therefore the derived availability; recorded as an attempt like any other. |
| **Verification Token Service** | Issues, stores and consumes verification tokens bound to one account and the address registered at the time: digest at rest, single use, expiring, superseded by a newer request. Also serves the **public resend** capability — throttled per account, neutral response, never creating a second account or invalidating the existing one. |
| **Registration Availability Gate** | Decides whether self-serve registration is offered at all, from the derived availability: available when configured + enabled and not known-failing. When closed, it refuses every visitor identically and nothing is written. |
| **Sign-in Admission Gate** | Runs after successful password verification for platform-issued accounts only: verified accounts continue to a session; unverified accounts are refused with the distinct `email_not_verified` outcome and a resend affordance. Federated accounts bypass the gate entirely. |
| **Platform Email Delivery Record** (`PlatformEmailDelivery`) | One immutable record per platform email attempt — consumer, recipient, outcome, time, failure reason — readable by platform admins and support. Contains no credential, body, link or token. |
| **Availability Resolver** | Derives the four-state availability from configuration plus recorded outcomes — there is no stored status field to drift — and serves the same deployment-level fact to platform settings, the admission gates and every visitor-facing email-dependent step. |

**Consumer set (binding):** `registration_verification`, `password_reset`, `password_changed`, `test_send` — the closed vocabulary recorded on every Platform Email Delivery Record and the only consumers of this mail path. The three lifecycle consumers are owned elsewhere: registration verification by this change, password-reset delivery and the password-changed notice by `platform-user-password-reset`. All of them run through Control Center **before or without tenant context**, so the platform path must never resolve a tenant, a tenant setting or a tenant credential, and the predecessor's `PasswordResetRequest` and credential-version fields remain its own.

**Security boundary properties (binding):** platform-scoped credential never returned by any response, screen, log, export, error, audit entry or monitoring record; saving without re-entering it preserves it; a replacement is never echoed; the mail path records attempts without content; unavailability degrades only email-dependent steps and is reported identically to all visitors (no per-address behaviour that could become an existence oracle).

## 3. Integration Points

**API surface (route groups only).** No request/response shapes are defined here; schemas belong to the technical spec.

| Route group | Owner | Guard | Purpose |
|---|---|---|---|
| `/platform/settings/email-integration` | this change | platform-level settings permission — read for availability, manage for change | Read the singleton (non-secret settings + configured indicator + derived availability), save/replace it, disable, remove. Confined to the root workspace; invisible and immutable from every tenant. |
| `/platform/settings/email-integration/test-send` | this change | manage | Send a test message to an operator-chosen address; returns the true outcome, updates last-test time and therefore the derived availability. |
| `/auth/registration/*` | this change | public | Availability probe (deployment-level, identical for every visitor) and the register action, which refuses before any write when unavailable and otherwise returns a **verification-required result without a session token**. |
| `/auth/verification/*` | this change | request/resend/confirm public; status authenticated | Open or resend the verification message (throttled, neutral response, no second account), confirm a link token, read the account's verification status. No tenant context required; confirmation issues no session. |
| `/auth/sign-in` | changed guard behaviour | public | Unchanged credential verification; the success path now passes the admission gate, and an unverified platform account receives `email_not_verified` instead of a session. |
| `/auth/password-reset/*` | `platform-user-password-reset` — unchanged routes, new mail path | public, throttled | Capability probe, reset request, redemption. The probe now reports platform email availability (deployment-level) instead of a designated channel; delivery is carried by this change's mail path; completion does not bypass the sign-in gate. |
| `/auth/password/change` | `platform-user-password-reset` | authenticated | Unchanged flow; the password-changed notice it emits is now delivered through the platform mail path. |

```mermaid
flowchart LR
    PUB["Public auth surfaces<br/>registration · verification · reset"]
    ADM["Platform settings surface<br/>platform admins only"]
    CC["Control Center<br/>route groups above · platform scope"]
    DB[("Database<br/>CC only")]
    EP["Email Provider<br/>outbound"]
    OIDC["Identity providers<br/>federated users excluded"]
    CH["Communication Hub<br/>unchanged"]
    AR["Agent Runtime<br/>unchanged"]

    PUB --> CC
    ADM --> CC
    CC -->|"platform-scoped, no tenant resolution"| DB
    CC -->|"platform credential decrypt per call"| EP
    OIDC -.->|"credentials & addresses belong to the provider"| PUB
    CH -->|"tool calls · token validation"| CC
    AR -->|"execution · no new path"| CH
```

| Integration | New / Changed | Property |
|---|---|---|
| Web UI → Control Center (platform settings) | New route group | Platform admins only; credential reported as configured only; a save that omits the credential preserves it. |
| Web UI → Control Center (registration) | Changed | Availability is uniform for all visitors; a refused registration writes nothing; a successful one returns no session. |
| Web UI → Control Center (public auth surfaces) | Changed | Registration, resend, verification confirm, reset request/redeem stay public and throttled; no tenant header is required; sign-in refusals are actionable but grant no workspace access. |
| Control Center → Email Provider | Existing provider implementations, **new platform sender** | Outbound only, optional, operator-owned. Selected by the integration, not by a tenant. Availability is reported, never assumed. |
| Control Center → Database | Unchanged mechanism | Still the only database gateway. The integration, its credential envelope, verification requests, account verification fact and `PlatformEmailDelivery` records live here. |
| Tenant Plane (channels · groups · delivery log) | Explicitly excluded | Platform email is not a channel, does not appear in tenant channel lists, is not routed by a tenant, and writes no tenant delivery log entry. |
| Identity providers | Unchanged / excluded | Federated users are never sent verification or credential mail, are not gated by email verification, and are directed to their provider. |
| Agent Runtime / Communication Hub | Unchanged | Gain no endpoint, no credential, no key material and no trust path. |

## 4. Data Flow Changes

**Registration: availability gate, then one-commit creation, then verification.** The gate is evaluated before anything is written; the send is attempted only after the commit. Email being unavailable **after** the commit changes only the honest message and the resend path — never the account's existence, and never into a false success or a session.

```mermaid
flowchart TD
    V["Visitor opens sign-up"]
    AV{"Integration configured + enabled<br/>and not known-failing?"}
    NO["Registration refused · one honest message<br/>for every visitor · nothing written"]
    W["One commit: account (unverified)<br/>+ tenant + root membership"]
    TOK["Open verification request<br/>digest only · single use · expiring"]
    S{"Post-commit send<br/>succeeds?"}
    SENT["Check-email screen<br/>verification sent honestly"]
    FAIL["Check-email screen<br/>could not send · account stays unverified"]
    RES["Resend · public · throttled · neutral<br/>no second account"]
    DONE["Result page: verified<br/>directs to sign-in · no session"]

    V --> AV
    AV -->|"no"| NO
    AV -->|"yes"| W
    W --> TOK
    TOK --> S
    S -->|"yes"| SENT
    S -->|"no"| FAIL
    SENT --> RES
    FAIL --> RES
    RES --> DONE
```

```mermaid
sequenceDiagram
    actor V as Visitor
    participant UI as Web UI Sign-up
    participant CC as Control Center
    participant DB as Database (CC only)
    participant EP as Email Provider

    V->>UI: Open sign-up
    UI->>CC: Registration availability (public)
    alt Not configured · disabled · known failing
        CC-->>UI: Unavailable — same answer for every visitor
        UI-->>V: Honest message · form unavailable · nothing written
    else Available
        V->>UI: Email + password + workspace address
        UI->>CC: Register
        CC->>DB: One commit: account (unverified) + tenant + root membership
        CC->>DB: Open verification request (digest · single use · expiring)
        CC-->>UI: Verification required · no platform token · no session
        UI-->>V: Check-email screen
        alt Send succeeds
            CC->>EP: Verification message (address only · no workspace detail)
            EP-->>CC: Sent
            CC->>DB: Attempt recorded (verification · outcome · time)
            UI-->>V: Check your email · resend available
        else Send fails after commit
            CC->>DB: Attempt recorded (not sent · failure reason)
            UI-->>V: Could not send · account stays unverified · resend offered
        end
        V->>UI: Open verification link
        UI->>CC: Confirm token (public)
        CC->>DB: Consume token · set email_status to verified
        CC-->>UI: Verified · no session issued
        UI-->>V: Result page · you can now sign in
    end
```

**Sign-in admission gate (password path).** Password verification is unchanged; what changes is what a successful password buys. An unverified platform account is refused with an actionable, distinct outcome — the caller proved knowledge of the password, so the refusal may explain itself, but it still confers no session and no workspace capability. A wrong password stays generic, so the gate never widens the authentication oracle. Federated accounts never reach the gate.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Web UI Sign-in
    participant CC as Control Center
    participant DB as Database (CC only)

    U->>UI: Email + password
    UI->>CC: Sign-in
    CC->>DB: Resolve account · verify password
    alt Password invalid
        CC-->>UI: Generic auth failure · no verification detail
    else Federated account
        CC-->>UI: Provider-managed · Parthenon issues nothing
    else Platform account · verified
        CC-->>UI: Session · workspace capabilities
    else Platform account · unverified
        CC-->>UI: email_not_verified · actionable · resend affordance
        UI-->>U: Cannot sign in yet · how to verify · resend
        U->>UI: Resend verification
        UI->>CC: Public resend (throttled · neutral)
        CC-->>UI: Same neutral response · no second account
    end
```

**Resend path.** Reachable from the check-email screen and from the sign-in refusal, it is public and throttled, answers neutrally regardless of account state, supersedes any older token and issues no session. Verification stays bound to the address supplied at registration: repeated requests never create a second account or workspace and never invalidate the existing one. A link that was already used, superseded or expired is refused with a clear route to request another; re-opening a used link reports "already verified" with no further effect.

**Reset and change-notice delivery.** These arrive before any authentication and belong to platform accounts that may span several workspaces, so the mail path resolves the integration and never a tenant. Unavailability can only be stated as a deployment-level fact, because the confirmation must stay identical for matching and non-matching addresses. Reset **does not bypass the gate**: completing a reset on an unverified account leaves sign-in blocked, and the completion surface says so and offers verification/resend.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Web UI Sign-in
    participant CC as Control Center
    participant DB as Database (CC only)
    participant EP as Email Provider

    U->>UI: Request reset for an address
    UI->>CC: Public reset request (throttled)
    CC->>CC: Resolve platform account · no tenant context
    CC->>DB: Store reset request (digest · single use · short TTL)
    alt Integration working
        CC->>EP: Reset mail through platform integration
        EP-->>CC: Sent
    else Not configured or failing
        CC->>CC: No send · deployment-level unavailability stands
    end
    CC->>DB: Attempt recorded (password reset · outcome · reason)
    CC-->>UI: Identical confirmation for every address
    U->>UI: Redeem link with a new password
    UI->>CC: Redeem (predecessor flow unchanged)
    CC->>DB: Consume · replace credential · end all sessions
    CC->>EP: Password-changed notice (same mail path)
    CC->>DB: Attempt recorded (password changed)
    CC-->>UI: Done · no auto sign-in
    Note over CC,UI: Admission gate still applies — unverified stays blocked
    UI-->>U: Reset complete · verify email to sign in · resend offered
```

**Test send and availability transitions.** Every attempt — `registration_verification`, `password_reset`, `password_changed` or `test_send` — is recorded once on the Platform Email Delivery Record. Availability moves to **working** only on a successful attempt and to **failing** on a failure (with the reason and time); **not configured** and **configured-not-verified** carry no claim of health. Disabling or removing returns the integration to **not configured** without touching tenant channels, which also closes self-serve registration until email is restored.

**Grandfathering.** Accounts that exist when verification ships are recorded as **verified** at migration, so the gate never retroactively blocks anyone; no advisory banner model survives, and there is no "unverified but usable" state to reason about.

**Cross-cutting consequence:** no consumer may pre-assert success. Every user-facing claim of "sent" or "verified" must be backed by a recorded attempt or an actual verification; the availability fact shown to visitors is the same object shown to the operator — one source, two surfaces — and the gate opens only when that fact says email can send.

## 5. Master Arch Update Instructions

- **`docs/master/architecture/system-overview.md`**
  - Add a section **"Platform Email Integration"** (place it beside the Authentication Pipeline / Multi-Tenancy cross-cutting material): one platform-scoped sender configured in platform settings as its own entity (not a `platform_settings` row), independent of the tenancy switch; two email scopes (tenant notification channels unchanged; platform lifecycle mail not tenant-owned); the four-state **derived** availability model and honest degradation; the `PlatformEmailDelivery` record. Include one ≤15-node Mermaid `flowchart` showing platform mail leaving Control Center without tenant resolution, and link to the new module page.
  - In the **Authentication Pipeline**, insert the **sign-in admission gate**: password verification is followed by a verification-status admission check for platform-issued accounts, refusal is a distinct `email_not_verified` outcome with a resend affordance, no session is issued, and federated sign-in is unaffected. State that registration mints no session at all.
  - Update the **Secret Protection at Rest** bullet list: the guarantee now also covers a **platform-scoped, tenant-agnostic** credential family bound to the integration record and registered in `backend/app/core/secret_registry.py`; envelopes may be bound to platform scope (no tenant, no tenant parent), Control Center remains the sole crypto holder and decrypts only at send time, and agents hold no key.
  - Update the **Multi-Tenancy** paragraph: self-serve registration is offered only when platform email can send and creates an **unverified, unusable-until-verified** account; platform lifecycle mail precedes tenant context and never resolves a tenant.
  - Update the **Key Responsibilities → Control Center** bullet: add ownership of the platform email integration, its platform-scoped credential, the platform mail path, the `PlatformEmailDelivery` record, and the two admission gates (registration availability and sign-in verification).
  - Do **not** change the service-segregation invariants or the "agents never receive sensitive data" property — state explicitly that no new service, endpoint or trust path is added.

- **`docs/master/architecture/security/secret-protection.md`**
  - Add the platform email integration credential to the **Two Credential Classes → Reversibly protected** examples.
  - In **Envelope and Binding Guarantees**, record that an envelope's scope may be **platform** rather than tenant, bound to the platform settings record; a database copy alone still reveals nothing.
  - Extend the disclosure rule paragraph: the integration is reported only as configured / not-configured, omitting it on save preserves it, and a replacement is never echoed — including in audit and monitoring records.

- **`docs/master/architecture/modules/multi-tenancy.md`**
  - Extend the invariants list: platform lifecycle mail is **platform-scoped and never tenant-resolved**; the platform email integration is a first-class platform entity configured in platform settings (not a `platform_settings` row, not a tenant setting) and works identically with `multi_tenancy_enabled` on or off; no tenant channel, recipient group or tenant delivery log is consulted.
  - Replace the registration description: self-serve registration is **gated on platform email availability** (refused before any write when it cannot send), creates the account, workspace and root membership in one commit, issues **no session**, and leaves the account **unverified and unusable until verification** — remove any statement that unverified access is granted or that the workspace is instantly usable. Note that pre-existing accounts are grandfathered verified.

- **`docs/master/architecture/modules/identity.md`**
  - Rewrite the **owner platform account** paragraph: verification is a **hard gate**. Registration returns a verification-required result with no token and no session; the sign-in pipeline runs an admission check after password verification and refuses unverified accounts with `email_not_verified` plus resend; confirmation sets the account's email status to verified and returns no session; password reset never bypasses the gate.
  - Delete the advisory model wherever it appears: no "unverified accounts can still sign in / use the workspace", no account-settings unverified banner, no "email is optional for sign-in" claim. Email remains optional only in the sense that **federated** accounts are not gated.
  - Replace the predecessor's delivery assumption wherever it appears: credential mail is carried by the platform email integration, **not** by a designated root-tenant channel and **not** by any tenant channel or recipient group; keep the predecessor's reset/change/session-invalidation mechanics described as-is and visibly separate.
  - Note that federated users receive no platform verification or credential mail and are told their credentials and address belong to their provider.

- **`docs/master/architecture/modules/control-center/architecture.md`**
  - Add the **Platform Email Integration**, **Platform Mail Dispatch**, **Platform Email Delivery Record**, **Registration Availability Gate** and **Sign-in Admission Gate** rows to the component-responsibility table, marked Control-Center-only and platform-scoped.
  - Add a short note that provider implementations are reused unchanged, that no channel row or recipient group is required for platform mail, and that registration/sign-in outcomes are refusal-or-verification-required rather than session-bearing.

- **Create `docs/master/architecture/modules/platform-email.md`** (new module page, following the folder's existing naming) — holds the authoritative diagrams for this capability: platform sender and consumers (`flowchart`), registration with its availability gate and no-session outcome (`flowchart` + `sequenceDiagram`), the sign-in admission gate (`sequenceDiagram`), resend (`flowchart` inline with the check-email/sign-in-refusal surfaces), reset/password-changed delivery including non-bypass (`sequenceDiagram`), and the four-state availability model. Max 15 nodes per diagram, service/component level only.

- **`docs/master/architecture/README.md`**
  - Add a row to the Platform Modules table: `modules/platform-email.md` — platform-scoped sender, credential protection, availability states, delivery record, registration and sign-in admission gates.
  - Extend the descriptions of the Multi-Tenancy and Identity rows to mention platform email, gated self-serve registration and the email-verification sign-in gate.

- **Do not modify** `modules/agent-runtime/architecture.md` or `modules/communication-hub/architecture.md` — no new trust path, endpoint or credential surface is added there.
