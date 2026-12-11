# Third-Party Agent Integration Architecture

Third parties consume an agent type's *input interface* through the Communication Hub governed surface using **client credentials** — a primitive distinct from API keys. A client is bound to one agent type and is **not an identity**: it yields no agent identity token, cannot reach the MCP hub, and cannot impersonate an agent. The invoked agent type always runs with its own identity + role as configured.

## Client Model and Credential Types

```mermaid
flowchart LR
    subgraph EXT["Third Party"]
        BE["Consumer Backend<br/>secret client (server-to-server)"]
        BROWSER["Browser Widget / SDK<br/>publishable client"]
    end

    subgraph CH["Communication Hub (governed surface)"]
        GW["Integration Gateway<br/>chat + typed request/response"]
        ENF["Origin Allowlist + Rate Limit"]
        AUTH["Client Credential Auth"]
    end

    subgraph CC["Control Center"]
        MGMT["Client Management<br/>create / list / revoke"]
        RES["Client Resolution<br/>client → agent type + config"]
    end

    AR["Agent Runtime<br/>agent type runs as itself<br/>(own identity + role)"]
    ADMIN["Tenant Administrator"]

    BE -->|"secret credential"| GW
    BROWSER -->|"publishable credential"| GW
    GW --> ENF --> AUTH
    AUTH -->|"mTLS · hashed credential"| RES
    RES --> MGMT
    AUTH -->|"resolved, no identity token"| GW
    GW -->|"delegate input"| AR
    ADMIN -->|"manage clients"| MGMT
```

## Key Properties

- **Two credential types** — `secret` (server-to-server, may carry an optional end-user token held CH-side) and `publishable` (browser-safe; protected by per-client origin allowlist + rate limit instead of secrecy).
- **No identity forwarding** — a client credential resolves to `(client → agent type + config)` only; no agent identity token is issued or forwarded on any client path.
- **Input contract enforced before enqueue** — a typed submission is validated against the agent type's input data type by Control Center; field-level errors are returned to the caller and no session row is created. The client config surface returns the resolved input contract (identity, slug, schema, whether structured input is required).
- **Envelope-shaped delivery** — the poll surface returns the same **Agent Result Envelope** as the in-product read path (status, declared result type, payload, validation status, error), so an integrator sees exactly the shape a platform user sees, normalised by the same producer.
- **Governed surface only** — all third-party traffic enters through the Communication Hub; client lifecycle (create / list / revoke) is owned by Control Center and tenant-scoped.

## Governing Resource Type and Conversational Management

Clients are gated by the namespaced submodule **`agent::clients`** (`read` / `manage`): `read` covers list and get, `manage` covers creation, origin and rate-limit changes, and activation/deactivation. The bare `agent` type no longer gates this surface — it cannot express `manage` in a manifest-driven UI, so keeping it would have left the family grantable only through a global wildcard.

Creation, inspection, adjustment of allowed origins and rate limits, and activation/deactivation are available conversationally through the Control Center Assistant at the same parity, under the requesting user's own scope and tenant, with the canonical preview and approval before every write. Two things stay in the UI: **credential rotation** is not registered as a tool, and the **one-time secret reveal** happens only there — the assistant states that before the write. Deletion is never exposed; a client is deactivated.

See [Control Center Assistant Security](../../security/control-center-assistant.md) and [API Key Security](../../security/api-key-security.md) for the credential boundary.
