# Agent Runtime Security — Entities

[← Data model overview](../../overview.md)

```mermaid
erDiagram
    AgentInstanceCertificate {
        uuid id
        uuid agent_type_id
        string instance_id
        string certificate_pem
        string serial_number
        datetime issued_at
        datetime expires_at
        datetime revoked_at
        string revocation_reason
        enum status
        datetime created_at
        datetime updated_at
    }
    CertificateRevocationEntry {
        uuid id
        string serial_number
        datetime revoked_at
        string revoked_by
        string reason
        datetime created_at
    }
    TokenRefreshLog {
        uuid id
        uuid agent_identity_id "nullable; exactly one of identity/session per row"
        uuid mcp_session_id "nullable; exactly one of identity/session per row"
        datetime attempted_at
        enum outcome
        string error_message
        int retry_attempt
        datetime next_retry_at
        json metadata
        datetime created_at
    }
    TokenHealthCheck {
        uuid id
        uuid tenant_id "mandatory; tenant-scoped"
        uuid agent_type_id "execution being preflighted"
        uuid session_id "agent execution session, nullable if blocked pre-submission"
        enum target_kind "agent_identity | mcp_session"
        uuid target_id "polymorphic reference, no DB-level FK"
        enum health_state "healthy | expiring | expired | unknown"
        enum check_outcome "passed | blocked"
        string message
        datetime checked_at
    }
    CertificateValidationLog {
        uuid id
        string certificate_serial_number
        string certificate_cn
        datetime validated_at
        enum outcome
        string failure_reason
        string validated_by_service
        string requested_operation
        datetime created_at
    }
    AgentType {
        uuid id
        string name
    }
    AgentIdentity {
        uuid id
        string name
    }
    AgentApiKey {
        uuid id
        string name
        string key_hash
        string key_prefix
        uuid agent_identity_id
        uuid agent_role_id
        enum status "active | revoked"
        datetime created_at
        datetime last_used_at
        datetime expires_at "NULL = never expires"
        uuid created_by
    }
    ApiKeyUsageLog {
        uuid id
        uuid api_key_id
        enum action "validate | load_skills | tool_call"
        string tool_name
        string ip_address
        datetime timestamp
        boolean success
    }
    AgentRole {
        uuid id
        string name
        string slug
    }

    AgentType ||--o{ AgentInstanceCertificate : "issues"
    AgentIdentity ||--o{ TokenRefreshLog : "logs"
    McpSession ||--o{ TokenRefreshLog : "logs (exactly one ref per row)"
    Tenant ||--o{ TokenHealthCheck : "scopes"
    AgentType ||--o{ TokenHealthCheck : "preflight before execution"
    AgentIdentity ||--o{ TokenHealthCheck : "preflighted as"
    McpSession ||--o{ TokenHealthCheck : "preflighted as"
```

**Sources**: `backend/app/db/models/agent_security.py`, `backend/app/db/models/token_health.py`, `backend/app/db/models/agent_api_key.py`

| Entity | Description |
|--------|-------------|
| **AgentInstanceCertificate** | X.509 certificate issued to a specific agent runtime instance by the Control Center CA. Tracks the full certificate lifecycle: issuance, expiration (24-hour validity), and revocation. The `instance_id` combined with `agent_type_id` uniquely identifies the runtime instance. `status` is computed: `revoked` if `revoked_at` is set, `expired` if past `expires_at`, otherwise `active`. Revoked records are retained (never deleted) for audit trail. |
| **CertificateRevocationEntry** | Fast-lookup revocation list for certificate validation. Each entry is immutable once created; serial numbers are unique. Control Center checks this table on every certificate validation request. Entries older than 30 days past their certificate's expiration may be archived. |
| **TokenRefreshLog** | Audit trail for every automatic OAuth token refresh attempt on an agent identity. Records the outcome (`success`, `failure`, `rate_limited`), retry attempt number, scheduled next retry, and a JSON metadata field for provider response details. Retries use exponential backoff (1 s, 5 s, 15 s) with a maximum of 3 attempts per refresh operation. Old entries (> 90 days) may be archived for compliance. |
| **CertificateValidationLog** | Audit trail for every certificate validation performed by Control Center and Communication Hub. One entry is written per agent metadata request and per tool call. High-volume table; indexed on `certificate_serial_number` and `validated_at` for audit queries. Old entries (> 90 days) may be archived for compliance. |
| **AgentApiKey** | API key bound to a specific agent identity and agent role for third-party MCP hub access. The key value is SHA-256 hashed at rest (`key_hash`); only the hash and a readable prefix (`key_prefix`, e.g. `phn_sk_`) are persisted. The clear-text key is displayed once at creation and never retrievable afterward. Status is `active` or `revoked`; revoked keys remain for audit. `last_used_at` is updated on each successful authentication. Optional `expires_at` sets a key expiry — `NULL` means the key never expires, and a past value causes the key to be rejected at authentication. One active key per identity-role pair. |
| **ApiKeyUsageLog** | Immutable audit record for each API key operation. Captures the action type (`validate` for authentication, `load_skills` for skill discovery, `tool_call` for individual tool invocations), the tool name when applicable, client IP address, timestamp, and whether the operation succeeded. Append-only; entries are never modified or deleted. Supports security monitoring and usage analytics. |

## Tenant Key Store & Key Rotation

Every protected secret is wrapped under its **tenant's data key**, bound to the
owning record and field. Only the wrapped key is stored — the operator-held
external key never enters the database.

```mermaid
erDiagram
    TenantDataKey {
        uuid id
        uuid tenant_id "null = platform scope (pre-adoption / tenancy-off rows)"
        enum scope "tenant | platform"
        int key_version "increments on tenant re-key"
        string external_key_generation "external key generation that wrapped it"
        string wrapped_key_material "wrapped key only; never a readable key"
        enum status "active | rotating | retired"
        datetime created_at
        datetime activated_at
        datetime last_rotated_at
        datetime retired_at
    }
    KeyRotationRun {
        uuid id
        uuid tenant_id "null = platform-wide run"
        uuid data_key_id "null for a platform key re-wrap"
        enum scope "platform_key | tenant_data_key"
        enum status "queued | running | completed | failed | cancelled"
        int from_key_version
        int to_key_version
        int total_records
        int processed_records
        int failed_records
        boolean is_dry_run
        string resume_cursor "batch checkpoint; null once finished"
        string last_error
        uuid triggered_by "operator; may be a super admin not in platform_users"
        datetime started_at
        datetime completed_at
        datetime created_at
        datetime updated_at
    }
    Tenant {
        uuid id
        string name
        boolean is_root_tenant
    }

    Tenant ||--o{ TenantDataKey : "owns (one platform-scope key has no tenant)"
    Tenant ||--o{ KeyRotationRun : "requests (platform-wide runs have none)"
    TenantDataKey ||--o{ KeyRotationRun : "is renewed by"
```

**Source**: `backend/app/db/models/tenant_data_key.py`, `backend/app/db/models/key_rotation_run.py`

| Entity | Description |
|---|---|
| **TenantDataKey** | The per-tenant (or platform-scope) **wrapped** data key. Exactly one `active` key per scope; `scope = platform` when no tenant is assigned. Superseded keys move to `retired`, never deleted, so values carrying an older generation still decrypt. `key_version` increments on tenant re-key; `external_key_generation` names the external key generation that wrapped this key, so a platform-wide key change re-wraps the row without touching tenant data. The record never holds a readable key. |
| **KeyRotationRun** | Operator-visible progress of a renewal. `scope = platform_key` runs re-wrap the stored data-key rows (no data movement, no record counts beyond progress); `scope = tenant_data_key` runs re-encrypt that tenant's secrets in resumable batches and report `total/processed/failed` counts. `resume_cursor` makes an interrupted run resumable, `last_error` keeps the reason for a `failed` run, `is_dry_run` marks a verification pass that classifies without writing, and at most one run is `running` per scope. A run never blocks normal traffic. |

**Two credential classes — never mixed:**

- **One-way hashed, never reversible:** `PlatformUser.password_credential` (password hash), `AgentApiKey.key_hash`, `AgentClient.key_hash`, `TenantInvitation.token_hash`, `EmailVerificationRequest.token_digest` and `PasswordResetRequest.token_reference` (reset/verification token digests). These are stored as one-way hashes, are never encrypted or decrypted by the platform, and cannot be recovered — protecting storage does not make a password or an issued token readable.
- **Reversibly protected (wrapped envelope, tenant- and record-bound):** MCP server/session OAuth client secrets, MCP session token material, model provider API keys, decision-model provider credentials, identity-provider client secrets, agent-identity OAuth tokens, and notification channel property values. Each value decrypts only inside Control Center, under the owning tenant's key generation and binding, so a stored value cannot be replayed into another tenant, record or field. Responses expose a *configured* indicator, never the stored material — that rule covers ciphertext as well as plaintext.
- **Reversibly protected under the platform scope (no tenant, no tenant parent):** `PlatformEmailIntegrationProperty.encrypted_value`. It is bound to `(platform scope, table, column, record id)` rather than to a tenant, so the credential cannot be replayed into another record, another column or any tenant, and it is decrypted only at send time inside Control Center.

**Protected secret surfaces (columns unchanged; representation changes):** `McpServer.encrypted_oauth_client_secret` / `McpSession.encrypted_oauth_client_secret` (see [MCP Hub](../mcp-hub/entities.md)), `ModelConfig.encrypted_api_key` and `AgentIdentity` token columns (see [Agents](../agents/entities.md)), `DecisionModelProvider.encrypted_credential` (see [MCP Hub](../mcp-hub/entities.md)), `IdentityProviderConfig.encrypted_client_secret` (see [Identity](../identity/entities.md)), `ChannelProperty.encrypted_value` (tenant-bound through its channel) and `PlatformEmailIntegrationProperty.encrypted_value` (**protected under the platform scope — no tenant, no tenant parent**, see [Operations](../operations/entities.md)). Base addresses (`McpServer.base_url`, `ModelConfig.api_base_url`, decision provider `base_url`) must never embed credentials.

**Platform-scope disclosure rule:** a platform email integration property is never returned to any client — not in a response, form, confirmation, log, audit entry or delivery record. Every surface shows only a *configured / not-configured* indicator, omitting the property on update preserves the stored value, and `is_secret` governs **disclosure policy only** (every value in that table is protected at rest, secret or not).

**Key-destruction invariant:** losing the external key makes every wrapped value unrecoverable by design — there is no plaintext fallback and no recovery path inside the database.

---

## Sandboxed Script & Mock Recording Security Attributes

> **Client credentials cross-reference:** third-party **agent clients** (`AgentClient` / `AgentClientUsageLog`, `backend/app/db/models/agent_client.py`, documented in the agents module) are a **separate credential class** from `AgentApiKey` — clients grant input-interface-only access to one agent type and are not identities; API keys authenticate *as* an agent identity + role for MCP tool access. See the agents module for the client entity model (not duplicated here).

`ScriptVersion` carries sandbox-validation attributes
(`sandbox_validation_status` pending/passed/failed + `sandbox_validation_reason`)
and per-version resource caps; the validator's secret-shape guard keeps
credential-shaped strings out of model-authored script source. `LLMMockRecording`
is prompt+response+usage only — API keys and identity tokens are rejected at
the CC internal endpoint — and scripts themselves never receive credentials:
their only external binding is the session-bound MCP client.
