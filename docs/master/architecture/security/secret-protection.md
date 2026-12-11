# Secret Protection & Key Custody

## Overview

Parthenon stores two kinds of credential, and they are governed differently. Values that never need to be replayed are **one-way hashed** and cannot be recovered by anyone, including the platform. Values a component must present to an external system are **reversibly protected** — encrypted as tenant- and record-bound envelopes whose root key lives outside the database.

**Control Center is the only component that may read a tenant secret.** It unwraps the calling tenant's data key, decrypts for one outbound request, and injects the result. Agent Runtime and Communication Hub never receive a key, a key fragment, a data key, or a decrypted secret; they carry identifiers and opaque short-lived material only. This is the same rule as "agents never receive sensitive data", extended explicitly to key material.

## Two Credential Classes

| Class | Examples | Recovery | Storage |
|---|---|---|---|
| **One-way hashed** | API keys, invitation tokens, passwords, super-admin credentials | Impossible by design; verification is a hash comparison | Hash only; clear-text shown once and never persisted |
| **Reversibly protected** | Provider API keys, MCP OAuth client secrets and session credentials, identity-provider client secrets, identity tokens, decision-vendor keys, notification channel properties, the platform email integration credential | Only by Control Center, only for one call | Tenant- and record-bound envelope (the platform email credential binds to **platform** scope); wrapped data key |

Every secret-bearing API response converges on the same disclosure rule: non-secret parameters plus a configured / not-configured indicator. A newly supplied or rotated secret is never echoed, and saving a form without re-entering a secret never blanks the stored value. The rule is **scope-agnostic and audience-agnostic**: notification channel credentials, MCP session and OAuth secrets, decision-provider and identity-provider secrets, agent-client secrets and agent API keys are never returned to any client — including a Control Center Assistant turn. One-time material is delivered only by the existing UI reveal, and the assistant states that before the write rather than after; omission on update preserves the stored value, and rotation is UI-only. The same holds for the platform-scoped platform email credential: configured / not-configured only, preserved on a save that omits it, never echoed on replacement — in logs, traces, exports, audit entries and monitoring records as much as in responses.

## Envelope and Binding Guarantees

An envelope records its format version, owning scope, and key generation, and its authenticated binding names the tenant, the location (field or purpose), and the record. A value copied into another tenant, another field, or another row therefore fails verification **before** any use — ciphertext cannot be replayed, and there is no fallback to a different tenant's key. An envelope's scope may also be **platform** rather than tenant: it is then bound to the platform settings record that owns it (the platform email integration), has no tenant and no tenant parent, and a database copy alone still reveals nothing — Control Center remains the sole crypto holder and decrypts it only at send time.

```mermaid
flowchart LR
    REQ["Call-time need<br/>one outbound request"] --> MP["Control Center consumer<br/>MCP proxy · model · token · channel"]
    MP --> KS["Key and envelope service"]
    SEC[("Secret-bearing value<br/>envelope")] --> KS
    TKS[("Tenant key store<br/>wrapped data key")] --> KS
    KS --> CHK{"Binding matches<br/>tenant · location · record?"}
    CHK -->|"mismatch"| FAIL["Fail closed<br/>protected-data failure · security event"]
    CHK -->|"match"| PLAIN["Decrypted in memory<br/>for this call only"]
    PLAIN --> TGT["External system<br/>MCP · model · IdP · channel"]
```

Reads during rotation continue against whichever generation an envelope carries, and legacy-format values remain readable and are upgraded on read/write — a mixed estate is a normal state, never an error.

## Key Lifecycle

The root key is operator custody, not a cloud key service. Provisioning is an operator action; validation, rotation and destruction are platform-governed.

```mermaid
stateDiagram-v2
    [*] --> Provisioned: root key installed by the operator
    Provisioned --> Validated: startup validation passes
    Provisioned --> Refused: absent · placeholder · weak
    Validated --> Active: serving traffic
    Active --> Rotating: rotation invoked
    Rotating --> Active: generations reconciled · resumable
    Active --> Destroyed: key withdrawn
    Refused --> [*]
    Destroyed --> [*]
```

- **Provision** — the operator supplies the root key plus a key-generation identifier; it is never written to the database.
- **Validate** — at startup the key must be present, not a known placeholder, and of sufficient strength.
- **Rotate** — two independent operations: re-wrapping tenant data keys (no data movement, no downtime) and re-encrypting one tenant's envelopes in resumable batches. Both are safe to interrupt and resume and never block traffic.
- **Destroy** — withdrawing the key makes every protected value unreadable. This is deliberate: the platform cannot recover what it cannot decrypt.

## Refusal at Startup and Failure Boundaries

- **Unsafe key at boot** — a missing, placeholder, or weak root key is a hard refusal to start in production with an actionable message, and an explicit warning elsewhere. There is no degraded mode, and secrets are never served unprotected to compensate.
- **Unwrap failure** — the operation fails with an attributable error that names the tenant; no fallback path is taken.
- **Binding mismatch** — reported as a protected-data failure and recorded as a security event, not retried against another tenant's key.
- **Corrupted or truncated ciphertext** — decryption fails closed and the record is reported as unreadable rather than silently rewritten.
- **Never acceptable** — silent fallback to plaintext storage; use of another tenant's key; any secret, key, or key fragment in a log, error, trace, audit record, or export; a blanked credential after a form save.

## Audit Evidence

A **protection audit** enumerates every secret-bearing location and classifies each value as protected, legacy-format, or plaintext-suspect, and it scans address fields for embedded credentials. It emits counts and locations only — never a value — from the read-only System Config surface and on a scheduled check. That classification is the repeatable evidence that no plaintext and no legacy format remains after adoption or rotation. Key lifecycle events (validation, rotation, refusal) are audited with tenant attribution and OpenTelemetry traces, consistent with every other governance event.

See [System Overview](../system-overview.md#secret-protection-at-rest), [Control Center Architecture](../modules/control-center/architecture.md), and [API Key Security](api-key-security.md) for the one-way hashed class.
