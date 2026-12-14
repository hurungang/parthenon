# Architecture: Encrypt Tenant Secrets

Every credential-bearing location is protected by **AES-256-GCM envelope encryption** whose root key lives outside the database. Control Center — already the sole database owner — becomes the sole crypto holder; Agent Runtime and Communication Hub never see a key and never decrypt. Passwords stay one-way hashed and are untouched by this design.

## Changed Components

| Component | Change | Boundary note |
|---|---|---|
| **Control Center — Credential Vault** | Single global key → tenant-aware envelope service: unwrap a per-tenant data key with the external KEK, encrypt/decrypt with AAD bound to the owning tenant, location, and record, and stamp an envelope (format version · tenant · key generation) on every value. Legacy values are still readable and are upgraded on read/write. | Becomes the **only** component that holds key material or performs crypto. |
| **Control Center — credential vault interface** | Same interface and call shape, so every existing consumer keeps working: MCP proxy, tool sync, OAuth refresh, model binding, config and identity services, token refresh, permission resolution, notifications, certificate authority, and API routers. Tenant scope is supplied from the resolved request or signed internal tenant context instead of being absent. | Callers can no longer encrypt or decrypt outside a tenant scope. |
| **MCP Hub OAuth configuration** | MCP server OAuth settings and MCP session authorisation metadata become secret-bearing: a confidential client secret is stored only as an envelope, never beside the endpoint URL and client identifier in clear text. Session credential blobs and tool-sync paths move to the new envelope format. | Removes the last plaintext OAuth secret in the MCP hub. |
| **Model Provider configuration** | Provider API keys become tenant-bound envelopes; a provider base address is rejected or stripped when it carries embedded credentials. | Base-address sanitisation prevents an unprotected duplicate secret. |
| **Decision Model Provider configuration** | Decision provider API keys become tenant-bound envelopes; vendor base address sanitised the same way. | Decryption stays inside the CC decision pre-call path. |
| **Identity Provider configuration** | Provider client secrets become tenant-bound envelopes; the configuration response stops returning the stored payload and exposes only a configured indicator. Registry and token-refresh reads decrypt through the vault as today. | OIDC provider registry keeps hot-reload behaviour; it now resolves keys per tenant. |
| **Agent identity token storage/refresh** | Access, refresh, and secondary refresh-token copies become tenant-bound envelopes; refresh writes a fresh envelope in place and clears the re-auth flags exactly as today. | Tokens remain CC-resolved; no token value is ever returned to a client, an agent prompt, or a log. |
| **Notification channel properties** | Channel property values become tenant-bound envelopes; delivery-time decryption stays inside the dispatcher. | Channel credentials never leave CC. |
| **API response layer** | Every secret-bearing response converges on the existing configured / not-configured indicator pattern; MCP server and session OAuth configuration is returned as non-secret parameters plus a configured indicator. A newly supplied or rotated secret is never echoed. | One disclosure rule across every credential surface. |
| **Control Center startup validation** | Boot now validates the external key: absent, placeholder, or weak in production is refused with an actionable message; non-production warns explicitly. | Replaces the current length-only check on a published default. |
| **Agent Runtime** | **No functional change.** Receives no key, no key fragment, no data key, and performs no decryption. Continues to receive only short-lived resolved material and identifiers from Control Center. | Top-priority rule preserved by construction. |
| **Communication Hub** | **No functional change.** Relays calls and transports results. It never decrypts, never signs, and never receives, holds, or persists a key, a key fragment, a data key, or a stored secret envelope. Where today's design has it forward a short-lived resolved per-call token, that material stays opaque and is never read back. | Top-priority rule preserved by construction. |

## New Components

Four capabilities are added inside Control Center. No new service or external dependency is introduced; the key store is Control Center data in the existing database.

- **Key & Envelope Service** — loads the operator-held KEK at startup (with a companion key identifier selecting the active generation), unwraps the calling tenant's data key, and performs all encrypt/decrypt with AAD. It owns the envelope contract: format version, tenant, key generation, and the AAD binding.
- **Tenant Key Store** — per-tenant wrapped data keys with lifecycle state and generation, plus a platform scope for rows that carry no tenant assignment (pre-adoption and tenancy-off data). Only **wrapped** keys are ever persisted; the KEK itself never enters the database.
- **Rotation & Backfill** — two independent operations: KEK rotation re-wraps tenant data keys without touching data (fast, no downtime), and tenant-scoped data-key rotation re-encrypts that tenant's envelopes in resumable batches. Also performs opportunistic legacy-format upgrade on read/write, so a mixed estate never errors.
- **Protection Audit / Verification** — enumerates every secret-bearing location and classifies each value as protected, legacy-format, or plaintext-suspect, emitting counts and locations only. It produces the repeatable evidence that no plaintext and no legacy format remains, and scans address fields for embedded credentials.

```mermaid
flowchart TB
    KEK["External key source<br/>operator-held KEK · never in the database"]

    subgraph CC["Control Center — sole database owner · sole crypto holder"]
        KS["Key & Envelope Service<br/>unwrap · encrypt · decrypt · AAD"]
        TKS[("Tenant Key Store<br/>wrapped data key per tenant")]
        ROT["Rotation & Backfill<br/>key re-wrap · tenant re-encrypt"]
        AUD["Protection Audit<br/>protected / legacy / suspect"]
        CON["Call-time consumers<br/>MCP proxy · model · tokens · channels"]
        API["API response layer<br/>configured indicators only"]
    end

    SEC[("Secret-bearing tables<br/>envelopes only")]
    AR["Agent Runtime<br/>no keys · no decryption"]
    CH["Communication Hub<br/>no keys · no decryption"]
    TGT["External systems<br/>MCP server · model · IdP · channel"]

    KEK -->|"startup validation + load"| KS
    KS <-->|"wrap / unwrap data key"| TKS
    ROT -->|"re-wrap · re-encrypt"| KS
    AUD -->|"classify in place"| SEC
    KS <-->|"envelope read / write"| SEC
    SEC -->|"configured indicator only"| API
    CON -->|"decrypt at call time"| KS
    CON -->|"resolved credential, single call"| TGT
    AR -->|"tool call, no credential"| CH
    CH -->|"forwards signed tenant context"| CON
```

## Integration Points

- **Startup key validation (new).** Control Center validates the external key before serving traffic: missing, known placeholder, or insufficient strength is a hard refusal in production and an explicit warning elsewhere. A keystore/KEK load failure is a startup failure, not a degraded mode.
- **Vault interface consumers (unchanged shape).** Every existing vault consumer keeps its call site and contract; what changes is that scope is mandatory and resolves from the request or the signed internal tenant context. No new external service is required.
- **Tenant creation and data adoption (changed).** When a tenant is created and legacy rows are adopted, adopted secrets are re-protected for the adopting tenant — the rows receive the new tenant's key generation and AAD binding, so adopted integrations keep working and become tenant-bound. Ciphertext never simply carries an old tenant's binding forward.
- **Rotation triggering (new).** Operator-invoked: platform-wide key rotation (re-wrap data keys, no data movement) and per-tenant data-key re-encryption (batched, resumable, progress observable). Both are safe to interrupt and resume, and neither blocks normal traffic.
- **Audit triggering (new).** On demand from the existing System Config surface (read-only status, no new screen) and by scheduled check; output is counts and locations only — never a value.
- **No key material in the database, no new external service.** What persists is a wrapped per-tenant data key and envelope metadata; a database copy or backup without the external key yields nothing decryptable. The key source is operator custody, not a cloud key service.

## Data Flow Changes

### Writing a secret

Plaintext exists only inside the request and the encryption call. The record identifier is known before encryption so it can be bound into the AAD; the stored envelope cannot be replayed into another tenant, field, or record.

```mermaid
sequenceDiagram
    participant AD as Tenant admin
    participant API as CC API
    participant DOM as Configuration service
    participant KS as Key & Envelope Service
    participant DB as Secret-bearing table

    AD->>API: save provider API key (plaintext in request, TLS in transit)
    API->>DOM: validate and normalise
    DOM->>KS: protect for (tenant, location, record)
    KS->>DB: read tenant data-key envelope
    DB-->>KS: wrapped data key
    KS->>KS: unwrap with KEK, encrypt with AAD binding
    Note over KS: plaintext in memory for this call only
    KS-->>DOM: envelope (format version · tenant · key generation · AAD)
    DOM->>DB: persist envelope
    API-->>AD: configured status only
    Note over AD,API: value never echoed, never logged, never in an audit record
```

### Reading a secret at call time

Decryption happens in Control Center only, for one outbound call. The credential is injected into the outbound request and never crosses to Agent Runtime or leaves through Communication Hub.

```mermaid
sequenceDiagram
    participant AR as Agent Runtime
    participant CH as Communication Hub
    participant MP as CC MCP proxy
    participant KS as Key & Envelope Service
    participant DB as Secret-bearing table
    participant XT as External MCP server

    AR->>CH: tool call request (no credential)
    CH->>MP: forwards signed tenant context, internal call
    MP->>DB: read session credential envelope
    DB-->>MP: envelope
    MP->>KS: decrypt for (tenant, location, record)
    KS-->>MP: plaintext credential
    Note over KS,MP: AAD mismatch (other tenant, field, or record) fails here
    MP->>XT: outbound call, credential injected
    XT-->>MP: tool result
    MP-->>CH: tool result only
    CH-->>AR: tool result only
    Note over MP,XT: plaintext lifetime = one outbound request
```

## Failure Modes & Boundaries

- **Unwrap failure** (KEK unavailable, wrong generation, corrupt key envelope): the operation fails closed with an attributable error, the tenant is named, and no fallback path is taken.
- **Wrong tenant key / cross-tenant or cross-record ciphertext:** AAD verification fails before any use; the attempt is recorded as a security event, surfaced as a protected-data failure, not a transient error, and never retried against another tenant's key.
- **Corrupted or truncated ciphertext:** decryption fails closed; the affected record is reported by the audit as unreadable rather than silently rewritten.
- **Missing external key at startup:** production refuses to boot with an actionable message; non-production starts with an explicit warning. Secrets are never served in an unprotected form to compensate.
- **Rotation in progress:** reads during re-encryption continue against whichever generation the envelope carries; interrupted rotation is resumable and never leaves a value that belongs to no generation.
- **Legacy-format rows:** readable through the current key and upgraded on read/write; a mixed estate is a normal, non-erroring state.
- **Must not happen — always:** silent fallback to plaintext storage; fallback to a different tenant's key; any log, error message, audit record, trace, or export containing a secret, a key, or a key fragment; a blanked credential when a configuration form is saved without re-entering it.

## Master Arch Update Instructions

When this ships, update `docs/master/architecture/` as follows:

- **[system-overview.md](../../master/architecture/system-overview.md)** — add a cross-cutting "Secret Protection at Rest" property under *Service Segregation Invariants*: Control Center is the sole crypto holder, the root key is outside the database, values are tenant- and record-bound, rotation is routine, and startup refuses an unsafe key. Add one ≤15-node diagram showing external key → CC key service → per-tenant wrapped keys → secret-bearing tables → decryption at call time, with Agent Runtime and Communication Hub drawn as non-key-holding consumers. Extend the existing "agents never receive sensitive data" invariant to name key material and data keys explicitly.
- **`security/` (new page)** — add **Secret Protection & Key Custody**: who may read a tenant secret (Control Center only), envelope and AAD binding guarantees, key lifecycle (provision → validate → rotate → destroy), refusal-at-startup behaviour, destruction semantics (loss of the key is unrecoverable by design), and the audit evidence model. Link it from [README.md](../../master/architecture/README.md) next to *API Key Security*, and state the two credential classes there: one-way hashed (API keys, invitation tokens, passwords) versus reversibly protected secrets.
- **[modules/control-center/architecture.md](../../master/architecture/modules/control-center/architecture.md)** — add Key & Envelope Service, Tenant Key Store, Rotation & Backfill, and Protection Audit to *Core Services at a Glance* and to the core-services diagram; describe startup key validation in the startup section, tenant-scoped key resolution in the auth/tenant-context section, and the adoption re-protection step wherever tenant creation is described.
- **[modules/mcp-hub/architecture.md](../../master/architecture/modules/mcp-hub/architecture.md)** — change the credential-store box from "AES-256, decrypt at call time" to tenant-bound envelopes decrypted at call time in Control Center only; state that server and session OAuth client secrets are secret-bearing, are returned only as a configured indicator, and are never persisted in plaintext during session authorisation.
- **Consistency follow-ups (same pass, same claims):** [modules/token-refresh.md](../../master/architecture/modules/token-refresh.md) and [modules/model-config.md](../../master/architecture/modules/model-config.md) (protected credentials, indicator-only responses), [modules/decision-models/architecture.md](../../master/architecture/modules/decision-models/architecture.md) (call-time decrypt in the CC decision path), [modules/identity.md](../../master/architecture/modules/identity.md) and [security/certificate-management.md](../../master/architecture/security/certificate-management.md) (secret classification wording), and [modules/multi-tenancy.md](../../master/architecture/modules/multi-tenancy.md) (secrets are tenant-bound; adoption re-protects).
