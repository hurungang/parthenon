# Deployment Notes: Platform User Password Reset & Change

Self-service password reset and signed-in password change for **platform-issued accounts**, shipped inside Control Center and the Web UI. The release adds **no service, no new datastore, no queue, and no new email capability**: account-lifecycle mail rides the notification dispatch that already exists (SMTP / SendGrid / Resend providers, encrypted channel properties, immutable per-attempt delivery records).

What changes operationally:

1. One **additive** Alembic migration (new reset-request table, three `platform_users` columns, two enum extensions).
2. One **operator obligation**: designate a **platform-level (root-tenant) email channel** for account-lifecycle mail, because reset requests arrive before sign-in and an account is tenant-independent.
3. One **deploy-order coupling**: Communication Hub's platform-token check is delegated to a new Control Center internal route, so Control Center must be live before Communication Hub.

Key sources: [tech-spec.md](tech-spec.md) (components, API, mail dispatch reuse), [architecture.md](architecture.md) (platform-level mail rule, token-generation invalidation), [implementation-plan.md](implementation-plan.md) (tasks 1.6, 3.2, 3.3, 4.1), [data-model.md](data-model.md) (reset request, credential generation).

---

## 1. Environment Variables

**No new environment variable is required by this change.** No variable is removed or repurposed either.

### Email credentials are database-backed — verified in code, not environment-driven

The notification subsystem reads **no** environment configuration for provider credentials. Each send loads the channel's `ChannelProperty` rows and decrypts them with the credential vault (`backend/app/services/notifications/notification_service.py`, `providers/smtp.py`, `providers/sendgrid.py`, `providers/resend.py`):

| Provider | Credentials come from channel properties |
|---|---|
| SMTP | `smtp_host`, `smtp_port`, `smtp_username`, `smtp_password`, `from_address`, `use_tls` |
| SendGrid | `api_key`, `from_address`, `from_name` |
| Resend | `api_key`, `from_address` |

Consequences for the operator:

- Configuring `NOTIFICATION_SMTP_*`, `NOTIFY_SMTP_*`, `NOTIFICATION_EMAIL_API_KEY`, `NOTIFY_SLACK_WEBHOOK_URL` etc. has **no effect** on this flow. Those rows in `environment-variables.md` describe fallback defaults that the current code does not read; treat them as historical documentation, not a configuration path. Do not add them expecting password mail to start working.
- Provider credentials are entered through the Notifications UI (`ChannelFormDialog` behind `/notifications` → Channels) or the notifications API, and are stored encrypted.

### Existing variable that this change makes more important (unchanged value)

| Variable | Service | Why it now matters |
|---|---|---|
| `CREDENTIAL_VAULT_KEY` | CC | Every channel property is AES-256-GCM encrypted with it (`backend/app/core/credential_vault.py`). Rotating or losing it makes stored channel credentials undecryptable, so every send — now including password-reset and password-changed mail — fails. Keep it stable; back it up with the database. |

### Frontend and edge configuration

- No frontend environment variable changes. `VITE_API_BASE_URL` / `VITE_OIDC_AUTHORITY` stay as they are.
- No nginx change: `/api/` is already proxied and the Web UI is a single-page app, so `/forgot-password` and `/reset-password` resolve without new server blocks or rewrite rules.

### One configuration point to confirm at implementation

The reset email must contain an absolute link to the deployed **public Web UI origin** (the origin users open the sign-in page on). The change introduces no dedicated variable for it. Confirm during implementation which existing deployment value supplies that origin; if a new variable is added, record it in this section before release. In local development the origin is the Vite dev-server origin; in production it is the public HTTPS origin served through nginx.

---

## 2. Infrastructure Changes

**No new service, container, database, queue, or external dependency class.** Topology, ports, start order, and the CC-only database rule are unchanged. The notification dispatch that this change uses already exists and is already optional.

### Required operator action: designate a platform-level (root-tenant) account-lifecycle email channel

This is the only new operator obligation. It is not optional for a working reset flow.

Why platform-level: a reset request arrives **before any authentication**, and a platform account is **tenant-independent** (one account can hold memberships in several workspaces). Mail therefore cannot be resolved from the caller's tenant or from a tenant-scoped recipient group. The send path resolves a channel named by a **platform setting** and validates that it belongs to the **root tenant** — `backend/app/services/tenancy/root_tenant.py` (`ROOT_TENANT_SLUG = "root"`). A tenant-scoped channel designation is refused, and a missing or invalid designation degrades to "email unavailable" — never to "use a tenant channel".

Steps:

1. Ensure a working email channel exists **in the root workspace**: Notifications → Channels → create an SMTP, SendGrid, or Resend channel with valid credentials and sender address; use the channel test action (`POST /api/v1/notifications/channels/{channel_id}/test`) to prove the credentials work before proceeding.
2. Read the channel's id from the channel list.
3. Designate it by writing the platform setting `account_lifecycle_email_channel_id` via `PUT /api/v1/platform/settings/account_lifecycle_email_channel_id` as a platform administrator. The exact key string is fixed in code (`ACCOUNT_LIFECYCLE_EMAIL_CHANNEL_KEY` in `backend/app/services/tenancy/platform_account_mail_service.py`) — confirm it matches the shipped build. Write validation rejects a channel that does not exist, is not root-tenant-owned, is inactive, or is not an email type.
4. Do not create a second, special-purpose mail path. The designation points at an ordinary notification channel.

Notes:

- In a single-tenant deployment (tenancy switch off) the platform's one tenant is the root tenant, so the existing channel is already root-owned and can be designated directly. That still requires the explicit setting — nothing is designated by default.
- Multi-replica deployments: the platform-settings cache is invalidated across workers over Redis pub/sub, so the new designation takes effect on all Control Center workers without a restart. Confirm via the capability probe (below) rather than assuming.
- If the designated channel is later deactivated, deleted, or has its credentials broken, password mail degrades to `unavailable`/`failed` and the UI says so. Re-designate or repair the channel.

### Outbound network egress

Password mail needs the same egress the notification feature already required: SMTP (typically 587/465) or HTTPS 443 to the provider API. No new firewall class is introduced, but this path is now on sign-in recovery, so verify egress from the Control Center container/pod rather than assuming it from a workstation.

### Throttling behaviour worth knowing (no infrastructure change)

Per-source reset throttling uses slowapi's in-process limiter (`backend/app/main.py`) plus an in-process sliding window, mirroring the existing registration path. There is no shared counter store: with **N** Control Center replicas, the effective per-IP limit is approximately **N ×** the configured value. Per-account throttling is derived from existing request rows and is therefore consistent across replicas. No new dependency is introduced; size the limit with replica count in mind.

### Internal API allowlist

Communication Hub now calls a new Control Center internal route under `/internal/auth` to validate platform-issued tokens (no database access is added to the hub). That route must be present in the Communication Hub allowlist shipped in `backend/app/api/deps.py`. Under `INTERNAL_API_POLICY_MODE=enforce`, a missing allowlist entry fails closed with 403 and platform-account MCP access breaks — verify after deploy (§3 Phase D). This is a code-level list, not operator configuration.

### Optional capability, mandatory honesty

Nothing in this release requires email to be configured in order to deploy, sign in through OIDC, register, or use the product. Absent email, only the email-dependent steps degrade, and they must report `unavailable` rather than success. The administrator fallback for a locked-out user is a runbook obligation (§5, `operational-runbooks.md`).

---

## 3. Migration Steps

Ordered and verifiable. The migration is **additive and backward compatible**: it creates a new table, adds columns with a non-null default to `platform_users`, and extends two PostgreSQL enums. Nothing is dropped, renamed, or made non-nullable in a way that breaks the previous code.

### Phase A — Pre-deploy

- Confirm this change's metadata declares database changes. Note: the repository's `.change.yaml` currently names a **different** change (`cc-assistant-management-tool-coverage`) and must not be relied on for this release — confirm the change registration before promoting.
- Take a full PostgreSQL backup and verify it restores into a scratch database.
- Record the current revision with Alembic `current` and note the newest revision file under `backend/alembic/versions/`; this is the rollback baseline.
- Review the generated migration in `backend/alembic/versions/` before applying:
  - correct `down_revision` chain;
  - new reset-request table (owner, digest-only token reference, status, source, supersede flag, expiry, terminal timestamps) with **no plaintext-token column**;
  - three `platform_users` columns: `credential_version` (non-null, default `0` so existing rows keep validating), `password_changed_at` (nullable), `credential_invalidated_at` (nullable);
  - the two enum extensions add **values only** (`tenant_audit_event_type_enum`: reset requested/completed/failed and password changed; `source_type_enum`: password reset/password changed) using `ALTER TYPE … ADD VALUE` — the same additive pattern used by the existing `intervene_request_*` values;
  - any new enum types are guard-created and referenced with `create_type=False` (see the enum caveat in `AGENTS.md`);
  - no parameterised DDL, and a reversible `downgrade()`.
- Have the root-tenant email channel ready (§2) if the end-to-end verification is expected to send real mail in this deployment window.

### Phase B — Migrate, then deploy (migration strictly before application)

1. Apply migrations to head (Alembic `upgrade head`) **before** any new build starts serving.
2. Verify with Alembic `current` that the database reports the new revision as head.
3. Verify the schema result on the live database: the reset-request table exists; the three `platform_users` columns exist with `credential_version` defaulting to `0`; no existing object was dropped.
4. Deploy in the mandatory order **Control Center → Agent Runtime → Communication Hub → Web UI**:
   - Control Center first: it owns the schema, the reset/change endpoints, the public path allowlist, the mail path, and the new internal validation route.
   - Communication Hub **only after** Control Center: its `/mcp*` platform-token check now delegates the credential-generation comparison to Control Center. A new hub against an old Control Center gets 404/401 on that call and refuses platform-account MCP requests.
   - Agent Runtime has no code change in this release; it restarts with the backend set for consistency only.
   - Web UI last: the new pages call the new endpoints, so shipping it earlier only produces failing pages, not broken sign-in.
5. Restart via the sanctioned tooling — Windows: `.\parthenon.ps1 restart -Services backend -Force`; macOS: `./scripts/restart-backend.sh`. Do not run uvicorn or Vite servers directly.
6. Verify startup: all services healthy; `backend/logs/control-center.log` shows no migration/schema errors; a 500 on a password endpoint is almost always an unapplied migration.

### Phase C — Designate and confirm the mail channel

- Set `account_lifecycle_email_channel_id` (§2) if not already set for this environment. An invalid write is rejected with a clear message — read it rather than retrying blindly.
- Confirm the capability read reflects it: `GET /api/v1/auth/password-reset/capability` (public, no token) reports email availability and the reset-link lifetime (30 minutes). It carries no account data, so it is safe to call unauthenticated.

### Phase D — End-to-end verification

Run these against the deployed stack, in this order:

1. **Capability** — the public probe reports email available and the expected link lifetime.
2. **Known platform account** — request a reset; the response is the neutral acknowledgement; the email arrives; exactly one delivery record exists with status `delivered` and a **redacted body containing no link and no token**; a `password_reset_requested` audit row exists.
3. **Unknown address** — the response status and body are identical to step 2; no request row, no delivery record, no mail.
4. **Federated-only address** — the response is the documented "continue with your identity provider" code and no request row is created (the one accepted disclosure).
5. **Redemption** — open the link and set a new password: success returns no session; the new password signs in; the old password is refused; a token captured before the reset now gets 401 on a protected endpoint; the same link redeemed again is refused as consumed; a newer request supersedes the older link, and an expired link is refused with an expiry reason.
6. **Signed-in change** — change the password while signed in: this session stays valid with the returned token; a token captured earlier from another device now gets 401; the change notice is attempted and its real delivery outcome is reported; a wrong current password returns a 400-level refusal (not 401, which the frontend treats as session expiry).
7. **Throttling** — a rapid burst from one source produces 429 with a retry hint; a rapid burst for one account produces the neutral response with no second mail and no second row.
8. **No secret leakage** — grep the Control Center log and the notification delivery records for the raw token, the reset link, and the digest: all must be absent. The only stored pointer is the request row's digest.
9. **Hub path (when `CH_MCP_PROTOCOL_SERVER_ENABLED=true`)** — with `INTERNAL_API_POLICY_MODE=enforce`, confirm a platform-account token still authenticates on the hub's `/mcp` surface, and a token minted before a reset is refused (this proves the new internal route is allowlisted and the generation check is effective).

---

## 4. Rollback Procedure

Rollback is **code-only by default**. The schema is additive, so the previous build runs unchanged against the new table, columns, and enum values. Choose between the two levels below and state which one was taken.

### Level 1 — Code-only rollback (recommended)

Trigger: reset/change behaves incorrectly, or the release must be withdrawn while keeping data.

1. Revert Control Center, Communication Hub, and Web UI **together** to the previous known-good build. Agent Runtime needs no revert (no change in this release) but is restarted with the backend set.
2. Order is the reverse of deploy: **Web UI and Communication Hub first, Control Center last**. Never leave a new Communication Hub paired with a reverted Control Center — the hub's new internal validation call would 404 and platform-account MCP access would fail closed.
3. Leave the migration applied. `alembic current` stays at the new head; the previous code ignores the extra table, columns, and enum values. Platform tokens minted by the new build carry an extra credential-generation claim that the previous build ignores, so they keep validating.
4. Terminate outstanding reset links by behaviour, not by schema: the reset/change endpoints no longer exist after revert, so any mailed link simply fails. Expect a support spike; use the administrator fallback (§5).
5. Record the security caveat: the previous build does **not** compare credential generations, so a reset performed during the new-build window no longer forces sign-out of other sessions, and previously invalidated platform tokens validate again until they expire (platform tokens are HS256-signed with the `SECRET_KEY` signing secret and live **8 hours**). If immediate account-wide sign-out is required, rotate `SECRET_KEY` as a maintenance action — it also signs out super-admin sessions and is documented under a different name (`PLATFORM_API_SECRET_KEY`) in `environment-variables.md`, so confirm the variable actually set on the containers before acting, and schedule it deliberately rather than mid-incident.
6. Verify with the §3 Phase D checks that apply without the new endpoints (capability probe is gone; sign-in, OIDC, and the rest of the product must behave as before), and confirm `alembic current` still reports the new head.

### Level 2 — Schema rollback (only when the new objects must be removed)

Trigger: the change is abandoned, not merely withdrawn.

1. Roll back code first (Level 1) so nothing writes to the objects about to be dropped.
2. Export the reset-request rows before downgrading. They are the security record of issued, consumed, expired, and revoked reset attempts; the downgrade destroys them and there is no other copy.
3. Downgrade one revision (Alembic `downgrade -1`) and confirm `alembic current` reports the prior revision.
4. What is lost, precisely:
   - the reset-request table and its rows — every outstanding and historical link becomes unusable and unrecoverable;
   - the three `platform_users` columns, including `credential_invalidated_at` / `password_changed_at` history. Passwords already changed during the window **stay changed** (the hashed credential lives in `password_credential`) — only the generation and the timestamps disappear;
   - the added enum values cannot be removed by PostgreSQL, so those parts of the downgrade are effectively no-ops. That is safe: previous code ignores unknown enum values.
5. Because generations are gone, all sessions are once again validated on signature and expiry only — the same caveat as Level 1 step 5, including the 8-hour platform-token lifetime and the `SECRET_KEY` rotation option.
6. Verify: sign-in, OIDC sign-in, notification channels, and the Web UI render normally; `alembic current` matches the recorded baseline.

### Not rolled back by either level

- Platform credentials replaced during the window (by design — the user's chosen password persists).
- Audit events, delivery records, and settings written during the window. Restoring the Phase A backup reverts **all** data to that point, not just this change's objects, and is a last resort only.

---

## 5. Master Deployment Update Instructions

When this change is applied to master, update `docs/master/deployment/` as follows.

- **`environment-variables.md`** — add a short "Account-lifecycle email (platform password reset)" note under the Notification Service / Notification Channels area: **no new variable**; provider credentials are stored encrypted per channel in the database and decrypted with `CREDENTIAL_VAULT_KEY`; state that the `NOTIFICATION_SMTP_*` / `NOTIFY_SMTP_*` rows are not read by the current notification code and must not be presented as the way to configure this flow; state that a missing or invalid designated channel produces the visible "email unavailable" outcome rather than a failure at sign-in.
- **`services.md`** — extend the Control Center role text: the **existing** notification dispatch is now on the password-lifecycle path, and CC additionally exposes an internal platform-token validation route used by Communication Hub (which still has no database access). Add **no** new service row, no new port, and no new dependency class; keep the three-service and CC-only-database rules unchanged.
- **`database-migrations.md`** — append the new revision to the Migration History table (revision id, description, tables: reset-request table created, `platform_users` columns added, two enum value sets added) and add a Notes bullet: additive and backward compatible; `downgrade()` drops the reset-request table and the three columns and is a no-op for the added enum values; reset-request rows are audit-value security records and must be exported before any downgrade; only Control Center touches the new objects.
- **`operational-runbooks.md`** — add the next numbered runbook (the file currently ends at §12, Mid-Turn Restart and Failover): "Account-Lifecycle Email and Locked-Out User Fallback" — how to designate/repair/re-designate the channel, how to read the capability probe, how to triage `unavailable` vs `failed` from the delivery record and provider error, and the **documented administrator fallback** for a locked-out platform user when email cannot be delivered.
- **`rollback-change-specific.md`** — add "Change-Specific Rollback: Platform User Password Reset & Change" using this document's §4: trigger conditions, Level 1 code-only rollback in reverse deploy order (CH/UI before CC), the credential-generation caveat and 8-hour token lifetime, Level 2 schema downgrade with the reset-request export prerequisite, and guardrails (never pair a new CH with a reverted CC; keep `CREDENTIAL_VAULT_KEY` stable).
- **`rollback.md`** — add the new row to the Change-Specific Rollbacks index table so the procedure is discoverable.
- **`README.md`** — add a "Platform Account Lifecycle Rollout Order" section mirroring §3: pre-flight/backup → migrate → deploy CC → CH → UI → designate the root-tenant channel → end-to-end verification → watch delivery outcomes for one day; plus a one-line pointer that the existing notification dispatch is on the password-lifecycle path and that password mail is platform-level, never tenant-scoped.
- **`first-time-deployment.md`** — add an optional post-bootstrap step after the platform is reachable: create a root-workspace email channel, test it, designate it as `account_lifecycle_email_channel_id`, and confirm the public capability probe. Mark it optional in the sense that the product starts without it, and explicit that password reset remains unavailable until it is done.
- **Do not** add new files for a "notification service" deployment: `first-time-deployment.md` and `services.md` must continue to describe email as an optional, operator-configured outbound dependency of Control Center.
