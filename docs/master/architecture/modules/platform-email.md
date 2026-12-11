# Platform Email Integration

Email has **two scopes that never mix**. A tenant notification channel is tenant-owned and resolved from the workspace in which an action happens. The **platform email integration** is the platform's own sender for the account-lifecycle messages that are produced *before any workspace exists* — registration verification, password reset, the password-changed notice, and an operator test send. It is a singleton entity in platform settings (not a settings key), independent of the tenancy switch, and it never resolves a tenant, a tenant setting, a tenant credential, a tenant channel, a recipient group or the tenant delivery log.

Two consequences shape the design. Availability is **derived**, never asserted, so the state an operator sees cannot lie; and availability is an **admission input**, not just a label, because a platform-issued account cannot be used until its address is verified.

## One Sender, One Mail Path

```mermaid
flowchart TB
    OP["Platform admin"]
    VIS["Visitor · account holder"]

    subgraph CC["Control Center — sole DB gateway · sole crypto holder"]
        EI["Platform Email Integration<br/>singleton · provider family · sender identity<br/>platform-scoped credential"]
        TEST["Test send<br/>operator-chosen recipient"]
        SEND["Platform mail dispatch<br/>no tenant resolution"]
        VT["Verification token service<br/>digest at rest · single use · expiring<br/>throttled resend"]
        AVAIL["Availability resolver<br/>derived from recorded attempts"]
        REC[("Platform email delivery record<br/>consumer · recipient · outcome · reason")]
        RAG["Registration availability gate"]
        ADM["Sign-in admission gate"]
    end

    EP["Email provider<br/>SMTP · SendGrid · Resend<br/>outbound only"]

    OP -->|"configure · enable · remove"| EI
    OP -->|"test send"| TEST
    EI -->|"credential, decrypted at send time only"| SEND
    TEST --> SEND
    SEND -->|"one outbound message"| EP
    VIS -->|"register · verify · resend"| VT
    VT --> SEND
    SEND --> REC
    TEST --> REC
    REC --> AVAIL
    EI --> AVAIL
    AVAIL -->|"opens or closes registration"| RAG
    AVAIL -->|"honest state"| OP
    RAG -->|"refuse before any write"| VIS
    ADM -->|"refuse unverified · offer resend"| VIS
```

| Component | Responsibility |
|---|---|
| **Platform Email Integration** | The single authoritative platform sender: provider family, sender identity, non-secret settings, the operator's `enabled` switch, and the facts of the last real send (last success, last failure, last test time, failure reason). |
| **Platform-scoped credential envelope** | The relay password or API key, protected to the same standard as tenant credentials but bound to **platform** scope and to the integration record, registered in the secret registry. Decrypted only inside Control Center at send time; every surface reports configured / not-configured only. |
| **Platform mail dispatch** | The one outbound path for platform lifecycle mail. Selects the reused provider implementation, decrypts the credential for that single call, sends, and reports the true outcome. Needs no tenant, channel row or recipient group. |
| **Test send** | Operator-initiated message to an address of the operator's choosing; updates the last-test fact and is recorded as an attempt like any other. |
| **Verification token service** | Issues, stores and consumes verification tokens bound to one account and the address registered at the time: digest at rest, single use, expiring, superseded by a newer request. Also serves the public resend capability — throttled per account, neutral response, never creating a second account or invalidating the existing one. |
| **Availability resolver** | Computes the four states from configuration plus recorded outcomes — there is no stored status field to drift — and serves one deployment-level fact to platform settings, both admission gates and every visitor-facing email-dependent step. |
| **Registration availability gate** | Decides whether self-serve registration is offered at all, and refuses every visitor identically when it is not. |
| **Sign-in admission gate** | Runs after successful password verification for platform-issued accounts only: verified accounts proceed to a session, unverified accounts are refused with the distinct `email_not_verified` outcome and a resend affordance. Federated accounts bypass it. |
| **Platform email delivery record** | One immutable record per attempt — consumer, recipient, outcome, time, failure reason — readable by platform admins and support. Never carries a credential, body, link or token. |

**Consumer set is closed:** registration verification, password reset, password-changed notice and test send. The two password consumers are owned by the account credential lifecycle; this capability owns the carriage contract only, and both of them run before or without tenant context.

## Four-State Availability

```mermaid
stateDiagram-v2
    [*] --> NotConfigured
    NotConfigured --> ConfiguredNotVerified: settings saved
    ConfiguredNotVerified --> Working: an attempt succeeds
    ConfiguredNotVerified --> Failing: an attempt fails
    Working --> Failing: an attempt fails
    Failing --> Working: an attempt succeeds
    ConfiguredNotVerified --> NotConfigured: disabled or removed
    Working --> NotConfigured: disabled or removed
    Failing --> NotConfigured: disabled or removed
```

- **Not configured** and **configured-not-verified** carry no claim of health; only a successful attempt can produce **working**, and **failing** carries its recorded reason and time.
- The same derived fact opens or closes self-serve registration, so the operator's view and the visitor's view can never disagree.
- Unavailability degrades only the email-dependent steps, is reported identically for every visitor, and never becomes a success message. There is no per-address behaviour that could turn into an existence oracle.

## Registration: Gate, One Commit, No Session

```mermaid
flowchart TD
    V["Visitor opens sign-up"]
    AV{"Integration configured + enabled<br/>and not known-failing?"}
    NO["Refused · one message for every visitor<br/>nothing written"]
    W["One commit: account unverified<br/>+ workspace + root membership"]
    TOK["Verification request opened<br/>digest only · single use · expiring"]
    S{"Post-commit send<br/>succeeds?"}
    SENT["Check-email screen<br/>verification sent honestly"]
    FAIL["Check-email screen<br/>could not send · account stays unverified"]
    RES["Public resend · throttled · neutral<br/>no second account"]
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
    participant UI as Web UI sign-up
    participant CC as Control Center
    participant DB as Platform DB (CC only)
    participant EP as Email provider

    V->>UI: open sign-up
    UI->>CC: availability probe (public · identical for everyone)
    alt not configured · disabled · known failing
        CC-->>UI: unavailable
        UI-->>V: honest message · form unavailable · nothing written
    else available
        V->>UI: email + password + workspace address
        UI->>CC: register
        CC->>DB: one commit — account (unverified) + workspace + root membership
        CC->>DB: open verification request (digest · single use · expiring)
        CC-->>UI: verification required · no token · no session
        UI-->>V: check-email screen
        alt send succeeds
            CC->>EP: verification message
            EP-->>CC: sent
            CC->>DB: attempt recorded (outcome · time)
        else send fails after commit
            CC->>DB: attempt recorded (not sent · reason)
            UI-->>V: could not send · account stays unverified · resend offered
        end
        V->>UI: open verification link
        UI->>CC: confirm token (public)
        CC->>DB: consume token · set address verified
        CC-->>UI: verified · no session issued
        UI-->>V: you can now sign in
    end
```

The gate is evaluated **before anything is written**, and the send is attempted only after the commit. Email failing *after* the commit changes the message and the resend path only — never the account's existence, and never into a false success or a session. Accounts that existed before verification shipped are grandfathered as verified.

## Sign-In Admission Gate

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Web UI sign-in
    participant CC as Control Center
    participant DB as Platform DB (CC only)

    U->>UI: email + password
    UI->>CC: sign-in
    CC->>DB: resolve account · verify password
    alt password invalid
        CC-->>UI: generic auth failure · no verification detail
    else federated account
        CC-->>UI: provider-managed · nothing issued here
    else platform account · verified
        CC-->>UI: tenant-bound session, or chooser + selection credential
    else platform account · unverified
        CC-->>UI: email_not_verified · actionable · resend affordance
        U->>UI: resend verification
        UI->>CC: public resend (throttled · neutral)
        CC-->>UI: same neutral response · no second account
    end
```

An unverified account proved knowledge of the password, so the refusal may explain itself — but it grants no session and no workspace capability. A wrong password stays generic, so the gate widens no authentication oracle. Verification is bound to the address supplied at registration, and the workspace carried by a verification request is optional: pre-existing requests resolve it from the account at confirmation, so a link always lands on the right workspace sign-in.

## Resend From the Check-Email and Refusal Surfaces

```mermaid
flowchart LR
    CS["Check-email screen"]
    SR["Sign-in refusal<br/>email_not_verified"]
    RS["Public resend<br/>throttled per account · neutral answer"]
    SUP["Older token superseded<br/>no second account"]
    LK["Link already used · superseded · expired"]
    BACK["Clear route to request another link"]

    CS --> RS
    SR --> RS
    RS --> SUP
    RS -->|"link opened later"| LK
    LK --> BACK
```

Resend is public and answers neutrally regardless of account state; repeated requests never create a second account or workspace and never invalidate the existing one. Re-opening a used link reports "already verified" with no further effect.

## Password Reset and Changed Notice — the Gate Still Applies

Password-lifecycle mail arrives before any authentication and belongs to accounts that may span several workspaces, so it travels the platform path and **never a tenant channel**. The reset mechanics themselves — request, token, password rules, session invalidation — belong to the account credential lifecycle; this capability carries the mail and records the attempt.

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Web UI sign-in
    participant CC as Control Center
    participant DB as Platform DB (CC only)
    participant EP as Email provider

    U->>UI: request reset for an address
    UI->>CC: public reset request (throttled)
    CC->>CC: resolve platform account · no tenant context
    CC->>DB: store reset request (digest · single use · short TTL)
    alt integration working
        CC->>EP: reset mail
        EP-->>CC: sent
    else not configured or failing
        CC->>CC: no send · deployment-level unavailability stands
    end
    CC->>DB: attempt recorded (password reset · outcome · reason)
    CC-->>UI: identical confirmation for every address
    U->>UI: redeem link with a new password
    UI->>CC: redeem
    CC->>DB: consume · replace credential · end all sessions
    CC->>EP: password-changed notice (same path)
    CC->>DB: attempt recorded (password changed)
    CC-->>UI: done · no auto sign-in
    Note over CC,UI: admission gate still applies — unverified stays blocked
    UI-->>U: reset complete · verify email to sign in · resend offered
```

Completing a reset on an unverified account does **not** bypass the gate: sign-in stays blocked, and the completion surface says so with a resend affordance. The confirmation stays identical for matching and non-matching addresses, so unavailability is stated only as a deployment-level fact.

## Boundaries

- **Control Center only** — the integration, its credential, the mail path and the delivery record live in Control Center. Agent Runtime and Communication Hub gain no endpoint, no credential, no key material and no trust path.
- **Credential discretion** — configured / not-configured only; a save that omits the credential preserves it; a replacement is never echoed; the mail path records attempts without content.
- **Tenant plane untouched** — platform email is not a channel, does not appear in tenant channel lists, is not routed by a tenant and writes no tenant delivery-log entry.
- **No pre-asserted success** — every user-facing "sent" or "verified" claim is backed by a recorded attempt or an actual verification.

See [System Overview](../system-overview.md#platform-email-integration), [Identity](identity.md#tier-4-platform-account-sign-in--lifecycle), [Multi-Tenancy](multi-tenancy.md), [Control Center](control-center/architecture.md) and [Secret Protection & Key Custody](../security/secret-protection.md).
