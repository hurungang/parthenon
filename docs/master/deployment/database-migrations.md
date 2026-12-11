# Database Migrations — Revision Reference

Canonical revision → file → effect reference for the Parthenon database, plus the operational rules for applying, classifying, and reversing migrations. Revision identifiers are permanent; release names and production dates belong to the change archive, not to this reference.

Migration scripts live in `backend/alembic/versions/`. Apply them with `alembic upgrade head` from the backend directory. Verify the active revision with `alembic current` or by reading the `alembic_version` table.

---

## Revision → File → Effect

| Revision | File | Effect |
|----------|------|--------|
| `001_baseline` | `001_baseline.py` | Baseline schema — all platform tables as of the initial release |
| `002_identity_bootstrap_models` | `002_identity_bootstrap_models.py` | Creates `identity_provider_config` and `identity_provider_setup_state`; adds `idp_subject` to `User` |
| `d736a85c26fd` | `d736a85c26fd_user_permission_management.py` | Introduces the permission engine, tag registry, user cache, group claim mapper, and access-request tables: `tag_definitions`, `tag_values`, `roles`, `policy_statements`, `policy_actions`, `policy_resources`, `policy_tag_conditions`, `platform_users`, `user_roles`, `groups`, `group_roles`, `user_groups`, `access_requests` |
| `df2225d787c5` | `df2225d787c5_agent_runtime_with_gateway.py` | Creates `agent_role`, `agent_role_sop`, `agent_role_skill`, `agent_identity`, and `agent_session`; adds `identity_id`, `role_id`, `system_instruction`, `input_type`, `input_schema`, `output_type`, `output_schema` to `agent_type`; removes `sop_id`, `identity_subject`, `system_prompt`, `mode`; drops `agent_skill_assignment` |
| `5c2910c238a8` | `5c2910c238a8_add_passthrough_to_mcp_session_auth_type.py` | Adds the `passthrough` value to `mcp_session_auth_type_enum` |
| `385c4ae051f6` | `385c4ae051f6_agent_runtime_security_segregation.py` | Introduces certificate-authority infrastructure, instance certificates, revocation, and token-refresh tracking; creates `agent_instance_certificates`, `certificate_revocation_entries`, `token_refresh_logs`, `certificate_validation_logs`; adds nullable `encrypted_refresh_token`, `last_token_refresh_at`, `token_status` to `agent_identities` and copies existing refresh tokens |
| `b3c9d4e5f6a7` | `b3c9d4e5f6a7_add_unit_to_model_guardrail_configurations.py` | Adds `unit` to `model_guardrail_configurations` with a database-level default of thousands; creates `model_usage_unit_enum` (`k` = thousand tokens, `tokens` = raw tokens) |
| `c1a2b3d4e5f6` | `c1a2b3d4e5f6_restructure_model_guardrails_to_per_period.py` | Restructures model-usage guardrails to a vendor → model → guardrail hierarchy: drops four `usage_limit_*` columns, adds `period` and `limit_value`, enforces uniqueness on `(model_id, model_name, period)`, adds `model_configs.is_disabled`, creates `model_availability` with `(vendor_model_config_id, model_name)` uniqueness and a disabled-reason enum, and backfills availability rows for every enabled model |
| `d2e3f4a5b6c7` | `d2e3f4a5b6c7_add_model_vendor_disabled_event_categories.py` | Adds `model_disabled` and `vendor_disabled` to `execution_event_category_enum` |
| `e3f4a5b6c7d8` | `e3f4a5b6c7d8_add_guardrail_breached_event_category.py` | Adds `guardrail_breached` to `execution_event_category_enum` |
| `f4a5b6c7d8e9` | `f4a5b6c7d8e9_add_terminated_to_agent_job_status.py` | Adds `terminated` to `agent_job_status_enum`, distinct from `failed` |
| `aad0f4a3b3bc` | `aad0f4a3b3bc_harden_agent_guardrails_runtime_.py` | Creates governance tables for runtime control, termination, recursion validation, and model-usage posture: `termination_requests`, `termination_cascade_outcomes`, `agent_run_relationships`, `model_guardrail_evaluations`, `model_usage_postures`, `guardrail_threshold_events`, `sop_recursion_validation_checks`, `sop_recursion_validation_findings`; adds parent/root/depth/termination/model-guardrail links to `agent_jobs`, recursion-validation mode and status to `agent_types`, and event-category/correlation/actor columns to `execution_log_entries` |
| `b38732c813c9` | `b38732c813c9_replace_primary_sop_with_multi_.py` | Replaces `agent_types.primary_sop_id` with the ordered join tables `agent_type_sop_bindings` and `agent_type_skill_bindings` (`order`, `created_at`), backfilling existing values at position zero |
| `65b29c8fcdbc` | `65b29c8fcdbc_add_api_key_tables.py` | Creates `agent_api_keys` and `api_key_usage_logs` with uniqueness on `(agent_identity_id, agent_role_id)`; creates `agent_api_key_status_enum` and `api_key_usage_action_enum`; a separate data backfill sets missing `skills.updated_at` |
| `868d278f04db` | `868d278f04db_namespace_resource_types.py` | Data-only: converts legacy flat resource types in `policy_statements.module` and `policy_resources.resource_type` to `module::submodule` — seven renames, two consolidations, and the wildcard transformation to `*::*` |
| `49ab45b8226e` | `49ab45b8226e_refine_oidc_integration.py` | Restructures `identity_provider_configs` (adds `provider_scope`, `display_name`, `issuer_url`, `encrypted_client_secret`, `scopes`, `claim_mappings`, `is_enabled`; renames `oidc_provider_url` and `client_secret`; removes the realm, audience, and setup-completion columns; changes the provider-type enum values); adds per-scope setup-state columns; creates `identity_provider_config_audits` and `super_admin_credentials` |
| `cf44fe226b0d` | `cf44fe226b0d_make_api_key_name_unique.py` | Replaces the identity-role uniqueness constraint on `agent_api_keys` with name uniqueness, allowing any number of keys per identity-role pair |
| `b5403591994f` | `b5403591994f_add_api_key_expires_at.py` | Adds nullable `expires_at` to `agent_api_keys` (absent = never expires; expired keys are rejected at authentication) |
| `31c0e0bc9990` | `31c0e0bc9990_add_multi_tenant_support_entities_and_.py` | Creates tenant, platform-setting, membership, invitation, and tenant-audit tables; adds nullable tenant reference columns and indexes to existing resource tables |
| `b4d7e1a90c2f` | `b4d7e1a90c2f_add_platform_setting_updated_audit_type.py` | Adds the `platform_setting_updated` tenant audit event type |
| `c8e2f5b17a93` | `c8e2f5b17a93_per_tenant_role_name_uniqueness.py` | Scopes role-name uniqueness per tenant instead of platform-wide |
| `d9f3a6c2e7b1` | `d9f3a6c2e7b1_add_tenant_invitation_token_hash.py` | Adds the invitation token hash column |
| `6363bb7ee8c3` | `6363bb7ee8c3_phase_10_licensing_quota_schema.py` | Creates the licensing and quota schema used by per-tenant quota enforcement |
| `a1f2c3d4e5b6` | `a1f2c3d4e5b6_jit_default_tenant_role_on_identity_provider_configs.py` | Adds the just-in-time default tenant role to identity-provider configuration |
| `b8e4f2a6c9d1` | `b8e4f2a6c9d1_phase11_root_tenant_and_global_role_rehoming.py` | Establishes the root tenant (workspace `root`) and re-homes legacy global roles into it; enablement adoption backfills existing rows to the root tenant and grants the existing administrator platform-admin membership |
| `b8c9d0e1f2a3` | `b8c9d0e1f2a3_per_tenant_entity_adoption_and_mcp_slug_scoping.py` | Idempotent NULL → root adoption for every data-plane row, retiring the shared/global NULL slot; changes MCP slug uniqueness to per-tenant (`uq_mcp_servers_tenant_slug`) and adds an indexed non-null `tenant_id` to `mcp_tools`; drops NULL-variant partial unique indexes; makes `tenant_id` non-null on covered tables. Downgrade restores schema only — adopted rows keep their root-tenant binding |
| `c9d0e1f2a3b4` | `c9d0e1f2a3b4_unique_tenant_scope_on_identity_provider_configs.py` | Adds `uq_idp_tenant_scope` uniqueness on `(tenant_id, provider_scope)` — at most one user/agent provider configuration per tenant; retires the shared NULL-tenant slot with a legacy partial index |
| `e4cbbb651e80` | `e4cbbb651e80_third_party_agent_integration_clients.py` | Creates `agent_clients` (tenant-owned credential bound to one agent type, with status, theme, allowed origins, rate-limit configuration) and `agent_client_usage_logs` (append-only per-invocation audit); creates key-type, status, rate-limit-window, and action enum types |
| `f1a2b3c4d5e6` | `f1a2b3c4d5e6_add_inactive_to_agent_client_status.py` | Adds `inactive` to `agent_client_status_enum` (deactivate without revoking) |
| `7127b840ae80` | `7127b840ae80_add_conversation_activity.py` | Creates one authoritative activity record per conversation session (unique `conversation_session_id`) and the seven-value `activity_state_enum` (`thinking`, `using_tool`, `delegating`, `waiting_for_human`, `finished`, `failed`, `timed_out`; last three terminal); indexes `last_updated_at` for the reaper |
| `992bbc77bf6a` | `992bbc77bf6a_add_conversation_turn_resume.py` | Creates the resume index (lifecycle state/outcome, answerable window, claim fields, unique idempotency key, applied markers, terminal reason, single outcome turn) and the one-to-one opaque checkpoint payload (schema version, byte size, consumption flag); adds nullable `active_resume_id` to `conversation_activities`; enforces at most one live resume row per session; creates three enum types |
| `d0e1f2a3b4c5` | `d0e1f2a3b4c5_add_decision_tool_contract.py` | Adds a persisted answer `contract` and `input_signature` to `decision_tools`; retires the inert output-data-type FK by changing it to set-null on delete; backfills contracts from manual questions, else from the legacy output data type's fields |
| `b3c4d5e6f7a8` | `b3c4d5e6f7a8_builtin_agent_identities.py` | Adds `agent_identities.identity_kind` (backfilled `provider_backed`), `mcp_sessions.credential_requirement` (backfilled from auth type), `mcp_tools.requires_per_identity_credentials`, and nullable `tenant_licenses.max_builtin_agent_identities`; creates the identity-kind and credential-requirement enums; adds a quota dimension |
| `ee6af96ab191` | `ee6af96ab191_tenant_secret_encryption_keys.py` | Creates the wrapped per-tenant data-key store and the rotation-run progress table; adds dedicated protected columns for the confidential MCP OAuth client secret so it leaves plaintext configuration blobs |
| `c4d5e6f7a8b9` | `c4d5e6f7a8b9_license_tier_defaults.py` | Creates and seeds the per-tier plan-default table for free / team / enterprise; backfills the nullable built-in identity limit on active licences from their tier |
| `d5e6f7a8b9c0` | `d5e6f7a8b9c0_align_license_tier_defaults.py` | Data-only: raises any active licence limit below its tier default up to that default; values at or above it are preserved |
| `c1d2e3f4a5b6` | `c1d2e3f4a5b6_add_secret_rotation_audit_type.py` | Adds the `secret_rotation` tenant audit event type so operator-invoked rotation runs are auditable |
| `e6f7a8b9c0d1` | `e6f7a8b9c0d1_correct_oauth2_credential_requirement.py` | Data-only: corrects OAuth2 MCP sessions that an earlier backfill marked per-identity to platform-held (the platform stores and refreshes the OAuth2 token) |
| `8f3940ed743a` | `8f3940ed743a_platform_email_integration_and_.py` | Creates the platform email integration (singleton), its per-key property rows, the platform email delivery record, and email verification requests; adds `email_status` (non-null, default unverified) and nullable `email_verified_at` to `platform_users` with a **grandfathering backfill** marking every pre-existing account verified; appends seven platform email audit-event values |
| `2fa75d5b298e` | `2fa75d5b298e_platform_user_password_reset.py` | Creates the password reset-request table (owner, digest-only token reference, status, source, supersede flag, expiry and terminal timestamps — **no plaintext-token column**); adds `credential_version` (non-null, default `0`, with backfill), `password_changed_at` and `credential_invalidated_at` to `platform_users`; appends four password-lifecycle audit-event values |

---

## Applying Migrations

1. **Pre-flight** — verify PostgreSQL is healthy, take a backup, and record `alembic current`. For revisions whose downgrade drops data, export the affected rows first.
2. **Apply on Control Center** — run `alembic upgrade head` from the backend directory. The head revision is determined by the chain; do not apply individual revisions out of order.
3. **Verify** — `alembic current` must report the expected head, and the migration health check must find every expected table, column, and type.
4. **Restart Control Center** — the ORM models are cached at startup.
5. **Deploy the remaining services** — Agent Runtime and Communication Hub never run migrations and never connect to the database. They receive schema-derived behaviour through Control Center APIs.

An unexpected "column does not exist" or 500 immediately after a deploy is almost always an **unapplied migration**: compare `alembic current` with the latest file in `backend/alembic/versions/` before treating it as a code defect.

---

## Revision Classes

### Additive Revisions

These create objects or add nullable columns and are safe to keep when rolling back code: `001_baseline`, `002_identity_bootstrap_models`, `d736a85c26fd`, `385c4ae051f6`, `b3c9d4e5f6a7`, `aad0f4a3b3bc`, `65b29c8fcdbc`, `e4cbbb651e80`, `7127b840ae80`, `992bbc77bf6a`, `b3c4d5e6f7a8`, `ee6af96ab191`, `8f3940ed743a`, `2fa75d5b298e`. The previous build ignores objects and nullable columns it does not use.

- `385c4ae051f6` — Control Center re-initialises the certificate authority on next startup if the certificate tables are absent.
- `aad0f4a3b3bc` — only Control Center writes the governance tables; Agent Runtime reads termination outcomes and policy events through Communication Hub.
- `65b29c8fcdbc` — only Control Center connects to the API-key tables; Communication Hub consumes validation results through the Control Center internal API.
- `7127b840ae80` — losing the activity table costs only transient "what is the assistant doing right now" state; indicators are re-derived on the next turn.
- `992bbc77bf6a` — additive on upgrade, but its downgrade destroys paused-turn state; see Destructive Revisions.
- `8f3940ed743a` — the `platform_users` grandfathering backfill is **mandatory**: without it the sign-in verification gate would lock out every existing platform user the moment the release goes live. New rows still default to unverified. Only Control Center reads the new objects; tenant notification tables are untouched. Its `downgrade()` drops the four tables and the two columns (platform delivery and verification rows are support/security evidence and must be exported first).
- `2fa75d5b298e` — `credential_version` defaults to `0` for existing rows so they keep validating; reset-request rows are audit-value security records and must be exported before any downgrade. Only Control Center reads the new objects; platform tokens minted earlier keep validating because the claim is optional.

Before promoting `d736a85c26fd`, verify the revision contains no table or column drops; the permission-engine revision is additive by design.

### Destructive Revisions

These remove or restructure existing data and require an export before downgrade:

- `df2225d787c5` — removes `agent_type` columns and drops `agent_skill_assignment`; its downgrade drops the new agent tables and their data.
- `c1a2b3d4e5f6` — drops the four legacy guardrail limit columns and restructures the table; guardrail rows written under the new shape are lost on downgrade.
- `b38732c813c9` — drops `primary_sop_id`; the downgrade recreates it nullable, so existing agent types lose their single-SOP reference. Verify nothing reads `primary_sop_id` before promoting.
- `49ab45b8226e` — renames and removes identity-provider columns and changes the provider-type enum; its downgrade drops the super-admin and provider-audit tables and reverts the remaining schema. Database-stored provider configuration is lost, and the legacy `config/identity.yaml` is the only restoration source for a pre-change build.
- `992bbc77bf6a` — additive on upgrade, but its downgrade drops the resume index and checkpoint payload, removes the activity reference, and makes every paused turn unresumable. Export row counts, states, outcomes, terminal reasons, and applied markers first.
- The multi-tenancy chain `31c0e0bc9990` → `b8e4f2a6c9d1` — its downgrade drops the tenant tables and tenant reference columns. Export tenants, memberships, invitations, tenant audit events, and per-tenant OIDC configuration first.
- The strict-isolation revisions `b8c9d0e1f2a3` and `c9d0e1f2a3b4` — their downgrade restores the schema only. Rows adopted into the root tenant keep their binding and cannot safely return to NULL once strict own-tenant matching has served traffic. Only downgrade together with a code build that still understands the shared-NULL slot.

### Enum-Value Revisions

PostgreSQL cannot remove an enum value. The downgrade for these revisions is a deliberate **no-op**, and leaving the value behind is safe because the previous code never selects or writes it: `5c2910c238a8` (`passthrough`), `d2e3f4a5b6c7`, `e3f4a5b6c7d8`, `f4a5b6c7d8e9`, `f1a2b3c4d5e6` (`inactive`), `c1d2e3f4a5b6` (`secret_rotation`), the `builtin_agent_identities` quota value added by `b3c4d5e6f7a8`, the seven platform email audit-event values added by `8f3940ed743a`, and the four password-lifecycle audit-event values added by `2fa75d5b298e`.

Do **not** attempt an enum type swap to strip a value — it rewrites a column referenced by live data and turns a harmless rollback into an outage.

### Data-Only Revisions

- `868d278f04db` is idempotent (rows already namespaced are skipped). Its downgrade is best-effort: one-to-one renames reverse, the wildcard reverses, and consolidations map to a single representative value. Policy rows created after the migration are left unchanged. The migration must complete before the updated backend serves traffic.
- `d5e6f7a8b9c0` raises limits and never lowers them; its downgrade is a no-op because the previous lower values are not recorded. Export affected licences first if a deliberate zero must survive.
- `e6f7a8b9c0d1` is a correction with no schema change.
- The `skills.updated_at` backfill created alongside `65b29c8fcdbc` is a separate data operation, not part of the Alembic run; verify it before enabling any incremental sync that depends on the timestamp.

### Operations Outside Alembic

Two migrations have companions that must never be folded into an Alembic run:

- **Per-tenant secret envelopes.** `ee6af96ab191` creates the key store only. Converting existing secrets is a resumable runtime backfill; the point of no return is the first envelope write, not the schema revision.
- **Identity-provider configuration.** The one-time migration from the legacy `config/identity.yaml` file to the database runs at Control Center startup, not in Alembic. The file is not read at runtime afterwards.

Both are resumable and idempotent; rerunning them is the supported retry path.

### Enum and Type Creation

Revisions that both create an enum type and reference it must guard-create the type and reference it without recreating it, so a database built from model metadata and a migrated database converge. Do not replace a guard-create with a plain type-creating enum declaration — that fails when the model import created the type first. All DDL remains non-parameterised.

---

## Ordered Chains

Apply each chain through `alembic upgrade head`; the order below is the contract, not a suggestion.

- **Multi-tenancy:** `31c0e0bc9990` → `b4d7e1a90c2f` → `c8e2f5b17a93` → `d9f3a6c2e7b1` → `6363bb7ee8c3` → `a1f2c3d4e5b6` → `b8e4f2a6c9d1`. The chain is additive and does **not** enable tenancy: the switch is seeded off and adoption runs only when it is deliberately enabled.
- **Strict tenant isolation:** after `a7b9c1d3e5f7`: `b8c9d0e1f2a3` → `c9d0e1f2a3b4`. Before applying, record NULL-tenant row counts per affected table; after, expect zero. Adoption is idempotent and safe to re-run. Control Center must come up first against the tightened schema, then Agent Runtime, then Communication Hub.
- **Conversational durability:** `7127b840ae80` → `a7b8c9d0e1f2` → `992bbc77bf6a`.
- **Decision contracts, built-in identities, secret protection, and licensing:** `d0e1f2a3b4c5` → `e1f2a3b4c5d6` → `f2a3b4c5d6e7` → `b3c4d5e6f7a8` → `ee6af96ab191` → `c4d5e6f7a8b9` → `d5e6f7a8b9c0` → `c1d2e3f4a5b6` → `e6f7a8b9c0d1`; this batch lands on head `d1e2f3a4b5c6`. After the tier-default pair, an omitted built-in identity limit resolves to the tier default (free 5 / team 25 / enterprise 100); the earlier "null means none" rule no longer applies.
- **Platform account lifecycle:** `8f3940ed743a` → `2fa75d5b298e`. The platform email revision must land first: its `email_status` / `email_verified_at` columns and grandfathering backfill are a prerequisite for the launch, and both changes ship in the same release window. Both are additive; the reset revision sits directly on the platform email revision.

The decision-tool follow-ups (`e1f2a3b4c5d6`, `f2a3b4c5d6e7`) are status and threshold clean-ups required by the contract revision. The tier-default pair (`c4d5e6f7a8b9`, `d5e6f7a8b9c0`) is ordered: the first creates and seeds the tiers, the second aligns active licences.

---

## Rollback References

Use [rollback.md](rollback.md) for the general procedure and [rollback-change-specific.md](rollback-change-specific.md) for the capability index. The revisions above map to these capabilities:

| Revision group | Capability rollback |
|----------------|---------------------|
| `002_identity_bootstrap_models`, `49ab45b8226e` | [Identity and access](rollback/identity-and-access.md) |
| `868d278f04db` | [Identity and access — resource types](rollback/identity-and-access.md#resource-type-namespacing) |
| `31c0e0bc9990` → `b8e4f2a6c9d1`, `b8c9d0e1f2a3`, `c9d0e1f2a3b4`, `b3c4d5e6f7a8`, `c4d5e6f7a8b9`, `d5e6f7a8b9c0` | [Tenancy and licensing](rollback/tenancy-and-licensing.md) |
| `ee6af96ab191` | [Secret protection](rollback/secret-protection.md) |
| `df2225d787c5`, `7127b840ae80`, `992bbc77bf6a` | [Agent runtime and execution](rollback/agent-runtime-and-execution.md) |
| `65b29c8fcdbc` | [MCP and integrations](rollback/mcp-and-integrations.md) |
| `8f3940ed743a`, `2fa75d5b298e` | [Platform account lifecycle](rollback/platform-account-lifecycle.md) |
