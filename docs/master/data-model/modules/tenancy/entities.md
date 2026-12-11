# Tenancy — Entities

[← Data model overview](../../overview.md)

Multi-tenant core (opt-in, disabled by default via the `multi_tenancy_enabled` switch in `PlatformSetting`). The former system tenant is the **root tenant** (workspace name/address `root`, `is_root_tenant = true`): it adopts pre-existing data at migration and hosts platform staff as ordinary members with platform roles.

**Strict tenant containment — the shared-slot concept is retired:** every data-plane business entity (skills, SOPs, agent roles/identities/types, model configs, agent data/outputs/data types, decision tools, recipient groups, notification channels, scheduled jobs, tag definitions, policy grants, MCP servers/tools) belongs to **exactly one tenant**. There is no NULL-tenant "platform-shared" slot: legacy NULL-tenant rows are **adopted once into the root tenant** (idempotent one-time migration), and the `tenant IS NULL OR tenant = own` lookup pattern is removed everywhere — only exact tenant matching remains. Fail-open tenant resolution is likewise retired: an unbound context is a hard error, never a default. When multi-tenancy is disabled, everything binds to the root tenant and behavior is identical, never tenant-less.

**Platform-level entities are the deliberate exception:** `PlatformUser` (one account, many workspaces via memberships), its `EmailVerificationRequest` and `PasswordResetRequest`, `PlatformSetting`, the platform-scope `TenantDataKey` and the platform email integration family sit **above** workspaces and carry no tenant filter. A verification request's optional workspace reference is issue context only — never a query filter and never proof.

```mermaid
erDiagram
    Tenant {
        uuid id
        string name "editable unique alias (root-editable)"
        string slug "immutable unique tenant address"
        enum status "active | suspended | deleted"
        enum admin_contact_role "JIT default tenant role for first admin"
        boolean is_root_tenant "exactly one: root tenant (workspace 'root')"
        boolean is_onboarded
        string admin_contact_name
        string admin_contact_email
        datetime created_at
        datetime updated_at
    }
    PlatformUser {
        uuid id
        string sub "OIDC subject or platform-issued identifier"
        string display_name
        string email "unique; one account per address"
        string password_credential "hashed platform-issued credential; absent for federated accounts"
        enum email_status "unverified | verified — sign-in admission gate"
        datetime email_verified_at "null while unverified"
        int credential_version "account-wide session invalidation point"
        datetime password_changed_at
        datetime credential_invalidated_at
        datetime first_seen_at
        datetime last_seen_at
    }
    EmailVerificationRequest {
        uuid id
        uuid platform_user_id "owning platform account"
        uuid tenant_id "nullable issue context; SET NULL, never proof"
        string email "address being verified, copied at issue time"
        string token_digest "one-way digest; unique, never the token"
        enum status "pending | used | expired | superseded | revoked"
        enum request_source "registration | resend | operator_assisted"
        datetime expires_at
        datetime created_at
        datetime consumed_at
    }
    PasswordResetRequest {
        uuid id
        uuid platform_user_id "owning platform account; no tenant"
        string token_reference "keyed digest; unique, never the token"
        enum status "pending | consumed | expired | revoked"
        enum request_source "sign_in_self_service | resend_link | operator_assisted"
        string request_context "coarse origin context; no raw address history"
        boolean is_superseded "true once a newer request invalidated this one"
        datetime expires_at
        datetime consumed_at
        datetime revoked_at
        datetime created_at
    }
    TenantUserMembership {
        uuid id
        uuid tenant_id
        uuid user_id
        enum tenant_role "platform_admin | tenant_admin | member"
        enum status "active | suspended | removed"
        boolean is_root "immutable owner; exactly one per tenant, at most one per user"
        boolean is_default
        datetime created_at
        datetime updated_at
    }
    TenantInvitation {
        uuid id
        uuid tenant_id
        uuid invited_by_id
        string email
        enum tenant_role "tenant_admin | member"
        enum status "pending | accepted | expired | revoked"
        boolean is_single_use
        datetime expires_at
        datetime created_at
        datetime updated_at
    }
    TenantAuditEvent {
        uuid id
        uuid tenant_id "platform-level events attribute to the root tenant"
        enum event_type
        enum actor_type
        uuid actor_id
        string target_resource
        json detail
        boolean is_security_relevant
        datetime created_at
    }
    PlatformSetting {
        uuid id
        string key "e.g. multi_tenancy_enabled (default false)"
        json value
        string description
        enum category
        boolean is_tenant_agnostic
        datetime created_at
        datetime updated_at
    }
    TenantSetting {
        uuid id
        uuid tenant_id "owning tenant; one row per key"
        string key "unique per tenant (workflow_generation_model_id | optimizer_model_id | conversation_turn_resume_ttl_seconds)"
        json value "raw stored value; unusable/stale values are reported, never rewritten"
        datetime created_at
        datetime updated_at
    }
    TenantDataKey {
        uuid id
        uuid tenant_id "null = platform scope (pre-adoption / tenancy-off rows)"
        enum scope "tenant | platform"
        int key_version
        string external_key_generation
        string wrapped_key_material "wrapped only; the external key never enters the database"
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
        int total_records
        int processed_records
        int failed_records
        boolean is_dry_run
        string resume_cursor
        string last_error
        datetime started_at
        datetime completed_at
    }

    Tenant ||--o{ TenantUserMembership : "grants membership in"
    PlatformUser ||--o{ TenantUserMembership : "joins tenants via"
    PlatformUser ||--o{ EmailVerificationRequest : "requests verification of"
    PlatformUser ||--o{ PasswordResetRequest : "requests"
    Tenant |o--o{ EmailVerificationRequest : "is optional issue context for"
    Tenant ||--o{ TenantInvitation : "receives invitations for"
    TenantUserMembership ||--o{ TenantInvitation : "sends invitations"
    Tenant ||--o{ TenantAuditEvent : "records audit events for"
    Tenant ||--o{ TenantSetting : "owns configuration for"
    Tenant ||--o{ TenantDataKey : "wraps its secrets under (platform scope has no tenant)"
    Tenant ||--o{ KeyRotationRun : "requests (platform-wide runs have none)"
    TenantDataKey ||--o{ KeyRotationRun : "is renewed by"
    PlatformSetting ||..o{ Tenant : "governs tenancy mode for"
```

**Sources**: `backend/app/db/models/tenant.py`, `backend/app/db/models/tenant_membership.py`, `backend/app/db/models/tenant_invitation.py`, `backend/app/db/models/tenant_audit_event.py`, `backend/app/db/models/platform_setting.py`, `backend/app/db/models/tenant_setting.py`, `backend/app/db/models/platform_user.py`, `backend/app/db/models/email_verification_request.py`, `backend/app/db/models/password_reset_request.py`, `backend/app/db/models/tenant_data_key.py`, `backend/app/db/models/key_rotation_run.py`

**Tenant-owned secret keys:** every tenant owns **exactly one active wrapped data key**; a single extra `platform`-scope key (no tenant) protects rows that carry no tenant assignment (pre-adoption and tenancy-disabled data). Only the wrapped key is stored — the operator-held external key stays outside the database — and superseded keys become `retired`, never deleted, so ciphertext from an older generation keeps decrypting. `KeyRotationRun` is the operator-visible progress record for a renewal: a `platform_key` run re-wraps the stored data-key rows (no data movement) and a `tenant_data_key` run re-encrypts that tenant's secrets in resumable batches; at most one run is `running` per scope. **Tenant creation/adoption re-protects adopted secrets** under the adopting tenant's key generation and binding, so adopted integrations keep working and become tenant-bound. Canonical entity descriptions: [Security module](../security/entities.md).

**Two configuration stores:** `PlatformSetting` is **tenant-agnostic** (globally unique by key, e.g. `multi_tenancy_enabled`); `TenantSetting` is **tenant-scoped** (one row per tenant + key, so different tenants may hold different values for the same key). Tenant settings are always read and written within the session tenant only, and are removed with their tenant.

**Workspace resolution for settings:** a setting value always resolves for the **session tenant**. When multi-tenancy is disabled — and for context-free work such as startup and background jobs — it resolves for the **root tenant**, the default workspace. There is no second global setting to keep in sync and no cross-workspace fallback.

**Models configured per workspace:** two keys name LLM models, and both are resolved **at read time** — no resolved model is ever persisted, and a stale selection is never normalised away.

| Key | Meaning |
|---|---|
| `workflow_generation_model_id` | The workspace's single **authoring model**. Three consumers: Skill/SOP workflow generation, base implementation-plan (`AgentPlan`) generation, and optimized-plan (`OptimizedImplementationPlan`) authoring. The **agent type's runtime `model_id` never authors plans**. |
| `optimizer_model_id` | The model that powers the **optimization conversation** for a subject agent type. |

**Authoring-model selection rules:**

- The value is a **reference into the tenant's own enabled model catalogue**, not an enforced relationship — a model identifier that must appear in the tenant's `ModelConfig.enabled_models`.
- **"Not configured / re-select" is derived, never stored**: an empty value, or an identifier no longer in the enabled list (or whose provider config is disabled), is computed on read. No flag or status row exists, and the setting row is left untouched so the earlier choice stays visible.
- **No fallback model**: when the authoring model is missing or unusable, generation is unavailable — no plan is written — and the last successful plan is preserved. Nothing is ever written back into the setting.
- Only Control Center resolves these values (it alone reads PostgreSQL); Agent Runtime and Communication Hub receive model identifiers through the internal agent-context endpoint.

**Optimizer-model selection rules:**

- Resolution order at read time: an explicit `optimizer_model_id` that resolves in the enabled catalogue → the **authoring model** (`workflow_generation_model_id`) → a structured not-configured reason.
- There is deliberately **no fallback to the subject agent type's runtime model** and no first-available config; an unusable explicit selection is reported as *not enabled* rather than silently replaced or inherited.
- The fallback is derived per read — it is never written back as a second stored value, and clearing `optimizer_model_id` returns the workspace to inheriting the authoring model.
- Both keys are sibling rows in the same per-tenant store, so changing the optimizer model never mutates an agent type's runtime configuration.

**Turn-resume window:** `conversation_turn_resume_ttl_seconds` optionally overrides the platform default answerable window for a paused conversational turn (minimum 30s); the effective value is what Control Center stamps on the durable resume record and checkpoint.

**Permission containment invariant:** role and policy grants apply **only within their owning tenant**; wildcard grants (`agent::*`, `system::*`, `*::*`) are shorthand *within* one tenant's role space and never cross tenant boundaries. `platform::` grants exist **only in the root tenant's role space**, held by root-tenant members with platform roles. No customer-tenant role carries `platform::` grants; no root-tenant role addresses another tenant's business data. Root memberships (`is_root`) cannot be changed, demoted, or removed by anyone — rejected attempts are recorded as `root_protection_rejected` audit events.

| Entity | Description | Source |
|---|---|---|
| `Tenant` | Organization workspace; `name` is the editable unique alias, `slug` the immutable address; exactly one tenant has `is_root_tenant = true` (the root tenant, workspace `root`); `admin_contact_role` is the JIT default role granted to the first admin. Owns the memberships, invitations, audit trail, per-tenant settings, **its wrapped data key and rotation runs**, and **exactly one active license seeded from its plan tier at creation** | `backend/app/db/models/tenant.py` |
| `TenantUserMembership` | A user's presence in a tenant with a tenant-scoped role; `is_root` marks the immutable owner (one per tenant, at most one owned tenant per user, root implies all tenant permissions, alterations rejected and audited) | `backend/app/db/models/tenant_membership.py` |
| `TenantInvitation` | Pending user onboarding into a tenant; carries target tenant role, single-use flag, and expiry | `backend/app/db/models/tenant_invitation.py` |
| `TenantAuditEvent` | Tenant-attributed audit trail for lifecycle, registration, root-protection, licensing, quota, **platform email**, **password lifecycle** and **workspace sign-in** events; platform-level events attribute to the root tenant. No event payload ever carries a credential, token, digest, link or password | `backend/app/db/models/tenant_audit_event.py` |
| `PlatformSetting` | Tenant-agnostic platform configuration store; home of the `multi_tenancy_enabled` switch (default `false`). The platform email integration is a **first-class entity, not a setting key** — no setting value stores, points at or enables it | `backend/app/db/models/platform_setting.py` |
| `TenantSetting` | Tenant-scoped key/value configuration store; exactly one row per **(tenant, key)**, so each tenant holds its own value. Keys today: the workspace **authoring model** (`workflow_generation_model_id` — used by Skill/SOP workflow generation, base implementation plans and optimized-plan authoring), the **optimizer model** (`optimizer_model_id` — falls back to the authoring model at read time), and the optional turn-resume window (`conversation_turn_resume_ttl_seconds`). Replaced the former global `config/app.yaml` model value | `backend/app/db/models/tenant_setting.py` |
| `PlatformUser` | Tenant-agnostic real-world person; tenant presence via memberships. Platform-issued email + one-way hashed password credential for self-serve accounts (`password_credential` absent for federated accounts — federated-ness is **derived**, never stored as a flag). `email_status` is the **sign-in admission gate**; `credential_version` is the **account-wide session invalidation point** — a password reset/change is account-wide, never workspace-scoped | `backend/app/db/models/platform_user.py` |
| `EmailVerificationRequest` | Single-use, time-limited request confirming the address a platform account registered with; the mechanism behind the mandatory admission gate. Account-scoped with an **optional** workspace reference (`tenant_id`, cleared when the workspace is deleted) that is issue context only — the token remains the sole authority, and a request with no workspace derives it from the account's active membership at confirmation. Only a one-way digest of the token exists; at most one `pending` request per (account, address), a newer one superseding the earlier | `backend/app/db/models/email_verification_request.py` |
| `PasswordResetRequest` | Single-use account-recovery request; carries no tenant (membership is resolved at redemption). Only a keyed digest (`token_reference`) of the issued token exists, and completing a reset advances `credential_version`, signing the account out everywhere. Multiple requests allowed, but a newer one revokes every older pending one | `backend/app/db/models/password_reset_request.py` |

**Self-serve registration:** one all-or-nothing action creates `PlatformUser` + `Tenant` + the creator's root `TenantUserMembership` (`is_root = true`), then lands the root user in guided onboarding; a user who already owns a tenant is blocked (one owned tenant per user). The account is created `unverified` and **no session or token artifact is stored** for the pending state — the account row plus its `EmailVerificationRequest` are the whole record.

**Account email verification — a sign-in admission gate, not advisory state:**

- A platform-issued account may sign in (and reach any workspace) only when `email_status = verified`; `unverified` is refused at sign-in with an offer to resend, and grants no workspace access. Federated accounts are provider-owned and are not gated by the field.
- **Only a redeemed request admits the account.** Redeeming consumes the token (`pending → used`, `consumed_at` stamped) **and** flips `email_status` to `verified` with `email_verified_at` stamped, in one transaction; a token can never be consumed without admitting, and no stale, superseded or expired token admits.
- **One redeemable request per account and address.** A registration or resend first marks the account's earlier `pending` request(s) for that address `superseded`; resend throttling is derived from request history, with no counter entity.
- **Expiry is a fact of `expires_at`**, not a stored transition: a past-due request can no longer redeem. `used`, `superseded` and `revoked` are recorded facts; exactly one terminal state per request.
- **Non-enumerable:** the verification surface never reveals whether an address has an account or a live request — a repeat request answers identically. Terminal requests are retained as security records.
- **Grandfathering at rollout:** accounts that existed when the gate shipped were backfilled `verified` (with `email_verified_at` set); only new self-serve registrations start `unverified`.
- **Password reset never verifies:** a completed reset leaves `email_status` untouched, so an unverified account stays unadmitted.
- **The workspace reference is context, never proof:** `tenant_id` records the workspace the verification was issued for so the mail and landing page can name and continue into it; a presented token confirms the account regardless of the stored workspace, and requests issued with no workspace resolve it from the account's active membership at confirmation.

**Account-wide credential lifecycle (password reset & change):** sessions are stateless bearer credentials — no session row exists and no session entity is introduced. `credential_version` is therefore the single **invalidation point** for the whole account:

- `PasswordResetRequest` is account-scoped (no workspace reference; membership is looked up at redemption). Only a keyed digest of the token exists; the raw token appears once in the outbound mail and is never stored, logged or returned.
- A new request revokes every older `pending` one (`revoked` + `is_superseded = true`), so at most one request is redeemable at any moment; throttling is derived from request history, not stored.
- Completing a reset advances the generation and **re-mints no session** — even the session that performed the reset is invalidated; an authenticated change keeps a session minted at the new generation while every other device is refused.
- `password_changed_at` answers "when did the password last change"; `credential_invalidated_at` makes "you were signed out elsewhere" explainable.
- **Non-enumerable with one deliberate exception:** an address with no account answers exactly like a platform-issued one, while a federated-only address is told to continue with its identity provider (a documented enumeration trade-off; no reset row is created in either case).
- Token consumption and account generations are the only stored state — password-lifecycle mail evidence lives in the platform-scoped `PlatformEmailDelivery` record ([Operations](../operations/entities.md)), which stores no body, link or token.

**Workspace sign-in (no schema change):** password sign-in resolves **all** active memberships of the account, not only the owned/root one, so the client can offer a workspace chooser and continue into the chosen workspace; workspace admission still requires a role in that tenant. `TenantUserMembership` is unchanged — the resolution is behavioural.

**Account audit vocabulary:** `TenantAuditEvent` carries the platform email events (`platform_email_integration_created` / `_updated` / `_tested` / `_disabled` / `_removed`, `platform_email_verification_requested`, `platform_email_verification_completed`), the password lifecycle events (`password_reset_requested` / `_completed` / `_failed`, `password_changed`) and `workspace_sign_in`. Integration changes, test sends, disable/removal and the verification and password-lifecycle events are `is_security_relevant = true`; every payload names settings and outcomes only and never carries a credential, token, digest, link or password. Per-send evidence is the platform delivery record, not the audit trail; only an operator **test send** is audited in addition to its delivery row.

**Licensing at provisioning:** creating a tenant also seeds **one active `TenantLicense`** from the chosen tier's plan defaults (`LicenseTierDefault`, default tier `free`), so limits are explicit and editable from day one. The license entity and its resolution order (**license override → tier default**) are documented in the [Licensing & Quota module](../licensing/entities.md); plan-default edits are audited as platform events attributed to the root tenant.

**Software 3.0 script-framework tables:** `script_definitions`, `script_versions`, `verification_runs`, `fallback_events`, `repair_attempts`, `script_execution_records`, `llm_mock_recordings`, `optimized_implementation_plans`, `optimization_live_tests`, and `conversation_turn_resumes` all follow the platform `tenant_id` FK pattern (`SET NULL` on tenant delete), keeping registry, execution, live-test, and resume data tenant-scoped while never blocking tenant deletion.
