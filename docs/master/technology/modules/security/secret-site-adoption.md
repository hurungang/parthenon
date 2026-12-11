# Security — Secret Site Adoption

> Part of the [security hub](tech-spec.md) · [technology documentation](../../README.md).

## Overview

Adoption is the per-site work of routing every secret-bearing read and write through the scoped compatibility façade and closing the remaining plaintext gaps. The rule is uniform: encrypt before flush, decrypt only at the call site that needs the value, bind to the owning record/tenant, and never let a secret or ciphertext appear in a response.

Two plaintext gaps were closed structurally: the confidential MCP **server** OAuth client secret and the MCP **session** OAuth client secret moved out of JSON blobs into dedicated protected columns. The blobs now hold only non-secret discovery parameters. Passwords, API-key hashes, invitation-token hashes, and agent-client key hashes remain one-way and unchanged.

## Response disclosure rules

| Surface | Rule |
|---|---|
| MCP servers (list/detail/update) | Non-secret OAuth discovery parameters + a client-secret-configured indicator; sanitised base address; write-only client secret (omitted means unchanged) |
| MCP sessions | Never return credentials or OAuth metadata; the session OAuth secret has no read path |
| Identity providers (tenant/platform) | Configured indicator replaces any masked/raw ciphertext |
| Model configs | Configured indicator and no key; sanitised `api_base_url` |
| Decision providers | Configured indicator and no key; sanitised `base_url` |
| Notification channels | Secret properties return a configured indicator, never a `null`/value ambiguity; non-secret values unchanged |
| Platform email integration | Every property value is protected under the **platform** scope; responses expose non-secret values plus a per-key configured indicator, never the credential, ciphertext or its length |

## MCP proxy, sync, and OAuth refresh

The proxy decrypts session credentials at call time, tool sync decrypts them to list tools, and OAuth refresh decrypts the token material plus the protected client secret. A legacy metadata secret is upgraded in the same transaction where the code already writes. The OAuth callback persists the client secret in the protected session column and only non-secret metadata in the blob, updating the same session row on in-place re-auth.

## Models, decisions, identity providers, agents, notifications

Each configuration service encrypts on create/update and decrypts only for the operation that needs the credential (listing models, a vendor call, a provider registry load, a background token refresh, notification delivery). The certificate authority loads its private key through the vault. Permission resolution and API-key resolution decrypt identity tokens at use time.

## Code Reference Map

### Models and provider sites

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `McpServer` | model | OAuth blob loses the plaintext secret; gains a protected secret column | `backend/app/db/models/mcp_hub.py` |
| `McpSession` | model | OAuth metadata loses the secret; gains a protected secret column | `backend/app/db/models/mcp_hub.py` |
| `ModelConfig` | model | Encrypted provider API key stored as a scoped envelope | `backend/app/db/models/agents.py` |
| `AgentIdentity` | model | Token columns become scoped envelopes in place | `backend/app/db/models/agents.py` |
| `SystemOneProviderConfig` | model | Encrypted decision-provider API key stored as a scoped envelope | `backend/app/db/models/system_one_provider_config.py` |
| `IdentityProviderConfig` | model | Client secret stored as a scoped envelope | `backend/app/db/models/identity_provider_config.py` |
| `ChannelProperty` | model | Property value stored as a scoped envelope | `backend/app/db/models/notifications.py` |
| `PlatformEmailIntegrationProperty` | model | Every property value stored as a **platform-scope** envelope (tenant id `None`), including non-secret keys; `is_secret` governs disclosure only | `backend/app/db/models/platform_email_integration.py` |
| `Tenant` | model | Gains data-key and rotation-run relationships | `backend/app/db/models/tenant.py` |
| `PlatformUser` | model | Password credential remains one-way hashed and unchanged | `backend/app/db/models/platform_user.py` |
| `AgentApiKey` | model | Key hash remains one-way and unchanged | `backend/app/db/models/agent_api_key.py` |
| `AgentClient` | model | Client key hash remains one-way and unchanged | `backend/app/db/models/agent_client.py` |
| `TenantInvitation` | model | Invitation token hash remains one-way and unchanged | `backend/app/db/models/tenant_invitation.py` |
| `EmailVerificationRequest` / `PasswordResetRequest` | models | Verification/reset token digests are keyed one-way hashes — never encrypted, never readable, and the raw token is never persisted | `backend/app/db/models/email_verification_request.py`, `backend/app/db/models/password_reset_request.py` |

### MCP services and OAuth secret handling

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `McpProxyEngine` | class | Decrypts session credentials at call time through the scoped façade | `backend/app/services/mcp/proxy.py` |
| `_build_auth_headers` | method | Async; builds outbound auth headers from decrypted credentials (legacy values still readable) | `backend/app/services/mcp/proxy.py` |
| `ToolSyncService` | class | Decrypts session credentials to list tools | `backend/app/services/mcp/tool_sync.py` |
| `OAuthRefreshService` | class | Refreshes MCP session OAuth tokens | `backend/app/services/mcp/oauth_refresh.py` |
| `refresh_access_token` | method | Decrypts token material and the protected client secret, upgrading a legacy metadata value in the same transaction | `backend/app/services/mcp/oauth_refresh.py` |
| `handle_oauth_callback` | function | Stores the client secret in the protected session column and only non-secret metadata in the blob (in-place re-auth) | `backend/app/services/mcp_oauth_service.py` |
| `initiate_oauth_flow` | function | Builds the authorization URL and reads server OAuth configuration | `backend/app/services/mcp_oauth_service.py` |
| `fetch_oauth_metadata` | function | Fetches OAuth discovery metadata | `backend/app/services/mcp_oauth_service.py` |
| `discover_oauth_config` | function | Auto-discovers OAuth configuration from the base address | `backend/app/services/mcp_oauth_service.py` |
| `test_mcp_session_connection` | function | Connection test that decrypts session credentials | `backend/app/services/mcp_session_test.py` |
| `encrypt_session_credentials` | function | Encrypts a session credential payload bound to the session record/tenant | `backend/app/services/mcp/oauth_secret.py` |
| `decrypt_session_credentials` | function | Decrypts an envelope or legacy single-key session credential payload | `backend/app/services/mcp/oauth_secret.py` |
| `protect_session_oauth_client_secret` | function | Encrypts a session's confidential OAuth client secret into its protected column | `backend/app/services/mcp/oauth_secret.py` |
| `resolve_session_oauth_client_secret` | function | Reads the protected session secret with an optional legacy metadata fallback/upgrade | `backend/app/services/mcp/oauth_secret.py` |
| `protect_server_oauth_client_secret` | function | Encrypts a server's confidential OAuth client secret bound to the server row/tenant | `backend/app/services/mcp/oauth_secret.py` |
| `resolve_server_oauth_client_secret` | function | Reads the protected server secret with a read-only legacy blob fallback | `backend/app/services/mcp/oauth_secret.py` |
| `strip_client_secret` | function | Returns an OAuth blob copy without the confidential secret key | `backend/app/services/mcp/oauth_secret.py` |

### Model, decision, identity-provider, agent, notification and CA sites

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `ModelConfigService` | class | Model provider CRUD with credential encryption | `backend/app/services/agents/model_config_service.py` |
| `create_model_config` / `update_model_config` / `list_models_for_config` | methods | Encrypt/re-encrypt the provider key; decrypt to list models | `backend/app/services/agents/model_config_service.py` |
| `ModelBindingLayer` | class | Resolves model configs and decrypts provider keys at call time | `backend/app/services/agents/model_binding.py` |
| `_resolve_api_key` / `build_completion_context` | methods | Async; decrypts the provider key through the scoped façade and builds the dispatch context | `backend/app/services/agents/model_binding.py` |
| `_get_agent_identity_jwt` / `_reason` | methods | Runtime executor paths that decrypt the identity JWT and model key (CC only) | `backend/app/services/agents/runtime_executor.py` |
| `AgentIdentityService` | class | Agent identity OAuth and token lifecycle | `backend/app/services/agents/identity_service.py` |
| `complete_oauth_flow` / `create_identity_from_oauth` / `refresh_token` | methods | Encrypt tokens after OAuth, create with an encrypted pair, decrypt-refresh-write | `backend/app/services/agents/identity_service.py` |
| `TokenRefreshService` | class | Background agent identity token refresh | `backend/app/services/agents/token_refresh_service.py` |
| `TokenRefreshService._resolve_agent_refresh_config` | function | Resolves the agent provider config and decrypts its client secret | `backend/app/services/agents/token_refresh_service.py` |
| `SystemOneProviderConfigService` | class | Decision provider CRUD and connection tests | `backend/app/services/system_one/provider_config_service.py` |
| `create` / `update` / `get_active_provider` / `get_active_provider_by_config` / `to_read` | methods | Encrypt on write, decrypt at call time, key-free read projection | `backend/app/services/system_one/provider_config_service.py` |
| `OIDCConfigService` | class | Identity provider configuration and encryption helpers | `backend/app/services/oidc_config_service.py` |
| `create_provider` / `update_provider` / `decrypt_secret` / `mask_secret` | methods | Encrypt client secret, decrypt bound to its record, configured indicator replaces masking | `backend/app/services/oidc_config_service.py` |
| `_decrypt_if_present` | function | Async; decrypts provider secrets for the registry bound to each row | `backend/app/services/oidc_provider_registry.py` |
| `refresh_oauth_token` / `store_refreshed_token` / `_resolve_agent_refresh_config` | functions | Decrypt refresh token, encrypt/store the new pair, decrypt the client secret | `backend/app/services/token_refresh.py` |
| `NotificationService` / `NotificationDispatcher` / `NotificationRepository` | classes | Notification send/delivery/persistence paths using the vault | `backend/app/services/notifications/notification_service.py`, `dispatcher.py`, `repository.py` |
| `set_channel_property` | method | Stores an encrypted property bound to the property row | `backend/app/services/notifications/repository.py` |
| `_load_decrypted_properties` | method | Async; decrypts a channel's property values at delivery time | `backend/app/services/notifications/notification_service.py` |
| `resolve_permissions` / `resolve_permissions_from_api_key` | functions | Resolve permissions and decrypt the agent access token | `backend/app/services/permission_resolution.py` |
| `resolve_identity_token` | function | Resolves and decrypts an identity access token for an API key | `backend/app/services/api_key_service.py` |
| `get_ca_certificate` | function | Loads the CA, including a vault-encrypted private key | `backend/app/services/certificate_authority.py` |
| `encrypt_integration_property` / `decrypt_integration_property` / `integration_property_context` | functions | Platform-scope property protection (no tenant, no tenant parent); decryption happens only inside the dispatcher for one send | `backend/app/services/email/platform_email_secrets.py` |
| `PlatformMailDispatcher.send` | method | The only platform-mail decryptor: resolves the singleton, decrypts for that call and records a metadata-only attempt | `backend/app/services/email/platform_mail_dispatcher.py` |

### API read/write adoption

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `list_mcp_servers` / `get_mcp_server` / `update_mcp_server` | endpoints | Non-secret OAuth parameters + configured indicator; write-only client secret; sanitised base address | `backend/app/api/v1/mcp_hub.py` |
| `create_mcp_session` / `update_mcp_session` / `get_oauth_authorization_url` / `test_mcp_tool` | endpoints | Encrypt/re-encrypt session credentials; write-only manual secret; decrypt passthrough token | `backend/app/api/v1/mcp_hub.py` |
| `_enrich_channel_with_values` | function | Async; builds channel responses decrypting non-secret property values | `backend/app/api/v1/notifications.py` |
| `create_channel` / `update_channel` | endpoints | Encrypt/re-encrypt channel property values bound to the property row | `backend/app/api/v1/notifications.py` |
| `proxy_mcp_tool` | function | Internal proxy decrypting a passthrough agent token | `backend/app/api/v1/internal/mcp_proxy.py` |
| `_build_create` / `_apply_update` | functions | Internal management tools encrypting/re-encrypting a provider key | `backend/app/api/v1/internal/management_tools.py` |
| `get_model_config` / `get_mcp_session_for_tool_routing` / `_get_agent_identity_jwt` | functions | Internal resolution paths that decrypt material at use time | `backend/app/api/v1/internal/agent_data.py` |
| `_config_to_response` / `list_identity_providers` / `get_identity_provider` | functions | Identity-provider responses replace ciphertext with a configured indicator | `backend/app/api/v1/system_config.py` |
| `list_platform_identity_providers` / `get_platform_identity_provider` | endpoints | Platform identity-provider list/detail reuse the indicator-only response helper | `backend/app/api/v1/platform/identity_providers.py` |

### Schemas and validators

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `McpServerRead` / `McpServerRead.from_model` | schema / classmethod | Response-safe server model: strips a legacy blob secret, derives `has_oauth_client_secret` | `backend/app/schemas/mcp_hub.py` |
| `McpServerUpdate` | schema | Accepts a write-only OAuth client secret | `backend/app/schemas/mcp_hub.py` |
| `McpSessionRead` / `McpSessionUpdate` | schemas | Credentials excluded; omission preserves stored credentials | `backend/app/schemas/mcp_hub.py` |
| `IdentityProviderConfigResponse` | schema | Replaces ciphertext with a configured indicator | `backend/app/schemas/system_config.py` |
| `ModelConfigRead` / `SystemOneProviderRead` | schemas | Indicator-only credential responses with sanitised addresses | `backend/app/schemas/agents.py`, `backend/app/schemas/system_one.py` |
| `_validate_base_url` / `_validate_optional_base_url` / `_validate_server_base_url` | functions | Base-address validators rejecting embedded credentials | `backend/app/schemas/system_one.py`, `backend/app/schemas/agents.py`, `backend/app/schemas/mcp_hub.py` |
| `ChannelPropertyRead` | schema | Secret property values become configured indicators | `backend/app/schemas/notifications.py` |
| `OAuthInitiateRequest` | schema | OAuth initiation with the write-only client secret | `backend/app/schemas/mcp_oauth.py` |

### Tests

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `test_secret_site_adoption` | test module | Legacy-read + envelope-upgrade coverage for model, decision, notification, and agent-identity sites | `backend/tests/core/test_secret_site_adoption.py` |
| `test_secret_no_plaintext_db` | test module | Real-PostgreSQL direct-column sentinel proof for every adopted write path | `backend/tests/db/test_secret_no_plaintext_db.py` |
| `test_credential_response_indicators` | test module | Indicator-only responses for MCP server, identity provider, model config, decision provider, notification property | `backend/tests/services/test_credential_response_indicators.py` |
| `test_mcp_oauth_secret` | test module | Session/server OAuth secret move-and-clear, legacy blob fallback, legacy-ciphertext read | `backend/tests/services/test_mcp_oauth_secret.py` |
| `test_credential_vault` | test module | Existing vault tests extended for the façade and legacy read | `backend/tests/unit/test_credential_vault.py` |
| `test_tenant_secret_boundary` | test module | Cross-tenant/record/column/table reuse, platform-scope separation, adoption re-protection on persisted rows | `backend/tests/security/test_tenant_secret_boundary.py` |
