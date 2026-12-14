# Data Model: Encrypt Tenant Secrets

Two entities are added — a per-tenant **data key** (the only stored record that, together
with the external key, unlocks a tenant's secrets) and a **key rotation run**
(operator-visible progress). Every existing
secret-bearing entity keeps its columns and instead changes *representation* (a tenant- and
record-bound envelope) or *disclosure* (configured / not-configured indicator only).
Passwords and other one-way credentials are untouched and stay hashed.

---

## New Entities

```mermaid
erDiagram
    Tenant {
        uuid id
        string name
        string slug "immutable workspace address"
        enum status
        boolean is_root_tenant
    }
    TenantDataKey {
        uuid id
        uuid tenant_id "nullable — NULL means platform scope"
        enum scope "tenant | platform"
        int key_version "generation of this data key"
        int external_key_generation "external key generation that wrapped it"
        string wrapped_key_material "wrapped data key only; never a readable key"
        enum status "active | rotating | retired"
        datetime created_at
        datetime activated_at
        datetime last_rotated_at
        datetime retired_at
    }
    KeyRotationRun {
        uuid id
        uuid tenant_id "nullable — NULL means platform-wide"
        uuid data_key_id "nullable — NULL for a platform-wide key re-wrap"
        enum scope "platform_key | tenant_data_key"
        enum status "queued | running | completed | failed | cancelled"
        int from_key_version
        int to_key_version
        int total_records
        int processed_records
        int failed_records
        boolean is_dry_run
        string resume_cursor "batch checkpoint; NULL once finished"
        string last_error
        uuid triggered_by
        datetime started_at
        datetime completed_at
        datetime created_at
        datetime updated_at
    }

    Tenant |o--o{ TenantDataKey : "owns (one platform-scope key has no tenant)"
    Tenant |o--o{ KeyRotationRun : "requests (platform-wide runs have none)"
    TenantDataKey |o--o{ KeyRotationRun : "renewed by"
```

| Entity | Purpose | Key business rules |
|---|---|---|
| **TenantDataKey** | The per-tenant key record: the tenant's data key exists **only wrapped** by the operator-held external key and is unwrapped in Control Center at use time. | Exactly **one `active` key per scope**; `scope = platform` when `tenant_id` is empty (pre-adoption rows and tenancy-off data). Superseded keys are `retired`, never deleted, so values still carrying an older generation keep decrypting. `key_version` increments on tenant re-key; `external_key_generation` names the external key generation that wrapped this key, so a platform-wide key change re-wraps the record without touching tenant data. The record never holds a readable key. |
| **KeyRotationRun** | Operator-visible progress of a renewal: either a platform-wide external-key re-wrap (no data movement) or one tenant's data-key re-encryption (batched). | `scope = platform_key` runs carry no `data_key_id` and no record counts beyond progress of re-wrapping key rows; `scope = tenant_data_key` runs re-encrypt that tenant's secrets in batches and report `total/processed/failed` counts. `resume_cursor` makes an interrupted run resumable; `last_error` keeps the reason for a `failed` run. A run never blocks normal traffic, and only one `running` run exists per scope at a time. `is_dry_run` marks a verification pass that classifies without writing. |

Entity names map to `tenant_data_keys` and `key_rotation_runs` (see
[Schema File References](#schema-file-references)); the external key never enters a table.

---

## Modified Entities

| Entity (source file) | Change | Why |
|---|---|---|
| **MCP server** (`mcp_servers`) | The confidential OAuth client secret leaves the plaintext `oauth_config` blob and becomes a protected value bound to that server record. The blob keeps only non-secret discovery parameters (authorisation/token endpoint, client identifier, scopes, grant type). Server responses return those non-secret parameters plus a *client secret configured* indicator. `base_url` is rejected or stripped when it embeds credentials. | Removes the last plaintext OAuth secret and stops the OAuth block being returned whole to a browser; base-address sanitisation prevents an unprotected duplicate secret. |
| **MCP session** (`mcp_sessions`) | The client secret leaves the plaintext `oauth_metadata` blob and becomes a protected value bound to the session record. Token material (`encrypted_credentials`) stays where it is, re-expressed as a tenant- and record-bound envelope. Non-secret metadata (token endpoint, client identifier, scopes, expiry hints) stays queryable. | Session authorisation must never persist a plaintext secret; the session's token material is already protected in place. |
| **Model provider configuration** (`model_configs`) | No new credential column: the existing protected `encrypted_api_key` remains the single home, re-expressed as a tenant-bound envelope. `api_base_url` is rejected or stripped when it embeds credentials. Responses report only *configured*. | Keeps one home for the API key (no second copy, no plaintext duplicate in an address) and closes the last echo path on the model surface. |
| **Decision-model provider configuration** (`system_one_provider_configs`) | Same treatment as model providers: the existing protected `encrypted_api_key` column is the single home for a tenant-bound envelope; `base_url` is sanitised; only a configured indicator is returned. | Decision credentials get the same standard as model keys, and decryption stays inside the Control Center decision path. |
| **Identity provider configuration** (`identity_provider_configs`) | `encrypted_client_secret` remains the single protected home (no column rename needed); values become tenant-bound envelopes. The configuration response stops returning stored protected material and exposes only a *client secret configured* indicator. | A stored protected payload is still secret material; the disclosure rule applies to ciphertext as well as plaintext. |
| **Agent identity** (`agent_identities`) | Token columns (`access_token`, `refresh_token`, `encrypted_refresh_token`) are protected **in place** — names and cardinality unchanged, values re-expressed as tenant-bound envelopes; refresh rewrites a fresh envelope on the same row. No new plaintext duplicate column is introduced. | Tokens are already protected; the model must not gain a parallel readable copy while the representation changes. |
| **Notification channel property** (`channel_properties`) | `encrypted_value` stays the single protected home for a property value, tenant-bound through its owning channel; `is_secret` keeps its meaning: the property must never be returned in clear and only ever surfaces as *configured*. Non-secret properties remain readable values. | Confirms the existing pattern is the model everywhere; no new column and no new disclosure path. |

**Unchanged — asserted, not modified:** `platform_users.password_credential` remains a
one-way password hash; `agent_api_keys.key_hash`, `agent_clients.key_hash` and
`tenant_invitations.token_hash` remain one-way hashes. These credential classes are **never**
encrypted, never reversible, and never decryptable by the platform — the epic protects
storage, it does not make passwords readable. No entity change is made for them.

`is_secret` on a channel property is a business attribute about disclosure, not a claim about
storage: every property value is protected at rest regardless of the flag.

---

## Removed Entities/Fields

| Location | Removed | Disposition |
|---|---|---|
| MCP server OAuth blob | `client_secret` key inside `oauth_config` | Copied into protected storage bound to (tenant, server, field) first, then cleared from the blob. Non-secret parameters stay. |
| MCP session authorisation blob | `client_secret` key inside `oauth_metadata` | Same move-and-clear; token material keeps its existing protected column. |
| MCP server read response | Whole `oauth_config` object disclosure | Replaced by non-secret parameters plus a *client secret configured* indicator. |
| Identity provider configuration response | The protected client-secret payload returned to API clients | Replaced by a *client secret configured* indicator. |
| Base addresses (`mcp_servers.base_url`, `model_configs.api_base_url`, decision provider `base_url`) | Credential-bearing userinfo embedded in an address | Rejected or stripped at write; never persisted as a second plaintext copy of a secret. |
| Any secret-bearing column | The legacy unversioned protected form (single platform key, no tenant or record binding) | Not a supported stored form after rollout; upgraded in place on read or next write. |

**Data migration intent — values are moved, not lost.** No secret is discarded or blanked
into non-existence: each plaintext or legacy-format value is re-expressed in the new
protected form (or moved into the protected home) and the old slot is cleared only after the
protected copy is confirmed. Conversion is progressive and resumable, so a mixed estate is a
normal, non-erroring state. One consequence to record with operations: a pre-change build
cannot read newly protected values, so the rollback point and its cost are agreed before
rollout.

---

## Schema File References

| File | Must change because |
|---|---|
| `backend/app/db/models/tenant_data_key.py` *(new)* | Declares the per-tenant / platform-scope wrapped data key with version, lifecycle, and external-key generation. |
| `backend/app/db/models/key_rotation_run.py` *(new)* | Declares the rotation-run progress record (scope, status, counts, cursor, last error, timestamps). |
| `backend/app/db/models/__init__.py` | Imports both new models so schema migrations detect them. |
| `backend/app/db/models/mcp_hub.py` | `McpServer.oauth_config` loses the client secret (non-secret params only) and `base_url` gains the no-embedded-credential rule; `McpSession.oauth_metadata` loses the client secret while `encrypted_credentials` is documented as an envelope. |
| `backend/app/db/models/agents.py` | `ModelConfig.encrypted_api_key` / `api_base_url` and `AgentIdentity` token columns change representation (tenant-bound envelopes) with no new plaintext column. |
| `backend/app/db/models/system_one_provider_config.py` | `encrypted_api_key` is the single protected home; `base_url` sanitised. |
| `backend/app/db/models/identity_provider_config.py` | Client-secret column becomes a tenant-bound envelope; response no longer echoes stored material. |
| `backend/app/db/models/notifications.py` | `ChannelProperty.encrypted_value` becomes a tenant-bound envelope; `is_secret` semantics confirmed. |
| `backend/app/db/models/tenant.py` | Adds the ownership relationships (tenant → data keys, tenant → rotation runs). No new tenant column. |

**Explicitly not changed (verified present):** `backend/app/db/models/platform_user.py`,
`backend/app/db/models/agent_api_key.py`, `backend/app/db/models/agent_client.py`,
`backend/app/db/models/tenant_invitation.py` — their hashed credential fields stay hashed.

---

## Migration & Backfill Outline

Ordered, additive-first, and safe to interrupt:

1. **Create the key tables.** Add the data-key and rotation-run entities only. Purely
   additive; no existing row is read or written, so the application keeps serving.
2. **Establish the platform-scope key.** Create the wrapped data key for rows that carry no
   tenant assignment (pre-adoption and tenancy-off data) so unassigned secrets have a
   scope to be protected under.
3. **Mint one active data key per tenant.** Each tenant gets its own wrapped key with a
   starting generation; existing single-key protected values stay readable so no integration
   breaks during conversion.
4. **Move plaintext OAuth secrets into protected storage.** For each MCP server and MCP
   session, protect the confidential client secret for (tenant, record, field), keep only
   non-secret discovery parameters in the stored blob, then clear the plaintext key. Per-row
   idempotent and resumable; re-running is a no-op.
5. **Strip or reject credential-bearing addresses.** Scan the MCP server, model provider and
   decision provider addresses; reject or strip embedded credentials so no duplicate
   plaintext secret survives outside protected storage.
6. **Re-express legacy protected values.** Upgrade existing protected values to
   tenant-and-record-bound envelopes opportunistically as they are read or next written.
   A mixed estate is expected and must not raise errors.
7. **Re-protect adopted rows on tenant creation.** When a tenant is created and existing
   configuration is adopted, re-protect adopted secrets under the adopting tenant's key
   generation and binding, so adopted integrations keep working and become tenant-bound.
   This step repeats per tenant and is never a one-time script.
8. **Verify no plaintext remains.** Run the protection audit over every secret-bearing
   location; the completion criterion is zero plaintext-suspect locations and zero values in
   the legacy format. The audit is repeatable on demand and reports locations and counts
   only — never a value.

---

## Master Data Model Update Instructions

Update these master data model docs (all verified to exist):

- **`docs/master/data-model/overview.md`** — add a cross-domain edge showing that tenant
  protection sits between *Tenancy* and *Security* (tenant → wrapped data keys); add a
  cross-domain invariant: every secret is tenant- and record-bound, the root key lives
  outside the database, a stored value cannot be replayed into another tenant/record/field,
  and destruction of the key is unrecoverable by design. Extend the *Security* row
  description to mention the key store and rotation runs.
- **`docs/master/data-model/modules/security/entities.md`** — add `TenantDataKey` and
  `KeyRotationRun` to the ER diagram with the tenant relationship and platform-scope note,
  add their description rows, and add the new model files to the `**Sources**` line. State
  the two credential classes in one short paragraph: one-way hashed (passwords, API keys,
  invitation tokens) versus reversibly protected secrets (MCP/OAuth, model, decision,
  identity-provider, agent-token, notification credentials).
- **`docs/master/data-model/modules/tenancy/entities.md`** — record tenant → data keys
  (one active key per tenant, plus a platform scope for unassigned legacy rows) and that
  tenant creation/adoption re-protects adopted secrets for the new owner. Update the
  `Tenant` description row accordingly.
- **`docs/master/data-model/modules/mcp-hub/entities.md`** — `McpServer` and `McpSession`:
  the OAuth client secret is a protected secret, the stored OAuth blobs hold non-secret
  parameters only, and responses expose a configured indicator. `DecisionModelProvider`:
  protected credential is tenant-bound and never returned; `base_url` cannot carry
  credentials.
- **`docs/master/data-model/modules/agents/entities.md`** — `ModelConfig` protected API key
  is the single home (tenant-bound) and the base address cannot embed credentials;
  `AgentIdentity` token attributes are protected at rest with no plaintext duplicate.
- **`docs/master/data-model/modules/identity/entities.md`** — `IdentityProviderConfig`
  client secret is a protected secret and the configuration read exposes only a configured
  indicator; no stored payload is returned.
- **`docs/master/data-model/modules/operations/entities.md`** — `ChannelProperty`: value is
  protected at rest and tenant-bound through its channel; `is_secret` governs disclosure
  (never returned in clear) and is not a storage claim.
