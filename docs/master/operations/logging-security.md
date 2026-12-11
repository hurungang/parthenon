# Logging — Security, Identity, and Boundary Events

Tenant isolation, super-admin and OIDC identity, configuration guardrails, certificate lifecycle, and internal API boundary events.

Hub: [logging.md](logging.md) · Operations index: [README.md](README.md)

## Multi-Tenancy Log Events

Emitted only while the tenancy platform switch (`multi_tenancy_enabled`) is **on**. When off, no tenant events exist. Unless noted, events are in `backend/logs/control-center.log`.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `tenant.resolution.*` | INFO/WARN | `outcome` (`resolved`/`unknown`/`suspended`/`deleted`), `tenant_slug` | Per-request resolution outcome; WARN entries are fail-closed rejections |
| `tenant.claim.mismatch` | WARN | `tenant_id`, `subject` | Validated JWT tenant claim does not equal the resolved tenant; request rejected |
| `tenant.scope.violation` | WARN | `tenant_id`, `resource`, `surface` | Cross-tenant direct addressing stopped at the DB gateway; returned as not-found plus a `TenantAuditEvent` |
| `tenant.oidc.*` | ERROR/WARN | `tenant_id`, `provider_name`, `reason` | Per-tenant discovery, JWKS, or token validation failure (tenant-attributed `oidc.discovery.*` / `oidc.jwks.*` mirror) |
| `tenant.lifecycle.*` | INFO | `action`, `actor`, `tenant_slug` | Tenant create / suspend / resume / delete |
| `tenant.adoption.*` | INFO/ERROR | `rows_backfilled`, `tenant_slug` | Root-tenant (workspace `root`) adoption/backfill when the switch is first enabled; ERROR means incomplete adoption |
| `platform.settings.*` | INFO | `setting`, `value`, `actor` | Tenancy switch toggled; cache invalidation recorded |
| `tenant.signature.*` (CC, AR, CH) | WARN | `direction` (`sign`/`verify`), `reason` (`missing`/`tampered`/`stale`/`unsigned`) | Signing failure on CC outbound clients; verification failure in AR `ControlCenterCertificateMiddleware` and CH `ControlPlaneMiddleware` |
| `tenant.a2a.refused` (communication-hub.log) | WARN | `source_tenant_id`, `target_tenant_id` | A2A pair does not share a tenant; message not routed |
| `tenant.api_key.mismatch` (communication-hub.log) | WARN | `key_prefix`, `expected_tenant_id`, `actual_tenant_id` | MCP API key validated against a different tenant than the session context |
| `no_access_to_workspace` | WARN | `subject`, `workspace` | Authenticated user has no membership in the resolved workspace; returns HTTP 403 — this is a final authorization denial, **not** a re-auth loop trigger |

Troubleshooting quick patterns:

- Requests rejected before feature logic: search `control-center.log` for `tenant.resolution` and `tenant.rejected`
- Suspected isolation probing: search `control-center.log` for `tenant.scope` and `tenant.claim`, then filter platform audit events by `tenant_id`
- Executions rejected downstream: search `agent-runtime.log` for `tenant context` and `rejected`
- Routing/tool-call denials: search `communication-hub.log` for `tenant.denied` and `cross-tenant`
- A single tenant locked out: search `control-center.log` for `tenant.oidc` plus the tenant slug/id

### Quota Exhaustion Audit Event

Quota exhaustion is a **tenant audit event**, not a fail-closed rejection and not an authentication failure. The refusal is written as a `quota_exhausted` tenant audit row carrying the structured quota detail: the quota dimension (`quota_type`, including `builtin_agent_identities` alongside users, agent types and monthly executions), the tenant's tier, the effective limit, and the usage at refusal time. The HTTP 403 returns the same detail plus the upgrade path, and the HTTP boundary logs `Quota gate refused …`.

Identity lifecycle changes (create, retire, delete) are **application-log only** and are not written to the tenant audit table — the identity row itself, including `identity_kind`, is the durable record. Cross-tenant containment is unchanged by either: no new audit surface and no new bypass is introduced.

---

## OIDC Identity Log Events

### Super Admin Auth Events

All super admin events are in `backend/logs/control-center.log`. Search for `superadmin.`.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `superadmin.login.success` | INFO | `username`, `remote_ip`, `token_expires_at` | Super admin authenticated successfully |
| `superadmin.login.failure` | WARN | `username`, `remote_ip`, `reason` | Failed super admin login; `reason` is `invalid_credentials`, `disabled`, or `expired` |
| `superadmin.logout` | INFO | `username`, `session_duration_s` | Super admin session ended (logout or token expiry) |
| `superadmin.disabled` | INFO | `changed_by`, `previous_state` | Super admin account was disabled via config or API |
| `superadmin.enabled` | INFO | `changed_by`, `previous_state` | Super admin account was enabled via config or API |
| `superadmin.bootstrap` | INFO | `username`, `source` | Super admin credentials seeded on first launch; `source` is `env_var` or `config_default` |

### OIDC Config Service Events

All config events are in `backend/logs/control-center.log`. Search for `oidc.config.`.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `oidc.config.created` | INFO | `provider_type`, `provider_name`, `issuer_url`, `actor` | New OIDC provider config created via UI or API |
| `oidc.config.updated` | INFO | `provider_type`, `provider_name`, `changed_fields[]`, `actor` | Existing provider config modified; `changed_fields` lists what was changed (never logs secret values) |
| `oidc.config.deleted` | WARN | `provider_type`, `provider_name`, `actor` | Provider config deleted; active sessions using this provider will fail on next validation |
| `oidc.config.test_connection` | INFO | `provider_type`, `provider_name`, `issuer_url`, `result` | Operator triggered OIDC connectivity test from UI |
| `oidc.config.test_login` | INFO | `provider_type`, `provider_name`, `result`, `claims_summary` | Operator triggered OIDC test login; `claims_summary` includes claim keys only (no values) |
| `oidc.config.migration` | INFO | `source_file`, `entries_migrated`, `result` | One-time migration from `config/identity.yaml` to database |

### OIDC Provider Connectivity Events

All connectivity events are in `backend/logs/control-center.log`. Search for `oidc.discovery.` or `oidc.jwks.`.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `oidc.discovery.success` | DEBUG | `provider_type`, `provider_name`, `issuer_url`, `duration_ms` | OIDC Discovery endpoint fetched successfully |
| `oidc.discovery.failure` | ERROR | `provider_type`, `provider_name`, `issuer_url`, `error`, `status_code` | OIDC Discovery endpoint unreachable or returned error |
| `oidc.jwks.fetch_success` | DEBUG | `provider_type`, `provider_name`, `keys_count` | JWKS keys fetched and cached |
| `oidc.jwks.fetch_failure` | ERROR | `provider_type`, `provider_name`, `jwks_uri`, `error` | JWKS endpoint unreachable; JWT validation will fail |
| `oidc.jwks.cache_expired` | INFO | `provider_type`, `provider_name`, `cache_age_s` | JWKS cache TTL expired; next request triggers refresh |
| `oidc.registry.initialized` | INFO | `provider_count`, `providers[]` | OIDC Provider Registry initialized at startup with provider summary |
| `oidc.registry.reloaded` | INFO | `trigger`, `provider_count_before`, `provider_count_after` | Registry cache invalidated and reloaded from database |
| `oidc.registry.reload_failed` | ERROR | `trigger`, `error` | Registry reload from database failed; stale config remains in use |

### Auth Middleware Decision Events

All auth middleware events are in `backend/logs/control-center.log`. Search for `auth.pipeline.` and `auth.oidc.`.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `auth.pipeline.decision` | INFO | `tier`, `outcome`, `user_identity`, `provider_type`, `request_path` | Auth decision logged per request; `tier` is `super_admin`, `oidc_user`, `oidc_agent`, or `public` |
| `auth.pipeline.superadmin_skipped` | INFO | `remote_ip`, `reason` | Super admin tier skipped; `reason` is `disabled` or `no_superadmin_token` |
| `auth.pipeline.oidc_provider_not_found` | ERROR | `provider_type` | No active provider config found for the requested provider type in registry |
| `auth.oidc.jwt_invalid` | WARN | `provider_type`, `reason`, `token_hint` (first 8 chars) | JWT validation rejected; `reason` is `signature`, `expired`, `audience`, `issuer`, `claims`, or `unknown` |
| `auth.oidc.jwt_valid` | DEBUG | `provider_type`, `sub`, `expires_at` | JWT validated successfully (debug level to avoid logging every request in production) |

### OIDC Sensitive Data Exclusions

- Never log client secrets, OIDC client credentials, JWT payload bodies, or access/refresh token values
- Never log full super admin password hashes
- Log only the first 8 characters of JWT tokens as a `token_hint` for correlation
- Log claim key names for test login events but never claim values
- Use `changed_fields[]` for config mutations — list field names only, never values

---

## Platform Account Lifecycle Log Events

Registration verification, password reset and change, and the platform email path that carries their mail. All events are written by **Control Center only** to `backend/logs/control-center.log` (Loki `{service="control-center"}`). Agent Runtime and Communication Hub emit no lifecycle events: a stale platform token surfaces there only as an ordinary authentication rejection, and neither service holds the platform credential, a verification/reset token, or a link.

| Flow | Event | Level | Fields |
|---|---|---|---|
| Reset requested, mail attempted | `password.reset.requested` | INFO | `request_id`, `account_id` (UUID only), `source`, `delivery_outcome` (`sent` / `unavailable` / `failed`) |
| Reset request suppressed | `password.reset.suppressed` | INFO | `request_id` (absent), `reason` (`no_account` / `invalid_address`), `source` |
| Reset request throttled | `password.reset.throttled` | WARN | `scope` (`account` / `source`), `retry_after_s` |
| Federated-only address directed away | `password.reset.federated_directed` | INFO | `account_id`, `source` |
| Reset redeemed | `password.reset.redeemed` | INFO | `request_id`, `account_id`, `generation_advanced=true`, `delivery_outcome` for the change notice |
| Redemption refused | `password.reset.redeem_refused` | WARN | `reason` (`expired` / `consumed` / `unusable` / `rule_rejected` / `throttled`), `request_id` when resolvable, `rules_failed[]` (rule names only) |
| Password changed (signed in) | `password.change.completed` | INFO | `account_id`, `generation_advanced=true`, `delivery_outcome` |
| Password change refused | `password.change.refused` | WARN | `reason` (`wrong_current` / `federated` / `rule_rejected` / `throttled`), `rules_failed[]` |
| Mail dispatched | `platform_email.dispatch.completed` | INFO/WARN | `delivery_id`, `integration_id`, `consumer` (`password_reset` / `password_changed`), `provider_family`, outcome, reason code, duration |
| Platform email integration saved/tested | `platform_email.integration.saved` / `platform_email.integration.tested` | INFO/WARN | provider family, sender address, changed key names only, actor, derived state before/after |
| Stale credential rejected | existing `auth.pipeline.decision` | INFO | `tier`, `outcome=denied`, `reason=stale_generation` on the platform tier |

The platform email integration/verification/dispatch family (`platform_email.*`) is catalogued in [logging-platform.md](logging-platform.md) under Platform Email Log Events; its root-tenant audit events (`password_reset_requested`, `password_reset_completed`, `password_reset_failed`, `password_changed`, and the platform email audit events) are the per-account record of record, never containing a token, digest, link or credential.

### Redaction — platform email and account lifecycle

The following are **never loggable** at any level, in any log, trace, span event, exception message, metric label, delivery record, export or support ticket:

- The platform email credential, any fragment or its length; the message body or the rendered link.
- The raw verification or reset token and its digest — the digest is a pointer to a live credential. The token exists only in memory between issuance and provider dispatch, plus the rendered mail body.
- The full recipient address in general log lines. The address lives **only** in the access-controlled platform delivery record, which exists so support can answer "did it send, to whom, and why not?"; it must not be copied into ordinary logs, traces, metric labels or dashboards.
- Any password material — no plaintext password, hash, length/prefix hint, nor a candidate value echoed in a validation error. Password-rule rejections log rule names only.
- Provider error bodies that echo the submitted message; the echo is dropped before persistence and before logging. Provider errors are stored as status/message only.

**Link query strings must be stripped at the edge.** Because the verification and reset links carry the token in the URL, reverse-proxy access logs and frontend analytics must not record the confirmation or reset page URL with its query string. The token is submitted to Control Center in a request body, and request bodies are not logged for these routes.

The platform delivery record carries consumer, recipient, sender, status, failure reason and timestamps — it has **no body column at all**, which is the structural reason a live token cannot be cloned into a delivery row. Unknown-address versus existing-address may be distinguished **inside** this log stream for operators; it must never cross into any response, notification, header or user-visible surface — the reset confirmation is identical for matching and non-matching addresses by design. Sign-in and registration refusals never log the password and never reveal account existence to an unauthenticated caller: `email_not_verified` is logged distinctly from an invalid-credential refusal, and registration refusals log the availability reason that closed the gate.

Search hints: `password.reset`, `password.change`, `platform_email.`, and `stale_generation`. Do not treat Agent Runtime or Communication Hub rejection lines as the source of truth for an invalidation problem, and do not add lifecycle correlation to those services.

---

## Secret Protection Log Events

Envelope encryption lives entirely in Control Center: it is the only service that holds key material or decrypts. Agent Runtime and Communication Hub never receive a key, a data key, or a stored envelope, so **none of these events exist in their logs** — an apparent key or decrypt event in `agent-runtime.log` or `communication-hub.log` is itself worth investigating.

All events below are written to `backend/logs/control-center.log`. Protection failures and operator runs record what is available of: tenant identifier or `platform` scope, **location** (logical table and column name, never the value), key version, external key generation, outcome, and the typed error class. Rotation and backfill additionally record batch/processed/failed counts and whether the run was a dry run.

| Message / event | Level | Key fields | When logged |
|---|---|---|---|
| `secret.key.validation_refused` | ERROR | `variable` (name only), `strength`, `environment` | Production startup refused: the master key is missing, a known placeholder, weak, or unloadable |
| `secret.key.validation_warning` | WARNING | `variable`, `strength`, `environment` | Non-production startup continued with an unsafe key; the risk is explicit |
| `Master-key rotation refused` / `Data-key rotation refused` | WARNING | scope, reason | A rotation command rejected the run (one-running-run rule, missing previous key, no resumable run) |
| `Master-key rotation raised an unexpected error` / `Data-key rotation raised an unexpected error` | ERROR | scope, error class | The run aborted; read the persisted rotation-run record for the cursor and last error |
| `Secret backfill failed for <location> record=<id> tenant=<id>` | ERROR | location, record id, tenant, typed error | One row could not be converted; the run continues and the failure is counted. Messages are redacted before logging |
| `Secret backfill error for <location> record=<id> tenant=<id>` | ERROR | location, record id, tenant, error class | Unexpected per-row error (same isolation and redaction rules) |
| `Adoption re-protection failed for <table.column> record=<id> tenant=<id>` | ERROR | location, record id, tenant, error class | A single adopted row could not be re-protected; tenant creation still completes and the row is retried by the next backfill |
| `Failed to write secret_rotation audit event <scope>` | ERROR | scope | The rotation run completed but its audit record could not be persisted; investigate before relying on the audit trail |
| `Failed to decrypt credentials` | ERROR | tenant, location, key version, error class | A stored credential could not be decrypted (for example during model listing); the value is never logged |

The `secret_rotation` tenant audit event is the durable record of every rotation run: it names the scope, from/to key versions, counts, and the trigger actor, and contains no secret or key material.

The secrets audit, backfill, and rotation commands print their summary to the operator's session rather than to the service log — capture it with the run record. It contains counts and locations only, never a value.

Troubleshooting patterns: search `control-center.log` for `secret.key.validation`, `Secret backfill`, `Adoption re-protection`, `Failed to decrypt credentials`, `Master-key rotation`, `Data-key rotation`, and `secret_rotation`.

### Sensitive Data Exclusions for Secret Protection

**Never loggable, at any level, in any log, trace, audit record, or export:**

- Plaintext secret values
- The external master key (KEK) or any fragment of it
- Wrapped or unwrapped data-key (DEK) bytes
- Nonces
- Ciphertext or envelope bytes
- Authorization headers or tokens copied out of a provider error
- Any field whose only content is a secret

The log-redaction filter is attached to decrypt and OAuth failure paths precisely because provider error text can echo request content. A secret-shaped value appearing in any log, trace, audit record, or export is an incident in its own right — treat it as a leak, not a formatting bug. Labels and diagnostics may carry the tenant or platform scope, location name, key version, external key generation, and outcome only.

---

## Security Guardrail Log Events

Security guardrail events detect potentially unsafe configuration practices at runtime. These are emitted at startup when configuration anomalies are detected.

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `config.keycloak_admin_detected_in_runtime` | WARNING | `service_name` | `KEYCLOAK_ADMIN` or `KEYCLOAK_ADMIN_PASSWORD` found in CC environment; credentials are ignored by runtime but represent a security risk |

**Action**: Remove `KEYCLOAK_ADMIN` and `KEYCLOAK_ADMIN_PASSWORD` from the Control Center service environment immediately. These variables should only be present on the setup tool/service environment.

---

## Certificate Security Log Events

### Log Sources

| Component | Log Source | Access |
|-----------|-----------|--------|
| `CertificateManager` | `control-center` container stdout | `docker compose logs control-center` or Loki: `{service="control-center"} \|= "cert."` |
| `CertificateAuthority` | `control-center` container stdout | Loki: `{service="control-center"} \|= "ca.init"` |

### Certificate Lifecycle Events

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `ca.initialized` | INFO | `ca_serial`, `expires_at` | CA certificate loaded or generated at backend startup |
| `ca.initialization_failed` | ERROR | `error` | CA failed to initialize; certificate issuance and validation unavailable until backend restarts |
| `cert.issued` | INFO | `instance_id`, `serial_number`, `expires_at`, `agent_type_id` | New certificate issued to an agent instance |
| `cert.renewed` | INFO | `instance_id`, `old_serial`, `new_serial`, `expires_at` | Certificate automatically renewed before expiry |
| `cert.renewal_failed` | ERROR | `instance_id`, `serial_number`, `error`, `attempt` | Certificate renewal attempt failed; agent runtime shuts down gracefully after expiry if unresolved |
| `cert.revoked` | INFO | `serial_number`, `reason`, `revoked_by` | Certificate revoked via API; rejection is effective immediately on all subsequent validation calls |
| `cert.validation.valid` | DEBUG | `serial_number`, `cn`, `requested_operation`, `validated_by_service` | Certificate validated successfully; logged per validation call |
| `cert.validation.failed` | WARN | `serial_number`, `cn`, `outcome`, `failure_reason`, `validated_by_service` | Certificate validation rejected; `outcome` is one of `expired`, `revoked`, `invalid_signature`, or `unknown` |

---

## Internal API Boundary Log Events

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `internal.allowlist.allowed` | INFO | `caller_type`, `caller_identity`, `certificate_type`, `method`, `endpoint`, `policy_version`, `trace_id` | Internal request is allowlisted for the caller profile |
| `internal.allowlist.denied` | WARN | `caller_type`, `caller_identity`, `certificate_type`, `method`, `endpoint`, `deny_reason`, `policy_version`, `trace_id` | Internal request denied by default policy before handler execution |
| `internal.allowlist.unknown_caller` | WARN | `caller_identity`, `method`, `endpoint`, `deny_reason`, `trace_id` | Caller identity missing, malformed, or unrecognized during policy evaluation |
| `internal.allowlist.certificate_mismatch` | WARN | `caller_type`, `certificate_type`, `method`, `endpoint`, `deny_reason`, `trace_id` | Presented certificate type does not match caller profile |
| `internal.allowlist.endpoint_not_allowlisted` | WARN | `caller_type`, `method`, `endpoint`, `deny_reason`, `policy_version`, `trace_id` | Caller attempted an endpoint outside the caller-scoped allowlist |
| `internal.revocation.check_failed` | ERROR | `caller_type`, `caller_identity`, `certificate_type`, `failure_mode`, `method`, `endpoint`, `trace_id` | Revocation status could not be validated for an internal request |
| `internal.system_tools.unauthenticated_rejected` | WARN | `endpoint`, `method`, `deny_reason`, `trace_id` | Internal system-tools route rejected due to missing or invalid service certificate |

### Required Fields for Boundary Events

All internal boundary events must include the following fields.

| Field | Requirement |
|-------|-------------|
| `timestamp` | ISO 8601 UTC with millisecond precision |
| `service_name` | Emitting service identifier |
| `trace_id` | Correlates to distributed trace |
| `span_id` | Correlates to specific trace span |
| `caller_type` | Normalized caller class (`agent_runtime`, `communication_hub`, or `unknown`) |
| `caller_identity` | Operational caller identity value used by policy |
| `certificate_type` | Presented certificate class used in evaluation |
| `endpoint` | Canonical internal route path |
| `method` | HTTP method |
| `decision` | `allowed` or `denied` |
| `deny_reason` | Required when denied; set to `none` when allowed |
| `policy_version` | Active allowlist policy version |
| `environment` | Deployment environment label |

### Sensitive Data Exclusions for Boundary Events

- Never log access tokens, refresh tokens, JWT bodies, decrypted secrets, private keys, or certificate private material.
- Never log raw system-tools request payloads.
- Use operational identifiers only for `caller_identity` (service name, mapped principal, or equivalent non-secret identifier).

### Boundary Incident Query Guide

- Filter by `caller_type` and `decision` first to isolate affected internal caller flows.
- Group denied events by `deny_reason` and `endpoint` to separate contract drift from identity failures.
- Use `trace_id` to pivot from deny events to distributed traces for cross-service timeline analysis.
- Correlate `internal.revocation.check_failed` with deny spikes to identify fail-closed impact.
