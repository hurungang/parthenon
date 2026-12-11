# Deployment Notes: Platform Email Integration

The platform gains a second, **platform-scoped** email sender beside the tenant notification channels: a singleton integration configured in platform settings, a platform-scope credential envelope, a derived four-state availability, a platform-scoped delivery record, and a test send. It is then used for self-serve registration verification and for the password-reset / password-changed mail carriage owned by `platform-user-password-reset`.

**Email verification is a hard gate in this release.** Self-serve registration still creates the account, workspace and root membership, but issues **no session**; the account starts **unverified** and can neither sign in nor use its workspace until the address is confirmed. That makes the integration an **admission dependency**: self-serve registration is offered only when the integration is configured, enabled and not known-failing, and is refused up front — with no account written — when it is not.

What changes operationally:

1. One **additive** Alembic migration: four new platform-scoped tables, two `platform_users` columns with a **grandfathering backfill**, and seven new audit-event enum values.
2. One **operator precondition** for self-serve registration: configure the integration in platform settings and prove it with a test send **before registration is usable**. Until then the gate refuses every registration. There is **no** root-tenant channel to designate and **no** channel-id platform setting.
3. One **user-visible behaviour change**: newly registered users cannot sign in until they verify; users registered before this release are grandfathered `verified` and are unaffected.
4. One **new environment variable**: `FRONTEND_BASE_URL` (default `http://localhost:5173`) builds the absolute verification and reset links.
5. One **scope fact**: everything runs in Control Center. No new service, no Agent Runtime or Communication Hub change, and tenant notification channels are untouched.

This change **supersedes** the predecessor's "designated root-tenant notification channel" design. If the predecessor's channel-designation step was prepared for this environment, it is obsolete for platform mail and must not be applied.

Key sources: [tech-spec.md](tech-spec.md) (components, API, provider seam), [architecture.md](architecture.md) (platform sender, derived availability, delivery record), [data-model.md](data-model.md) (entities, verification state), [implementation-plan.md](implementation-plan.md) (Phases 1–7).

---

## 1. Environment Variables

**One new environment variable is required:** `FRONTEND_BASE_URL`. None is removed or repurposed.

| Variable | Service | Default | Why it matters |
|---|---|---|---|
| `FRONTEND_BASE_URL` | CC | `http://localhost:5173` | Browser-facing origin used to build absolute links in platform account email — the verification link (`<FRONTEND_BASE_URL>/verify-email?token=...`) and the password-reset link. Set it to the public HTTPS origin users actually open (no trailing slash required). A wrong value produces links that point at the wrong host; the token is still issued and stored, but the user cannot follow it. |

The verification gate adds **no** feature-flag variable: whether self-serve registration is open is derived from the integration row and recorded attempts, never from an environment setting.

- All platform email configuration — provider family, sender identity, relay/API settings and the credential — is stored in the database and managed through platform settings. Nothing is read from `NOTIFICATION_*`, `NOTIFY_*` or any provider-specific environment variable.
- Provider credentials are entered by a platform admin in platform settings and stored as a **platform-scope** encrypted envelope, the same protection class as tenant credentials. No credential is placed in environment, YAML or a deployment manifest.

### Existing variables that matter (unchanged values)

| Variable | Service | Why it matters here |
|---|---|---|
| `CREDENTIAL_VAULT_KEY` | Control Center | The platform-scope credential envelope is encrypted and decrypted with the existing credential vault. Keep it stable and back it up with the database. Losing or replacing it makes the stored credential undecryptable, so every platform send fails until the credential is re-entered. |
| `TELEMETRY_*` | All services | Optional and unchanged. Platform email emits OTEL spans/metrics and structured logs through the existing telemetry pipeline; no new flag is required. |
| Log-level controls | Control Center | Optional and unchanged. No new log category needs enabling. |
| `VITE_API_BASE_URL`, `VITE_OIDC_AUTHORITY` | Web UI | Unchanged. The new screens use the existing API base and auth flow. |

### No delivery-path side configuration

- No new nginx location is required: the confirmation page is a Web UI route and the API calls use the existing `/api/` proxy.
- `FRONTEND_BASE_URL` (above) is the only new frontend-facing setting; there is no separate verification-link origin variable. Set it once on Control Center to the same public origin the Web UI is served from.
- Outbound telemetry/log flags do not affect whether mail is sent; they only affect observability of it.

---

## 2. Infrastructure Changes

**No new service, container, queue, cache, database instance, database user or database role.** The four new tables live in the existing PostgreSQL database and are reached only by Control Center; the migration runs under the existing application role and changes no grants.

**No new outbound dependency class.** Platform mail reuses the existing SMTP, SendGrid and Resend provider implementations and the operator's chosen provider account. It is a new *sender identity* over an existing dependency, not a new integration family.

### Control Center only

- The integration, its protected properties, verification requests and delivery records are read and written only inside Control Center.
- Platform mail egress leaves Control Center only. Agent Runtime and Communication Hub gain no endpoint, no credential, no key material, no trust path and no egress need.
- There is **no availability cache**: state is derived from the integration row and recorded attempts on each read, so a configuration change is visible to every Control Center worker without a restart or Redis invalidation.

### Supersedes the root-tenant channel designation

- Do **not** create or designate a special root-tenant notification channel for platform mail.
- Do **not** set a channel-id platform setting. This change adds **no** `PlatformSetting` key; the integration row itself is the configuration state.
- No tenant channel, recipient group or tenant delivery log is consulted on the platform path. Platform attempts are written to the platform-scoped delivery record, never to the tenant `NotificationLog`.

### Outbound network egress

The chosen provider must be reachable **from the Control Center container/pod**:

- SMTP relay: typically TCP 587 (STARTTLS) or 465 (implicit TLS), plus DNS.
- SendGrid / Resend: HTTPS 443.
- Verify egress from the deployed Control Center workload, not from a workstation.
- No egress rule is needed for Agent Runtime or Communication Hub for this feature.

### Behaviour worth knowing (no infrastructure change)

- A test send and every lifecycle send are **real outbound messages**. There is no sandbox mode.
- Sends are best-effort and single-attempt: no background queue and no silent retry. A failure is recorded honestly and the caller reports it.
- The integration is independent of `multi_tenancy_enabled`: platform mail works identically with tenancy on or off, and the integration is invisible to tenants.
- Tenant notification channels, recipient groups and the tenant delivery log are deliberately unchanged.
- **Email is required for self-serve onboarding.** Without a working integration the product still deploys and existing/federated users can sign in, but self-serve registration is refused (nothing written) and newly registered unverified accounts cannot sign in. Only the email-dependent surfaces degrade — visibly and honestly.

---

## 3. Migration Steps

The migration is `8f3940ed743a` and must be applied **before** the password-reset migration `2fa75d5b298e`. It is **additive and backward compatible**. It creates four tables, adds two columns to `platform_users`, and adds enum values; it drops, renames and narrows nothing.

### Phase A — Pre-deploy

1. Confirm this change's metadata declares `has_db_changes: true` (`.change.yaml` does) and that the change name matches the release being promoted.
2. Take a full PostgreSQL backup and verify it restores into a scratch database.
3. Record the current revision with Alembic (`current` from `backend/`) and note the newest file under `backend/alembic/versions/`; this is the rollback baseline.
4. Review the generated migration against this checklist:
   - correct `down_revision` chain and a single head;
   - the four new tables: platform email integration, its per-key properties, the platform delivery record, and email verification requests;
   - the singleton uniqueness guard on the integration, one value per `(integration, key)`, unique verification token digest, and at most one pending verification request per account/address;
   - the delivery record's integration reference is nullable with `ON DELETE SET NULL`, and property rows cascade-delete with the integration; no message body, subject, link, token or credential column exists anywhere;
   - the two `platform_users` columns: `email_status` (non-null, default unverified) and nullable `email_verified_at`, followed by the **grandfathering backfill** that marks every account existing at migration time as verified. **This backfill is mandatory: without it the sign-in gate would lock out every existing platform user the moment the release goes live.** New rows must still default to unverified, so only the explicit backfill touches pre-existing accounts.
   - the seven audit-event values are appended to the existing audit enum, with no existing value changed;
   - new enum types are created and referenced with `postgresql.ENUM(..., create_type=False)` in the migration, and existing enum changes use unparameterized DDL — **string-format DDL only**, never parameterized statements;
   - no destructive change to tenant notification tables;
   - a reversible `downgrade()` that drops the four tables and the two columns (the appended enum values cannot be removed by PostgreSQL, so that part is a safe no-op).
5. On a scratch database, run the downgrade/re-upgrade round trip and confirm pre-existing accounts come back **verified** (the backfill) while a newly inserted row defaults to **unverified**.
6. Set `FRONTEND_BASE_URL` on Control Center to the public Web UI origin the verification link must point at (§1).

### Phase B — Apply and deploy (ordered)

**Order is binding:** back up → deploy/migrate → deploy Control Center and Web UI → **configure the integration and complete a successful test** → registration opens → end-to-end verification. Registration stays closed until the integration is configured and enabled, and must not be relied on until the test succeeds.

1. **Back up** per Phase A if not already done, and confirm the restore point is recorded.
2. **Deploy the new Control Center build** to the environment but keep it out of service (stopped or scaled to zero) so no request reaches schema-dependent code before the migration is applied.
3. From `backend/`, apply migrations to head with `python -m alembic upgrade head`. This revision (`8f3940ed743a`) is a prerequisite for the password-reset revision `2fa75d5b298e`; apply this one first if they ship together.
4. Verify with `python -m alembic current` that the new revision is head.
5. Verify the schema result on the live database: the four tables exist; `platform_users` has both columns; **every existing account reads verified** (the backfill) while the column default for future rows is unverified; the audit enum has the seven new values; no existing object was dropped. Spot-check at least one known pre-existing platform account: it must be verified, or that user will be locked out at sign-in.
6. **Restart backend services** through the sanctioned tooling so Control Center, Agent Runtime and Communication Hub start cleanly with certificates bootstrapped:
   - Windows: `.\parthenon.ps1 restart -Services backend -Force`
   - macOS: `./scripts/restart-backend.sh`
   Start order is Control Center first, then Agent Runtime, then Communication Hub; the latter two need Control Center for certificate bootstrap. Agent Runtime and Communication Hub have no code change and restart for consistency only.
7. **Deploy the Web UI** last: the new platform settings card, check-email screen, verification result page and availability notice call the new endpoints, so shipping it earlier only produces failing pages.
8. Confirm startup: all services healthy; `backend/logs/control-center.log` shows no schema or migration errors. A 500 on a platform settings or auth endpoint is almost always an unapplied migration.
9. **Operator configures the integration and sends a test** (requires a root-tenant member with platform settings manage): Platform Settings → Platform Email → choose provider family, sender identity and provider fields, enter the credential, save, then send a test to an address the operator controls. The result must be **delivered** (or the provider's failure reason resolved and the test re-run) before registration may be relied on.
10. **Confirm the gate is open** only after step 9: with the integration configured, enabled and not known-failing, the registration form becomes available. If the integration is absent, disabled or failing, self-serve registration is **refused up front with one honest message for every visitor and no account is written** — this is the expected closed state, not a defect.
11. **Verify** with the checks below.

### Phase C — Post-deploy verification

1. **Not configured** — before any integration exists, the settings surface says not configured, the registration form is unavailable with one honest message for every visitor (and creates nothing), and reset shows the corresponding unavailable message.
2. **Configured, not verified** — after save, state is configured but not yet verified; the credential shows only a *configured* indicator; reopening pre-populates non-secret values and leaves the credential blank. The registration gate is open in this state, because the integration is configured, enabled and not known-failing.
3. **Working** — a successful test send moves state to working with the last-test time and a delivery row with consumer `test_send`.
4. **Registration (gate open)** — a new self-registering visitor gets the account, workspace and root membership, but **no session**; the account is unverified, a verification attempt is recorded, and the response states the true outcome (sent, unconfirmed or unavailable) without ever claiming a send that failed. The user is directed to check their email.
5. **Unverified sign-in is refused** — signing in with the correct password for an unverified account returns the distinct **email-not-verified** outcome with a resend action and **no session or workspace access**; a wrong password still returns the generic auth failure.
6. **Existing accounts are unaffected** — an account that predates the release signs in immediately after deploy, proving the grandfathering backfill; it is never shown a verification prompt.
7. **Verification** — a valid link marks the address verified and enables sign-in; a second open reports already verified; expired, used and superseded links are refused distinctly with a route to resend.
8. **Reset carriage** — a reset request for a platform account produces one `password_reset` delivery row and no tenant channel read; the confirmation is identical for known and unknown addresses; the password-changed notice is recorded as `password_changed` and never blocks the change.
9. **Disable / remove closes registration** — disable keeps configuration and credential while derived state reads not configured and self-serve registration is refused; remove destroys the credential, returns to not configured, leaves historical delivery rows readable, and likewise closes registration.
10. **Route ordering** — the integration read resolves the integration view, not a setting-by-key 404, proving the email-integration router is registered before the generic platform settings router.
11. **Permissions** — a tenant administrator can neither see nor read or change the integration and learns nothing about its configuration.
12. **No leakage** — grep Control Center logs and platform settings responses for any credential value, fragment, length, message body, verification link, raw token or digest: all must be absent.
13. **Unaffected surfaces** — tenant notification channels, recipient groups and the tenant delivery log behave exactly as before; Agent Runtime and Communication Hub show no new events.
14. **Gate degradation** — with the integration absent, disabled or failing, self-serve registration is refused up front (nothing written) and existing unverified accounts remain unable to sign in; existing verified accounts and OIDC-federated sign-in are unaffected. With it configured and not known-failing, registration is offered and the unverified sign-in refusal behaves as in item 5.

---

## 4. Rollback Procedure

Rollback is **code-only by default**. The schema is additive, so the previous build runs unchanged against the new tables and columns. Rolling back the code also **removes the verification gate** (and the registration precondition with it); rolling back the schema additionally erases verification state and evidence.

### Level 1 — Code-only rollback (recommended)

Trigger: the integration or verification behaves incorrectly and the release must be withdrawn while keeping data.

1. **Disable the integration** in platform settings. Send nothing while the incident is investigated; keep the configuration for a re-enable. Do not remove the integration — removal destroys the credential.
2. **Stop relying on platform mail.** With the integration disabled, verification and reset mail are unavailable, so **self-serve registration closes automatically** (refused up front, nothing written) and any newly registered unverified account cannot sign in. Existing verified accounts and OIDC-federated sign-in continue. Tell support that this is the expected consequence of disabling mail, not an outage of the product.
3. **Redeploy the previous Control Center and Web UI** together. Leave Agent Runtime and Communication Hub as they are; they have no change.
4. Leave the migration applied. `alembic current` stays at the new head; the previous code ignores the new tables and columns.
5. Consequences to state plainly:
   - **the gate disappears with the old code**: registration no longer requires a working integration and newly registered accounts are neither blocked nor prompted, so the "verify before sign-in" behaviour ends at rollback;
   - the verification endpoints no longer exist in the old build, so any mailed verification link fails;
   - reset mail returns to whatever the previous build supported (the obsolete channel designation, or no reset mail at all), so reset delivery must be re-checked after rollback;
   - registration returns to its previous behaviour and the check-email screen and unverified sign-in refusal disappear with the old UI;
   - verification requests and platform delivery records may still exist in the database (they are not deleted by a code-only rollback); the old build ignores them, and they remain support/security evidence for the incident;
   - accounts already marked verified keep that fact in the database but the old build does not read it.
6. Verify sign-in, self-serve registration, OIDC sign-in, tenant channels and the rest of the product behave as before; confirm `alembic current` still reports the new head.

### Level 2 — Schema rollback (only when the new objects must be removed)

Trigger: the change is abandoned, not merely withdrawn.

1. Roll back code first (Level 1) so nothing writes to the objects about to be dropped.
2. **Export before downgrading.** The platform delivery record is the support evidence for every platform attempt, and the verification requests are the security record of issued and consumed links. Both are lost on downgrade and have no other copy. Export them, together with the integration's non-secret view (never its credential), for the incident record.
3. Confirm the new tables are safe to drop and that no verification or password data must be retained for audit. If either is required, stop — do not downgrade.
4. Downgrade one revision (`alembic downgrade -1`) and confirm `alembic current` reports the prior revision.
5. What is lost, precisely:
   - the platform integration, its properties and therefore the credential envelope — mail stops until a new integration is configured;
   - all platform delivery records — "did it send, and why not?" becomes unanswerable for the whole window;
   - all verification requests — outstanding links become unusable and unrecoverable;
   - both `platform_users` columns — verification state and verified time disappear. If the change is later reapplied, the grandfathering backfill marks **every** existing account verified, including accounts that registered during the rolled-back window. Those accounts were gated (unable to sign in) while the new gate was live, so reapply admits them without ever confirming their address. Record them before downgrading and review after reapply.
6. Appended enum values cannot be removed by PostgreSQL; that part of the downgrade is a no-op and is safe because old code ignores unknown values.
7. Password-reset tables, tokens, credential version and session-invalidation fields are owned by `platform-user-password-reset` and are **not** touched by this downgrade.
8. Verify sign-in and registration still work (registration without the gate, as before), the Web UI renders normally, and tenant notification channels are unaffected.

### Not rolled back by either level

- Tenant notification channels, recipient groups and the tenant delivery log — untouched by this change and untouched by rollback.
- Audit events and settings written during the window. Restoring the Phase A backup reverts **all** data to that point and is a last resort only.
- Any data owned by the predecessor reset/change flow.

---

## 5. Master Deployment Update Instructions

When this change is applied to master, update `docs/master/deployment/` as follows.

| File | Add |
|---|---|
| `services.md` | Extend the Control Center responsibility bullet: owns the platform email integration, its platform-scope credential, the platform mail dispatch path, the platform delivery record, and the two admission gates (registration availability and sign-in email verification). Reuses the existing SMTP/SendGrid/Resend providers with no channel row and no recipient group. State explicitly: **self-serve registration is offered only when the integration is configured, enabled and not known-failing, and is refused before any write otherwise**; a platform-issued account cannot sign in until verified. Also state: no new service, no new port, no new database user/role, no new outbound dependency class, and Agent Runtime / Communication Hub unchanged. |
| `environment-variables.md` | Add a short "Platform email integration" note under the Notification Service / Notification Channels area: the only new variable is **`FRONTEND_BASE_URL`** (browser-facing origin used to build verification and reset links; default `http://localhost:5173`, no trailing slash required); all other configuration is database-backed and encrypted; the credential is managed in platform settings; `CREDENTIAL_VAULT_KEY` must remain stable and backed up; the `NOTIFICATION_SMTP_*` / `NOTIFY_*` fallbacks are not read by this path. State the gate consequence: a missing or failing integration **closes self-serve registration** and blocks unverified sign-in, while existing verified and OIDC-federated users are unaffected. Add the Control Center-only egress requirement (SMTP 587/465 or HTTPS 443). |
| `database-migrations.md` | Append the new revision row (four tables created; two `platform_users` columns added with a grandfathering backfill; seven audit enum values added) and a Notes bullet: additive and backward compatible; **the backfill is mandatory because the sign-in gate would otherwise lock out every existing platform user**; new rows still default to unverified; `downgrade()` drops the four tables and two columns and is a no-op for appended enum values; platform delivery and verification rows are support/security evidence and must be exported before any downgrade; only Control Center touches the new objects; tenant notification tables are untouched. |
| `operational-runbooks.md` | Add the next numbered runbook, "Platform Email Integration — Configure, Test and Triage". Make the precondition explicit: **configure the integration and complete a successful test before self-serve registration is enabled/relied on**; while it is absent, disabled or failing, registration is refused up front and unverified users cannot sign in. Include reading the four-state availability, disable vs remove (both close registration), identifying route shadowing, diagnosing an existing-user lockout after upgrade (backfill), and what to tell a user who cannot sign in because their email is unverified. Link to the operations runbook rather than duplicating support messaging. |
| `first-time-deployment.md` | Add a **required** post-bootstrap step after the platform is reachable: open Platform Settings, configure the platform email integration for the chosen provider, send a test, and confirm the derived state becomes working. Unlike a purely optional integration, **self-serve registration is gated on it**: registration is refused for every visitor while the integration is absent, disabled or failing, and newly registered unverified users cannot sign in. State that existing verified accounts and OIDC-federated sign-in are unaffected if the step is deferred, but self-serve onboarding is not available. |
| `configuration-files.md` | One line in the appropriate section: this integration has **no** configuration file, environment block, bind-mount or ConfigMap; it is configured once in platform settings and stored encrypted in the database. |
| `rollback-change-specific.md` and `rollback.md` | Add a "Change-Specific Rollback: Platform Email Integration" section using §4 and add its row to the Change-Specific Rollbacks index table: disable first (which closes registration), code-only rollback (the gate disappears with the old code; verification requests and delivery records may remain), optional schema downgrade with the delivery/verification export prerequisite. |
| `README.md` | Add a "Platform Email Integration Rollout Order" section mirroring §3: pre-flight/backup → migrate → deploy Control Center → restart backend → deploy Web UI → **configure the integration and complete a successful test send (registration precondition)** → registration opens → end-to-end verification → watch delivery outcomes. Note that tenant channels are unchanged, that platform email is configured once at the platform level, and that registration is refused up front until the integration is configured, enabled and proven. |

Do not add a new "email service" deployment page: email remains an operator-configured outbound dependency of Control Center. It is optional for the platform as a whole (deploy, existing accounts and OIDC sign-in work without it) but **mandatory for self-serve onboarding** — registration is closed and unverified accounts cannot sign in until it can send.
