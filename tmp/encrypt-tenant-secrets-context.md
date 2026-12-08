# Context Brief — encrypt-tenant-secrets

Working notes for the agent team. This file is NOT part of the change document set
and must not be referenced from the deliverables. It records verified facts about the
current codebase so the team does not have to rediscover them.

## User request (verbatim intent)

Encrypt all tenant secrets — MCP API keys, model-provider keys, user passwords, etc. —
so they are not readable in the database. Goal: protect tenant data privacy.

## Verified current state (2026-12-07)

### Existing vault

- `backend/app/core/credential_vault.py` — `CredentialVault`, AES-256-GCM, random 12-byte
  nonce, base64(nonce + ciphertext + tag). Singleton via `get_vault()`.
- Key source: `Settings.credential_vault_key` (env `CREDENTIAL_VAULT_KEY`), default
  `"change-me-32-byte-key-for-aes256!"` in `backend/app/core/config.py`. Validator only
  checks length ≥ 32 bytes; the default is a working, public key.
- Single global key. No key versioning, no key rotation, no per-tenant separation,
  no AAD binding, no ciphertext provenance. Key bytes are truncated/padded to 32.

### Already encrypted (AES-256-GCM via `get_vault()`)

| Column | Model file | Notes |
|---|---|---|
| `mcp_sessions.encrypted_credentials` | `backend/app/db/models/mcp_hub.py` | JSON blob; decrypted in `services/mcp/proxy.py`, `mcp/tool_sync.py`, `mcp/oauth_refresh.py` |
| `model_configs.encrypted_api_key` | `backend/app/db/models/agents.py` | JSON `{"api_key": ...}` |
| `system_one_provider_configs.encrypted_api_key` | `backend/app/db/models/system_one_provider_config.py` | decision-model providers |
| `identity_provider_configs.encrypted_client_secret` | `backend/app/db/models/identity_provider_config.py` | |
| `channel_properties.encrypted_value` | `backend/app/db/models/notifications.py` | always encrypted |
| `agent_identities.access_token` / `refresh_token` | `backend/app/db/models/agents.py` | despite the names, values ARE vault-encrypted in `services/agents/identity_service.py` |
| `agent_identities.encrypted_refresh_token` | same | secondary copy used by refresh service |

### Already one-way hashed (correct, must stay hashed — never reversible)

| Column | Scheme |
|---|---|
| `platform_users.password_credential` | bcrypt hash (self-managed tenant users) |
| `platform_users` super admin | env-var hash, never in DB |
| `agent_api_keys.key_hash` | SHA-256 of a high-entropy key |
| `agent_clients.credential_hash` | SHA-256 |
| `tenant_invitations.token_hash` | SHA-256 |

### PLAINTEXT gaps found (the core of this change)

1. `mcp_sessions.oauth_metadata` (JSON) — written in
   `services/mcp_oauth_service.py` (OAuth callback) and read in
   `services/mcp/oauth_refresh.py`. Stores `token_url`, `client_id` and, when the
   provider is confidential, **`client_secret` in plaintext**.
2. `mcp_servers.oauth_config` (JSON) — accepted from the API in `McpServerUpdate`
   (`api/v1/mcp_hub.py`) and read by `services/mcp_oauth_service.py`. Can hold
   **`client_secret` in plaintext**.
3. `McpServerRead.oauth_config` returns the whole dict to the frontend
   (`backend/app/schemas/mcp_hub.py`) — secret can leave the server.
4. `IdentityProviderConfigResponse.encrypted_client_secret` returns the **ciphertext**
   to API clients ("raw in detail", `backend/app/schemas/system_config.py`). Not
   plaintext, but it is still a stored-secret disclosure and should become a
   `has_client_secret` boolean.
5. Base URLs / API base URLs are stored as free text
   (`mcp_servers.base_url`, `model_configs.api_base_url`) and may embed credentials
   in the URL userinfo — no sanitisation today.
6. No verification that legacy rows are actually encrypted. No way to enumerate
   plaintext or non-current-key ciphertext in the database.

### Multi-tenancy context

- Root-tenant model; `tenant_id` is nullable on many legacy rows (pre-adoption).
  `tenant_data_keys` therefore needs a platform scope for NULL-tenant rows.
- Strict tenant isolation is a CRITICAL top-priority rule: only Control Center touches
  the DB; agent runtime / communication hub must never receive decrypted tenant secrets.
- Cross-tenant data adoption happens when tenants are created
  (`services/tenancy/tenant_adoption_service.py`), so ciphertext must survive a
  tenant_id change or be re-keyed deliberately.

### Tooling / conventions that constrain the design

- DB schema: SQLAlchemy declarative models in `backend/app/db/models/`, Alembic
  migrations in `backend/alembic/versions/`, always `alembic revision --autogenerate`.
- API responses for secrets use `has_*` booleans (`has_api_key`, `has_credentials`,
  `has_refresh_token` already exist) — follow that pattern.
- `CREDENTIAL_VAULT_KEY` is already deployed; migration must be backward compatible
  (read legacy v1 ciphertext, upgrade on write/read).
- CA private key is persisted to disk at `backend/certs/control-center/ca-key.pem`
  (not DB). Not in scope for DB encryption, but note it as an operational secret.
- Redis and filesystem caches are out of scope; the request is specifically DB at rest.

## Scope decisions already made by the conductor

- `has_ui_changes: false` — no new screens. Existing System Config surfaces may show a
  read-only encryption/key status if the architect deems it necessary, but no new UI is
  required. Do not create a prototype.
- `has_architecture_changes: true`
- `has_db_changes: true`
- `has_deployment_changes: true`
- `has_operations_changes: true`
- Passwords stay one-way hashed (bcrypt) — they are already unreadable; do not propose
  reversible "encryption" for them. The PRD must state this explicitly so the user's
  "user password" requirement is demonstrably met.
- Primary design direction (validate, refine, or improve, but stay within it):
  envelope encryption — master KEK from env → per-tenant data encryption key (DEK)
  wrapped by the KEK and stored in a new `tenant_data_keys` table; ciphertext carries a
  version + tenant + key-version envelope; AAD binds ciphertext to
  (tenant_id, table, column, row id) so ciphertext cannot be moved between tenants or
  columns; KEK rotation re-wraps DEKs; DEK rotation re-encrypts a tenant's rows in
  batches; startup refuses to boot in production with a placeholder/short KEK.
- Existing `get_vault()` call sites should keep working through a compatibility facade
  to limit blast radius.
