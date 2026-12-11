# Operational Runbooks — Deployment

Targeted runbooks for specific operational tasks within a running Parthenon deployment. Each runbook is self-contained and references the broader deployment context in [first-time-deployment.md](first-time-deployment.md) and [rollback.md](rollback.md) where needed.

---

## 1. Permission Engine Rollout Pattern (Audit → Enforce)

This is the **standard procedure** for any future change that modifies the auth middleware or the Permission Engine. The `user-permission-management` change (2026-04-25) is the precedent.

### When to use this pattern

Apply this pattern whenever a deployment:
- Modifies `backend/app/middleware/` auth middleware
- Changes the Permission Engine evaluation logic in `backend/app/services/`
- Adds, removes, or restructures `policy_statements`, `roles`, or `groups` records
- Introduces new protected routes or changes existing route permission requirements

### Phase 1 — Audit Mode Deploy

Deploy the new backend with the Permission Engine in **audit mode**. In audit mode the engine evaluates every authorization request, logs the decision (allow or deny) to the application log and telemetry pipeline, and proceeds regardless of outcome — no requests are rejected.

Confirm audit mode is active by checking the startup log for `permission_engine_mode=audit`. Authorization evaluation log entries will appear under a structured log key that distinguishes audit decisions from enforcement decisions.

### Phase 2 — Verify Audit Decisions

Monitor the permission audit logs over a representative activity window (minimum: 30 minutes of normal production traffic, or a full regression test run in staging). Verify that every user and action observed produces an **allow** decision in the audit log.

A deny decision in audit mode indicates either a missing role assignment or a policy misconfiguration. Investigate and resolve by assigning affected users to appropriate roles (via the `/permissions` UI or the seeding script) or by correcting the relevant policy statements. Re-verify after each correction. Do not advance to Phase 3 until all known user types produce exclusively allow decisions.

### Phase 3 — Enforce Mode Activation

Switch the Permission Engine to **enforce mode** via the standard deployment mechanism for the active environment (environment variable, ConfigMap update, or rolling restart — see the runbook in §2 below). In enforce mode, requests that do not match an allow policy are rejected with HTTP 403.

Immediately after switching:
- Confirm the platform admin can log in and access all `/permissions` sub-pages
- Confirm a non-admin user can access their permitted modules and receives 403 outside their role
- Confirm the `/health` endpoint returns 200
- Confirm no elevated error rates appear in the observability dashboard

Monitor for at least 15 minutes before considering the deployment complete.

### Phase 4 — Rollback Path

- **Before enforce mode (Phases 1–2):** Redeploy the previous backend image. New permission tables remain but are harmless to the previous version.
- **During or after enforce mode (Phase 3):** Immediately redeploy in audit mode (or the previous image) to restore service. Investigate using audit logs captured in Phase 2. Do not re-enable enforce mode until the root cause is resolved.

---

## 2. Toggle Permission Engine Mode (Audit ↔ Enforce)

Use this runbook to change the Permission Engine operating mode without a full redeployment, where the environment supports live config updates.

### Identifying the current mode

Check the backend startup log for the structured entry `permission_engine_mode=<mode>`. The value is either `audit` or `enforce`. If the log is not available, query the Platform API health endpoint — the response body includes the current engine mode.

### Switching modes

**Docker Compose (self-hosted)**

Update the `PERMISSION_ENGINE_MODE` value in the `.env` file (or the relevant Docker secrets file), then restart the `control-center` container. The mode is read at startup; a restart is required.

**Kubernetes / Helm**

Update the `PERMISSION_ENGINE_MODE` key in the relevant Kubernetes ConfigMap or Secret, then trigger a rolling restart of the `control-center` Deployment. If the environment's Helm values support it, set the value via `helm upgrade --set` to avoid touching the base values file.

### Post-switch verification

After a mode change in either direction:
1. Check the startup log of the new pod for `permission_engine_mode=<expected-mode>`
2. Confirm the `/health` endpoint returns 200
3. If switching to enforce: run the Phase 3 verification steps from §1 above

---

## 3. Permission Engine — Role Seeding (New Environment Bootstrap)

Role seeding is a **required one-time operation** for every new Parthenon environment (including staging and production). It must be executed after the Alembic migrations are applied (see [first-time-deployment.md](first-time-deployment.md) Step 3) and before the Permission Engine is switched to enforce mode.

### What seeding does

The seed script creates:
- The built-in `platform_admin` role with unrestricted policy statements covering all modules and actions
- A `PlatformUser` record for the designated platform administrator (identified by OIDC email or subject)
- A `UserRole` record assigning the `platform_admin` role to that user

### Optional environment variable

`PERMISSION_ENGINE_SEED_ADMIN_EMAIL` may be set in the environment before running the seed script to designate which OIDC email address receives the `platform_admin` role. If not set, the seed script prompts interactively.

This variable is consumed only once by the seed operation and is not used by the running application. It should be unset or removed from the environment configuration after seeding is complete.

### Verification

After seeding, query the `roles`, `policy_statements`, `platform_users`, and `user_roles` tables to confirm the expected records exist. The designated admin user should be able to log in and reach all `/permissions` routes without receiving 403 responses (whether the engine is in audit or enforce mode).

---

## 4. Permission Engine — Latency Baseline and Monitoring

The auth middleware extension introduced by the `user-permission-management` change adds two lightweight async calls (user cache upsert and group claim mapping) to every authenticated request. Both calls are exception-safe and will not increase error rates, but they do add a small amount of database latency per request.

### Before any future Permission Engine policy expansion

Capture the following baseline metrics **before** deploying any change that expands Permission Engine policy evaluation (new modules, new conditions, additional group mappings):

- Median and P95 backend response time for authenticated endpoints (from the Prometheus / OTEL metrics dashboard)
- Database connection pool utilisation on the `postgres` service
- Per-request database query count (available from SQLAlchemy instrumentation in OTEL traces)

### Post-deployment monitoring thresholds

After deploying a Permission Engine change:
- If the median response time increases by more than 20%, scale the `control-center` replicas before switching to enforce mode
- If database connection pool utilisation exceeds 80%, review whether the user cache TTL should be extended or whether the group claim mapping query can be cached
- Monitor for at least 15 minutes of representative traffic before considering the deployment stable

---

## 5. Service Segregation Allowlist Rollout (Audit → Enforce)

Use this runbook when deploying caller-specific Control Center internal API allowlists for `agent_runtime` and `communication_hub`.

### Preconditions

- mTLS is enabled for Agent Runtime and Communication Hub internal calls.
- Service certificates and revocation checks are operational.
- Control Center policy variables are configured, including `INTERNAL_API_POLICY_MODE`, `INTERNAL_API_DENY_AUDIT_ENABLED`, and `INTERNAL_API_REQUIRE_SERVICE_IDENTITY`.

### Phase A — Audit Mode

1. Deploy Control Center with `INTERNAL_API_POLICY_MODE=audit` and deny audit events enabled.
2. Deploy Agent Runtime and Communication Hub with caller identity and mTLS variables aligned.
3. Run representative workloads and verify all expected internal calls succeed.
4. Confirm denied events are emitted only for non-contract paths.

### Phase B — Contract Validation Window

- Maintain audit mode for a minimum of one representative traffic cycle.
- Resolve all allowlist drift before enforcement. Drift includes legitimate production traffic denied in audit mode.
- Record allowlist version and validation evidence in deployment records.

### Phase C — Enforce Cutover

1. Set `INTERNAL_API_POLICY_MODE=enforce`.
2. Verify normal agent execution, message routing, and tool-call workflows.
3. Confirm deny events continue for blocked calls with stable error rates.
4. Continue elevated monitoring through stabilization period.

### Exit criteria

- No unresolved allowlist drift.
- No sustained failures on legitimate internal service paths.
- Certificate renewal and revocation telemetry are healthy.

---

## 6. Deny-Event Triage and Escalation

Use this runbook when deny events increase after allowlist rollout.

### Triage steps

1. Group deny events by caller type, route, method, and policy reason.
2. Determine whether traffic is expected behavior or potential abuse.
3. For expected behavior, validate caller identity mapping and allowlist version.
4. For unexpected traffic, keep deny-by-default and open security incident review.

### Escalation thresholds

- Escalate immediately if denied calls exceed 5% of total internal calls for 5 consecutive minutes.
- Escalate immediately if any deny reason indicates missing caller identity for a known service.
- Escalate immediately if revocation-check failures are present during enforce mode.

### Containment guidance

- Do not disable mTLS or caller identity enforcement.
- If legitimate traffic is impacted, downgrade policy mode to audit while investigation continues.
- Preserve deny-event telemetry for forensic and compliance evidence.

---

## 7. Certificate and Revocation Failure Response

Use this runbook for certificate bootstrap, renewal, handshake, or revocation-check failures affecting internal service calls.

### Detection signals

- Repeated mTLS handshake failures between Agent Runtime or Communication Hub and Control Center.
- Certificate renewal failures approaching expiry threshold.
- Revocation subsystem outages when `INTERNAL_API_FAIL_CLOSED_REVOCATION=true`.

### Response sequence

1. Confirm affected service identity and certificate chain status.
2. Validate bootstrap key alignment between Control Center and caller service.
3. Rotate affected service certificate and re-bootstrap identity if compromise or mismatch is suspected.
4. Re-verify revocation-check health before restoring normal traffic expectations.

### Operational guardrails

- Do not switch revocation behavior to fail-open in production.
- Do not bypass service certificate validation to recover traffic.
- If service continuity is at risk, switch policy mode to audit and follow rollback runbook guidance.

---

## 8. Agent Execution Guardrails Rollout Verification Checklist

Use this checklist immediately after deploying the `add-agent-execution-guardrails` change.

### Preconditions

- Control Center, Communication Hub, and Agent Runtime versions are guardrail-contract compatible.
- Required guardrail environment variables are configured for all three services.
- Approved default thresholds and fallback modes are documented for the target environment.

### Verification sequence

1. Validate policy snapshot readiness
- Confirm Control Center resolves and serves effective guardrail policy snapshot fields in execution context payloads.

2. Validate forwarding integrity
- Run direct and delegated execution flows and confirm Communication Hub preserves guardrail policy snapshot and stop-reason metadata end-to-end.
- Confirm conversational token visibility and continuation metadata are preserved in forwarded payloads.

3. Validate pre-execution cycle detection
- Execute a known recursive delegation scenario and confirm the run is blocked before execution with a cycle-classified stop reason.

4. Validate cumulative iteration accounting
- Execute multi-hop delegated sessions and confirm cumulative iteration limits account for local and delegated chain activity.

5. Validate timeout and delegation limits
- Confirm wall-clock timeout behavior is enforced and classified clearly.
- Confirm delegation depth and delegated-step limits are enforced with distinct stop reasons.

6. Validate mode-aware token behavior
- Conversational mode: confirm current-session token usage is continuously visible and sessions continue at token threshold unless another hard guardrail triggers a stop.
- Non-conversational and automated modes: confirm token-budget enforcement or configured fallback behavior is applied and classified clearly.

7. Validate persistence and observability
- Confirm structured stop reasons are persisted in session state and logs.
- Confirm conversational token telemetry and continuation-path metadata are persisted and visible in observability pipelines.

### Exit criteria

- All guardrail stop classes are produced and persisted as expected.
- No metadata loss is observed across direct or delegated routing paths.
- No unexpected hard stops occur on known-good conversational workloads.

---

## 9. Keycloak Group Membership Mapper — Reprovisioning for Existing Installations

Use this runbook to add the Group Membership protocol mapper to an existing bundled Keycloak installation that was provisioned before this capability was introduced. This is a one-time operation to enable group-based permission inheritance via the JWT `groups` claim.

### When to use this runbook

Apply this runbook when:
- The Parthenon instance was provisioned before the group membership mapper was added to the provisioning flow
- Users who are members of Keycloak groups are not receiving the expected Parthenon group roles on login
- The JWT access token issued by Keycloak does not contain a `groups` claim

### Background

Prior to the addition of automatic group membership mapper creation, the `parthenon-api-ui` Keycloak client lacked a "Group Membership" protocol mapper. The `GroupClaimMapper` and `JWTAuthMiddleware` were designed to auto-assign users to Parthenon groups by matching JWT `groups` claims, but the claim was never present in tokens because the mapper was missing.

### Procedure

Reprovision the identity provider with the `force_reconfigure` flag set to `true`. This re-runs the bootstrap flow, which:
1. Detects the existing realm and client (no duplication or re-creation)
2. Adds the Group Membership protocol mapper to the `parthenon-api-ui` client
3. Is idempotent — running multiple times will not create duplicate mappers

**Via the CLI (headless):**

Run inside the `control-center` container: `python -m app.cli provision-identity --force-reconfigure`

The CLI uses the existing identity provider configuration stored in the database and re-provisions without prompting for credentials.

**Via the API directly:**

Call `POST /api/v1/setup/identity` with `"force_reconfigure": true` in the request body, supplying the same provider credentials used during initial provisioning.

> **Note:** The `POST /setup/identity` endpoint returns HTTP 409 when setup is already configured and `force_reconfigure` is not set to `true`. Always include the `force_reconfigure` flag when reprovisioning.

### Verification

After reprovisioning:

1. Check the Platform API logs for a confirmation message indicating the Group Membership mapper was created (or that an existing mapper was detected and skipped)
2. Log in as a user who is a member of at least one Keycloak group that has a corresponding Parthenon group with a matching `idp_claim_value`
3. Decode the user's JWT access token (e.g., via the browser developer tools or a JWT debugger) and confirm the `groups` claim is present and contains the expected Keycloak group names
4. Verify that the user's Parthenon group memberships and inherited roles are reflected in the admin UI under the user's permission profile

### Rollback

No rollback is needed for this operation. The Group Membership mapper is additive — it does not modify any existing client configuration. If the mapper should be removed for any reason, delete it manually in the Keycloak Admin Console (`Clients` → `parthenon-api-ui` → `Client scopes` → `parthenon-api-ui-dedicated` → `Mappers`).

### Compatibility

- Works with all existing Parthenon group configurations — no changes to `idp_claim_value` or group-to-role mappings are needed
- Does not affect users who are not members of any Keycloak groups — their tokens will include an empty `groups` claim
- Applies only to the bundled Keycloak provider (`IDENTITY_PROVIDER_TYPE=keycloak_bundled`). External providers must be configured separately

---

## 10. Multi-Tenancy Enable / Disable and Cross-Tenant Audit Triage

Use this runbook when enabling or disabling the tenancy platform switch (`multi_tenancy_enabled`), or when triaging cross-tenant audit signals. Full procedures live in [first-time-deployment.md](first-time-deployment.md) Step 13 (enable) and [tenancy and licensing rollback](rollback/tenancy-and-licensing.md#multi-tenancy) (revert); runtime triage details are owned by the operations documentation — see [../operations/runbooks/tenant-adoption-and-scope-denials.md](../operations/runbooks/tenant-adoption-and-scope-denials.md) and [../operations/runbooks/tenant-signin-failure.md](../operations/runbooks/tenant-signin-failure.md).

### Enable/disable procedure (summary)

1. Verify prerequisites (wildcard DNS/TLS, signing key on all three services) before enabling.
2. Enable via Platform Settings; confirm the root-tenant (workspace `root`) adoption completes with no `tenant.adoption` ERROR entries in `backend/logs/control-center.log`.
3. To disable, turn the switch off first — it is data-preserving and audited; never roll back images while the switch is on.

### Cross-tenant audit triage (summary)

1. On any sustained non-zero `tenant.cross_tenant_attempts_total`, treat as a possible isolation probe; triage by `surface` and `tenant_id`.
2. Search `control-center.log` for `tenant.scope` and `tenant.claim`, then filter platform audit events by `tenant_id` (cross-tenant attempts and quota-exhaustion events are written as tenant audit events).
3. Decide containment (suspend the source tenant) per the operations runbook; preserve audit events for forensic review.

## 11. Strict Tenant Isolation — Troubleshooting

### 401 "Signed tenant context headers are required" on internal calls

Every `/api/v1/internal/*` data-plane router requires valid signed `X-Internal-Tenant-*` headers; missing, stale (timestamp out of window), tampered, or mismatched headers return 401 **before any DB access**.

1. Identify the caller from `control-center.log` / `agent-runtime.log` / `communication-hub.log` (search for `tenant.signature` or the 401 path).
2. **Missing headers** — the caller was not rebuilt with the new header-stamping behavior, or a custom integration calls internal endpoints directly. Fix: roll the caller to the current build; external code must never hand-craft internal calls.
3. **Stale headers** — clock skew between services beyond the signature timestamp window. Fix: sync NTP on the hosts, restart services.
4. **Signature mismatch** — `TENANT_CONTEXT_SIGNING_KEY` differs between services. Fix: align the key and restart CC first, then AR/CH (same fix path as the multi-tenancy rollback note).
5. **Multi-tenancy disabled** — headerless internal calls should bind the root tenant, not 401. If they still 401 with the switch off, verify the platform setting actually read false at startup.

When multi-tenancy is enabled and headers are legitimately absent, the 401 is **correct behavior** (fail-closed); fix the caller, never loosen the check.

### Migration head and the typesafe stub `base_url` `/systemone` suffix pitfall

- After `alembic upgrade head`, `alembic current` must report `c9d0e1f2a3b4` (chain: `a7b9c1d3e5f7` → `b8c9d0e1f2a3` → `c9d0e1f2a3b4`). 500s or missing-tenant errors right after deploy usually mean **unapplied migrations** — run `python -m alembic current`, compare against the latest file in `backend/alembic/versions/`, apply `alembic upgrade head`, restart the backend.
- **Typesafe stub `base_url` suffix pitfall:** when registering a typesafe stub MCP server, the configured `base_url` gets an internal path suffix appended (e.g. a `base_url` of `.../systemone` already containing a path fragment). If tool calls 404 or route to the wrong path, check whether the `base_url` was entered with a trailing path segment that collides with the suffix the hub appends — enter the bare origin/base URL and let the hub compose the full path. Symptom in logs: `mcp_proxy` calls hitting `/systemone/systemone/...` or similar doubled paths.

### Post-migration NULL-tenant verification

1. Re-run the pre-flight NULL-count queries per affected table — every count must be **zero** after `b8c9d0e1f2a3`.
2. Spot-check previously NULL-tenant rows now carry the root tenant id.
3. Scope-miss audit events: search `control-center.log` for scope-miss/`cross_tenant_access_denied` audit entries when triaging failed lookups — a scope miss after migration means the row was not adopted (or a strict predicate regressed).

---

## 12. Mid-Turn Restart and Failover (Conversational Turns)

Use this runbook whenever conversational work was in flight during a restart, crash, or instance replacement — a turn was "thinking", "using a tool", or waiting on a confirmation when a service stopped, an instance was replaced, or a second instance took over. Operator-facing triage lives in [../operations/runbooks/conversational-turn-recovery.md](../operations/runbooks/conversational-turn-recovery.md); this section covers the deployment-side ordering and verification.

### What survives what

| Event | Effect on an in-flight turn |
|-------|-----------------------------|
| Agent Runtime restart / instance replacement | A paused turn (confirmation pending) survives: the checkpoint payload and resume index are in PostgreSQL, so any AR instance can continue it. A turn that was actively *working* (no pause recorded) has no resumable state — it resolves terminal with "the assistant stopped unexpectedly…". |
| Communication Hub restart | Survives. Nothing durable lives in CH; on reconnect the client re-hydrates the activity state from Control Center, and a pending confirmation is still presented as actionable. |
| Control Center restart | Survives, and is the only case where the activity indicator depends on CC being back before the client reconnects — the reaper and the internal endpoints must be up for hydration. |
| Redis restart / flush | Survives. The resume path does not use Redis. |
| Database restore | Does **not** survive: pause state is only in PostgreSQL. Re-issue after a restore from a backup older than the pause. |

### Ordered post-restart steps

1. Confirm all three services are healthy (`/health` on 8000, 8001, 8002) and that Control Center came up first so AR/CH could bootstrap certificates.
2. Confirm the schema is current: `python -m alembic current` must report head (`992bbc77bf6a` or later in the chain). An unapplied migration makes every pause and resume fail with a 500.
3. Confirm the reaper is running: the Control Center startup log shows the reaper started with its interval and staleness bound. A silent reaper means stuck rows never terminalise.
4. In `control-center.log`, confirm the reaper's startup line (`ConversationActivityReaper started (interval=…s, stale=…s)`). A sweep line (`Activity reaper resolved … stale activity row(s) and purged … checkpoint payload(s)`) appears only when a pass had work to do, so its absence on an idle system is normal; its absence while stale rows persist is the stall signal.
5. Reconnect a client to a session that was mid-turn and verify the indicator matches reality: waiting → the confirmation is actionable; terminal → a reason-specific message and an enabled input; working → the turn is genuinely alive (heartbeat touch is refreshing it).
6. If a pause is reported as waiting but the operator's answer does nothing, do not restart again — follow the recovery runbook: an answer outside the answerable window, a claim still held by a dead instance, or a purged payload each has a distinct resolution.
7. Schedule the release so that no confirmation is pending in the AR-before-CH window of a full-stack restart. Turns paused in that window resolve terminally with a clear message (nothing is applied), never silently.

### Readiness checks after deployment

- `alembic current` reports head; `conversation_activities`, `conversation_turn_resumes`, and `conversation_turn_checkpoints` exist.
- The reaper startup line (`ConversationActivityReaper started`) is present since the last Control Center start, with no `Conversation activity reaper sweep failed` errors.
- No sustained `Activity upsert failed`, `Activity hydration failed`, or resume-relay 401/502 lines in `communication-hub.log` (a 401 means the internal allowlist or signed tenant headers regressed).
- `CONVERSATION_TURN_CHECKPOINT_MAX_BYTES` is the same value on Control Center and Communication Hub.
- On a multi-instance AR fleet, scale to two instances and verify a pause created on one can be answered while the other serves the resume.

## 13. Tenant Secret Protection — Provision, Validate, Rotate, Audit

Use this runbook for the external master key and tenant-bound secret envelopes. All commands run against Control Center with the production key loaded; they print counts, locations and key generations only — never a secret value.

### Provision and validate

1. Store the master key and its identifier in the deployment secret store, projected identically to every Control Center replica, and set `ENVIRONMENT=production`.
2. Start Control Center and confirm the startup key validation passed (no placeholder warning, no refusal). A refusal is the intended fail-closed signal, not an outage to work around.
3. Confirm the data-plane boundary: Agent Runtime and Communication Hub manifests carry no key variable and hold no key material.
4. Run `secrets-rotation-status` to confirm exactly one active data key per tenant scope plus one platform scope, with no duplicate active keys.

### Audit and backfill

1. Run `secrets-audit` (read-only) and classify every registered location as envelope / legacy / plaintext-suspect / hashed / unreadable. It also flags credential-bearing base addresses.
2. Run `secrets-backfill --dry-run` and confirm the classification matches the audit and no stored value changed.
3. Run `secrets-backfill` for real. It is resumable and idempotent, commits per batch, and supports a batch size, a location filter, and a resume cursor; tune the default with `SECRET_BACKFILL_BATCH_SIZE`. Normal traffic continues during the run.
4. Repeat until a fresh `secrets-audit` reports every location protected and exits successfully.

### Rotation (no maintenance window)

1. Populate the previous-key slot and identifier on **all** replicas and restart them **before** starting a re-wrap, so no replica can read only one generation.
2. Run `secrets-rotate-kek` (dry-run first) for a master-key re-wrap, or `secrets-rotate-tenant` with a tenant scope for a data-key rotation; both support resume and are interruptible.
3. Reads keep succeeding throughout — rotation never requires a maintenance window. Confirm with `secrets-rotation-status` and by re-running the functional canaries (MCP tool call, model call, OIDC sign-in, token refresh, notification delivery).
4. Rotation runs are audited as `secret_rotation` events naming the operation, scope, key versions and counts only.
5. Retire the previous-key variable only after the run completes and all replicas have been restarted on the new generation.

### Incident guidance

- Sustained unwrap/AAD failures after a deploy: check key configuration and replica consistency first; per-tenant clusters point at key scope or a restore mismatch.
- Key loss is unrecoverable by design — restore from custody before any other action; never substitute a placeholder or disable validation.
- See [secret protection rollback](rollback/secret-protection.md) for the phase-dependent rollback path.

---

## 14. Platform Email Integration — Configure, Test and Triage

Use this runbook when preparing a deployment that carries platform account-lifecycle mail (registration verification, password reset, password-changed notice) or when that mail is not arriving. Operator-level triage lives in [../operations/runbooks/platform-email.md](../operations/runbooks/platform-email.md); this section covers the deployment preconditions and ordering.

### Precondition — configure and test before relying on self-serve registration

1. Confirm the database is at head including `8f3940ed743a` (platform email) and, if the password-lifecycle release ships with it, `2fa75d5b298e` (password reset) in that order.
2. Set `FRONTEND_BASE_URL` on Control Center to the public Web UI origin before relying on mailed links — see [environment-variables.md](environment-variables.md) §Platform Email Integration. Do not add provider settings to environment variables; the integration is database-backed.
3. Deploy in the capability order: Control Center → Agent Runtime → Communication Hub → Web UI when the password-lifecycle release ships with it. For the email integration alone, Agent Runtime and Communication Hub have no change and restart for consistency only; the Web UI still ships last.
4. A root-tenant member with platform settings manage opens Platform Settings → Platform Email, chooses SMTP / SendGrid / Resend, enters the sender identity and provider fields plus the write-only credential, saves, and sends a **test to a controlled address**. Treat a successful test as the go-live moment: only then is registration open in practice.

### Reading the state, and what it closes

| Derived state | Meaning | Registration |
|---|---|---|
| Not configured | No integration, or disabled | **Closed** — refused for every visitor, nothing written |
| Configured, not yet verified | Saved and enabled, no successful send yet | Open but unproven — send a test |
| Working | Most recent attempt delivered | Open |
| Failing | Most recent attempt failed | **Closed** — refused for every visitor |

Disable keeps the configuration and credential but sends nothing, closing registration; remove destroys the credential, also closing registration while historical delivery records survive. Both are deliberate operator actions, not workarounds.

### Triage pointers

- After saving, a read that still says *not configured* or a setting-by-key 404 points at a build that registered the generic platform settings router before the email-integration router — a build defect, not configuration.
- Existing users refused as *email not verified* immediately after upgrade point at a missed grandfathering backfill — treat as a migration incident and correct it through the sanctioned repair path, never by disabling the gate or editing rows ad hoc.
- A user who registered but cannot sign in is the gate working: have them resend from the check-email screen; do not mark the account verified by hand.
- Rollback: [platform account lifecycle](rollback/platform-account-lifecycle.md#platform-email-integration). Disable first, then code-only rollback; exporting delivery and verification records is a prerequisite for any downgrade.

---

## 15. Account-Lifecycle Email and Locked-Out User Fallback

Use this runbook when password reset or password change is being deployed, or when a platform-issued user is locked out. Operator triage lives in [../operations/runbooks/account-recovery.md](../operations/runbooks/account-recovery.md); this section covers the deployment-side ordering and the documented fallback.

### Deploy ordering

1. Apply `8f3940ed743a` then `2fa75d5b298e` from Control Center; confirm `alembic current` reports the reset revision as head.
2. Deploy **Control Center → Agent Runtime (restart only) → Communication Hub → Web UI**. Control Center must be live before Communication Hub: the hub's `/mcp*` platform-token check delegates the credential-generation comparison to a new Control Center internal route, and the route must be allowlisted in the hub build. Under `INTERNAL_API_POLICY_MODE=enforce` a missing allowlist entry fails closed and platform-account MCP access breaks.
3. Set `FRONTEND_BASE_URL` before relying on reset links, and confirm the public capability probe reports email availability and the reset-link lifetime without a token.
4. Verify end to end: capability read; a known account receives exactly one `password_reset` delivery record; an unknown address gets the identical acknowledgement with no request or delivery; redemption ends every session; a signed-in change keeps the acting session and ends the others; the reset/change rows appear in the audit trail. Grep the log and delivery records for the raw token, link and digest — all must be absent.

### Documented administrator fallback

There is **no administrator-driven password reset**, and no operator may set, learn or hand over a user's password. When email cannot be delivered:

1. Repair or configure the platform email integration and send a test until it reads *working*.
2. Have the user request a new link (a fresh request supersedes the older one) and complete verification first if their address is unverified — reset never bypasses the verification gate.
3. If email cannot be restored, the account cannot be recovered through the product: escalate as a platform incident, tell the user plainly, and do not improvise an out-of-band credential handoff. Federated accounts are directed to their identity provider.

### Rollback pointers

- Code-only rollback is the default: revert Web UI and Communication Hub first, Control Center last. Never pair a new Communication Hub with a reverted Control Center.
- Record the invalidation caveat: the previous build does not compare credential generations, so a reset no longer forces sign-out of other sessions and previously invalidated platform tokens validate again until they expire (8 hours). Immediate account-wide sign-out requires a deliberate signing-secret rotation.
- Full procedure: [platform account lifecycle rollback](rollback/platform-account-lifecycle.md#platform-user-password-reset-and-change).
