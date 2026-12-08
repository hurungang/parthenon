# Certificate Management Architecture

```mermaid
flowchart LR
    CA[Control Center Certificate Authority]
    AR[Agent Runtime Instance]
    CH[Communication Hub Service]
    CC[Control Center Internal APIs]
    AUD[Security Audit Evidence]

    CA -->|Agent-instance certificate| AR
    CA -->|Service certificate| CH
    AR -->|Agent metadata only| CC
    AR -.->|Blocked from service-only internal scopes| CC
    CH -->|Service-scoped internal access| CC
    CC -->|Blocked-call evidence| AUD
```

```mermaid
flowchart TB
    CERT[Certificate Type Gate]
    ARP[Agent-instance profile]
    CHP[Service profile]
    TOK[Sensitive identity data path]
    DENY[Default deny outside allowed profile]

    CERT --> ARP
    CERT --> CHP
    CHP --> TOK
    ARP --> DENY
```

Certificate material follows the same custody rule as every other credential: the certificate authority lives in Control Center, and each service holds only its own issued certificate and key — no stored secret, whether one-way hashed or reversibly protected, is ever handed to Agent Runtime or Communication Hub. Certificate-based identity is therefore separate from the [two credential classes](../security/secret-protection.md#two-credential-classes) used for outbound calls.

## Sandboxed Scripts

Sandboxed scripts (Software 3.0) introduce **no new certificates**. Script executions run inside Agent Runtime under the executing agent's existing agent-instance certificate and mTLS channel; the script's only egress is the injected session-bound tool client, so every script-originated call reuses the same certificate-authenticated path. Scripts never hold, receive, or reference certificates or tokens.
