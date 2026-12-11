# Operations Documentation — Parthenon Enterprise AI Harness

This section contains all operational reference material for running and maintaining a deployed Parthenon instance. It covers monitoring, logging, and step-by-step runbooks for the most common operational issues.

---

## Quick Reference

- **Setup-time vs. runtime credentials**: `KEYCLOAK_ADMIN` and `KEYCLOAK_ADMIN_PASSWORD` must be set for the setup tool only — **never** on the Control Center service at runtime. If these variables are detected on the CC service, a `config.keycloak_admin_detected_in_runtime` WARNING is logged and the credentials are ignored.
- All infrastructure bootstrap operations (realm creation, DB seeding, certificate issuance) are performed via the consolidated `setup` command, which is idempotent and safe to run repeatedly.
- Startup validation runs on every service restart; if a service fails to start, check the startup validation log events to identify which dependency is unreachable.
- **Multi-tenancy is opt-in**: `multi_tenancy_enabled` is a database platform setting (seeded `false`) — not an environment variable. The system tenant is the **root tenant** (workspace `root`); platform routes resolve the root-tenant binding and unbound platform requests fail closed with HTTP 403. A `no_access_to_workspace` 403 is a final authorization denial, not a re-auth loop.
- **Built-in agent identities have no token status by design**: the token-health dashboard excludes them and the identity detail shows "not applicable", never "unknown"/"expired". Their operational signal is the per-tenant quota (count vs resolved limit, refusals), not credentials.
- **Conversational turns are durable in Control Center**: the activity indicator and any paused confirmation survive restarts of CC, CH, or AR (nothing lives in Redis or in instance memory). The invariant to check first in any turn incident: *a turn shown as "waiting for your input" must be answerable, and an unanswerable turn must not be shown as waiting.*

---

## Reference Pages

Both reference areas are hubs: the hub holds the operator entry content, and each topic page holds one subject's detail.

| Page | Covers |
|------|--------|
| [logging.md](logging.md) | **Logging hub** — log levels, correlation fields, log locations and rotation, topic index |
| [logging-platform.md](logging-platform.md) | Per-component event catalog including platform email; startup validation; configuration sources; setup tool; telemetry subsystem |
| [logging-agents.md](logging-agents.md) | Agent Runtime session/permission/identity events; guardrail events and taxonomy |
| [logging-security.md](logging-security.md) | Multi-tenancy events; quota-exhaustion audit event; super admin and OIDC identity; platform email and account lifecycle events and redaction; security guardrails; secret protection and key custody; certificate lifecycle; internal API boundary |
| [logging-integrations.md](logging-integrations.md) | MCP demo app; API keys and their audit table; third-party client integration |
| [logging-control-center-assistant.md](logging-control-center-assistant.md) | Assistant management tools, MCP OAuth plane, `cc` entity guards, seed, meta-tools, catalog anomalies |
| [logging-conversation-turns.md](logging-conversation-turns.md) | Conversation turn lifecycle, interventions, activity/resume events, grep hints |
| [monitoring.md](monitoring.md) | **Monitoring hub** — monitoring model, readiness and health checks, topic index |
| [monitoring-metrics.md](monitoring-metrics.md) | Key metrics by component, incl. proposed/log-derived series |
| [monitoring-dashboards.md](monitoring-dashboards.md) | Dashboards and panel groups to create |
| [monitoring-alerts.md](monitoring-alerts.md) | Alert names, conditions, severities, first actions |
| [monitoring-tenancy.md](monitoring-tenancy.md) | Tenancy metrics and OTEL dimensions, tenancy alerts, isolation-boundary dashboard/alerts/metrics |

---

## Dashboards

| Dashboard | Purpose |
|-----------|---------|
| **Platform Overview** | One-glance system health: HTTP error rate, active agent instances, active WebSocket connections, scheduler queue depth |
| **Agent Engine** | Instance count per agent type, creation and destruction rate, response latency histogram |
| **MCP Hub** | Tool call rate heatmap by tool and session, error rate, latency p99 |
| **MCP Hub — Passthrough Sessions** | Active passthrough session count, passthrough tool call rate and success rate, JWT extraction rate, JWKS cache hit rate, passthrough tool latency p99 |
| **API Key Access** | API key auth rate by action/outcome, failure breakdown, revoked key attempts, auth latency, load_skills call rate and response size, tool call volume (API key vs certificate) |
| **MCP Demo App** | Tool call rate, JWT validation failures, startup registration status, JWKS/token refresh failures |
| **Scheduling Engine** | Triggered vs. completed job counts over time, scheduler queue depth trend |
| **Infrastructure** | PostgreSQL connection count and query latency, Redis memory and eviction rate, OTEL Collector throughput |
| **Agent Runtime** | Session queue depth, session throughput and failure rate, dispatch latency, active runtime sessions, execution duration, LangGraph node transitions, permission cache hit rate, permission denials |
| **Agent Execution Guardrails** | Guardrail stop trends by reason and agent type, cycle blocks, iteration/timeout/delegation budget pressure, configuration-authoritative delegation-depth stops, conversational token visibility, token fallback activation, terminal stop-category integrity |
| **OIDC Provider Health** | Per-provider reachability gauges, OIDC Discovery latency p99, JWKS cache hit rate, JWKS fetch failure rate, registry reload event count |
| **Super Admin & Auth Pipeline** | Auth pipeline tier distribution (super_admin, oidc_user, oidc_agent, public), super admin login success/failure rate, OIDC JWT validation failures by reason, auth pipeline latency per tier, plus the **Platform Email and Account Lifecycle** panel group (integration state, registration open/closed, delivery outcomes, verification funnel, unverified sign-in refusals, reset/change funnel) |
| **Service Segregation Boundary Enforcement** | Allowed vs denied internal calls by caller type, top deny reasons, unknown caller and certificate mismatch trends, revocation health, internal auth latency, and system-tools unauthenticated rejects |
| **Tenancy** | Tenant resolution outcomes and fail-closed rejections, cross-tenant attempt trends by surface, per-tenant OIDC validation failures, tenant lifecycle activity, per-tenant resource usage / noisy-neighbor share (emitted only while `multi_tenancy_enabled` is on) |
| **Built-in Identities** (panel group on Tenancy) | Per-tenant built-in identity count vs resolved limit (licence or tier default), quota refusals over time, agent types bound to built-ins; token-health panels are captioned "provider-backed identities only" |
| **Secret Protection** | Control Center only: coverage of envelope-protected rows, legacy/plaintext rows remaining, failures by tenant, key state and startup validation, rotation progress/stalled/failed, write-protection rate, verification history |
| **Control Center Assistant** | Delegated `cc____` management-action volume by outcome, permission-denial rate by resource type, delete/out-of-scope rejections, tool latency p99, identity-resolution failures, MCP OAuth auth rejections, assistant seed health, turn watchdog/LLM timeouts, conversational iteration-limit stops, intervention approval/denial/timeout counts, WebSocket disconnect/heartbeat health, and catalog anomalies |
| **Conversational Turn Resume** | Pause → resume funnel, resume success rate, orphaned vs genuinely terminal turns, claim contention, terminal resolutions by reason, checkpoint payload size/storage/purge, resume latency p99, reaper sweep health, activity staleness (all log-derived until counters ship) |

For metric definitions and alert thresholds, see [monitoring.md](monitoring.md) — the entry point for metrics, dashboards, alerts, and tenancy-gated signals.

Agent execution guardrail metrics and alerts are defined in [monitoring-metrics.md](monitoring-metrics.md) and [monitoring-alerts.md](monitoring-alerts.md) under Agent Execution Guardrails.

Control Center Assistant metrics, alerts, and the log-based fallbacks (most assistant signals are log-derived today) are defined in [monitoring-metrics.md](monitoring-metrics.md) and [monitoring-alerts.md](monitoring-alerts.md) under Control Center Assistant.

Conversational activity and resumable-turn metrics, alerts, and the log-derived series behind them are defined in [monitoring-metrics.md](monitoring-metrics.md) and [monitoring-alerts.md](monitoring-alerts.md) under Conversational Turn Resume.

Boundary policy metrics and alerts for internal caller segregation are defined in [monitoring-tenancy.md](monitoring-tenancy.md) under Service Segregation Boundary Enforcement.

Secret protection metrics, alerts, and the dashboard are defined in [monitoring-metrics.md](monitoring-metrics.md), [monitoring-alerts.md](monitoring-alerts.md) and [monitoring-dashboards.md](monitoring-dashboards.md) under Secret Protection.

Built-in agent identity quota metrics and alerts are defined in [monitoring-tenancy.md](monitoring-tenancy.md); the token-health exclusion note is repeated in [monitoring-dashboards.md](monitoring-dashboards.md) and [monitoring.md](monitoring.md).

Platform email and account-lifecycle metrics, alerts, and the dashboard panel group are defined in [monitoring-metrics.md](monitoring-metrics.md), [monitoring-alerts.md](monitoring-alerts.md) and [monitoring-dashboards.md](monitoring-dashboards.md) under Platform Email / Platform Account Lifecycle. Their admission consequence is the point: when platform email is not working, self-serve registration is closed and unverified users cannot sign in while the rest of the platform still looks healthy.

---

## Log Sources

| Source | Access Method |
|--------|---------------|
| Container stdout/stderr (Docker Compose) | `docker compose logs <service>` or via Loki |
| Pod logs (Kubernetes) | `kubectl logs <pod-name>` or via Loki |
| Loki (aggregated) | Query via LogQL in Grafana or Loki API; all services ship structured logs via OTEL Collector |
| Jaeger (distributed traces) | Use `trace_id` from a log line to jump to the correlated trace in Jaeger UI |

For structured log fields and the per-component event reference, see [logging.md](logging.md) — the logging hub — and [logging-platform.md](logging-platform.md) for the per-component catalog.

Agent execution guardrail event taxonomy, required fields, and sensitive-data exclusions are defined in [logging-agents.md](logging-agents.md) under Agent Execution Guardrail Events.

Boundary event catalog and required fields for allowlist enforcement are defined in [logging-security.md](logging-security.md) under Internal API Boundary Log Events.

Multi-tenancy event prefixes (`tenant.resolution.*`, `tenant.claim.*`, `tenant.scope.*`, `tenant.oidc.*`, `tenant.adoption.*`, `tenant.signature.*`, `no_access_to_workspace`) and per-log-file search keywords are defined in [logging-security.md](logging-security.md) under Multi-Tenancy Log Events.

Control Center Assistant events — `cc____` management-tool outcomes, `mcp.oauth.*`, `cc` entity guards, assistant seed, meta-tool dispatch, and catalog anomalies — are defined in [logging-control-center-assistant.md](logging-control-center-assistant.md); the conversation turn lifecycle is in [logging-conversation-turns.md](logging-conversation-turns.md).

Conversation activity and resumable-turn events — activity upsert/hydration/touch, reaper and Terminal Resolver resolutions, pause recorded, checkpoint written/loaded/purged, claim acquired/refused, resume dispatched/de-duplicated, and terminal resolutions by reason — are defined in [logging-conversation-turns.md](logging-conversation-turns.md) under Conversation Activity and Resumable Turn Events.

Secret-protection events — startup key validation, rotation/backfill/adoption failures, the `secret_rotation` audit event, and the never-log list — are Control Center-only (`backend/logs/control-center.log`) and defined in [logging-security.md](logging-security.md) under Secret Protection Log Events; the operator-captured rotation/backfill summaries are described there too.

Built-in agent identity lifecycle lines (`Created built-in AgentIdentity …`, `Retired AgentIdentity …`, `Token refresh refused (kind): …`, `Quota exhausted: …`) and the wording rule for refusals are defined in [logging-agents.md](logging-agents.md) under Agent Identity Lifecycle and Refusal Log Lines.

Platform email events — `platform_email.integration.*`, `platform_email.dispatch.completed`, verification issued/consumed/refused/throttled, registration-availability refusals, unverified sign-in refusals — are Control Center-only and defined in [logging-platform.md](logging-platform.md) under Platform Email Log Events.

Account-lifecycle events — `password.reset.*`, `password.change.*`, the platform-mail dispatch lines consumed by password reset, and the redaction rules for tokens, links, digests and reset-page query strings — are Control Center-only and defined in [logging-security.md](logging-security.md) under Platform Account Lifecycle Log Events.

---

## Production Health Check Targets

The following endpoints must be included in production readiness checklists and uptime monitoring:

| Target | URL | Expected Response |
|--------|-----|-------------------|
| Platform API | `http://<backend-host>:8000/health` | `200 OK` |
| OTEL Collector | `http://otel-collector:13133/` | `200 OK` — any non-200 means telemetry data is being dropped |
| MCP Demo App | `http://mcp-demo-app:9000/health` | `{"status": "ok", "slug": "demo"}` with HTTP 200 |
| Certificate Authority | `http://<backend-host>:8000/api/v1/certificates/ca` | `200 OK` with `expires_at` field — any non-200 means CA is not initialized |
| Control Center health | `http://<cc-host>:8000/health` | `200 OK` — must be healthy before AR and CH can validate against it |
| Agent Runtime health | `http://<ar-host>:8001/health` | `200 OK` — only after CC is healthy |
| Communication Hub health | `http://<ch-host>:8002/health` | `200 OK` — only after CC and Redis are healthy |

Conversational turn readiness (no dedicated endpoint): after startup, `control-center.log` must show the reaper started (`ConversationActivityReaper started`) with no failing-sweep errors, no stale non-terminal activity accumulating, and no sustained `Activity upsert failed` / `Activity hydration failed` / resume-relay 401 lines in `communication-hub.log`. A pause shown as "waiting for your input" must hold a live resume record; see [runbooks/conversational-turn-recovery.md](runbooks/conversational-turn-recovery.md).

Platform email readiness (no dedicated endpoint): the derived integration state is **working**, the most recent delivery attempt succeeded, and self-serve registration is **open**. A `not_configured`, `configured_unverified` or `failing` state means registration is refused for every visitor and unverified users cannot sign in; see [runbooks/platform-email.md](runbooks/platform-email.md).

Account recovery readiness: the platform email integration state is working, the public password-reset capability probe reports email available with the expected link lifetime, and the most recent `password_reset` delivery attempt succeeded; see [runbooks/account-recovery.md](runbooks/account-recovery.md).

---

## Setup Tool

The consolidated `setup` command bootstraps all infrastructure dependencies before any service is started. It is idempotent — safe to run repeatedly on an already-provisioned environment.

### Running the Setup Tool

The setup tool sub-commands are:

- `setup identity` — identity provider (Keycloak realm, clients, admin user)
- `setup database` — database schema verification and default data seeding
- `setup certificates` — certificate authority bootstrapping
- `setup dev` — development environment (combines all of the above)
- `setup verify` — verify all components are in expected state

The setup tool uses its own environment variables for Keycloak administration (`KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`), which must not be set on the runtime services. All sub-commands are idempotent — running `setup identity` on an already-provisioned realm will log `setup.identity.realm_exists` and skip creation.

### Expected Output

Each operation logs structured events to stdout (see [logging-platform.md](logging-platform.md) for the full event reference). On success, `setup verify` emits `setup.verify.all_ok`. On partial failure, it emits `setup.verify.issues_found` with a list of specific issues.

---

## Runbooks

| Runbook | Trigger Symptoms |
|---------|-----------------|
| [oidc-token-failure.md](runbooks/oidc-token-failure.md) | All API endpoints return 401; logs show `JWT validation error` or `JWKS fetch failed` |
| [mcp-credential-error.md](runbooks/mcp-credential-error.md) | MCP tool calls fail with auth errors; logs show `credential decryption failed` or `session not found`; first branch identifies a protection failure vs a genuine credential failure and a built-in identity principal |
| [secret-protection-failure.md](runbooks/secret-protection-failure.md) | Secrets fail to decrypt after a restore or key change; one tenant's secrets fail; rotation stalled or failed; backfill partial; binding/tamper failure; placeholder key in production; startup key validation refused |
| [builtin-agent-identity.md](runbooks/builtin-agent-identity.md) | A built-in identity cannot authenticate to a per-identity MCP server; binding refused at save time; structured quota refusal; delete blocked while referenced; post-provider re-point |
| [passthrough-session.md](runbooks/passthrough-session.md) | Passthrough tool calls fail with 401; logs show `No agent JWT available for passthrough session`; JWT validation failure alert firing; agent identity list empty |
| [agent-instance-limit.md](runbooks/agent-instance-limit.md) | New requests rejected with 429; logs show `max_instances reached for agent_type_id=<id>` |
| [scheduling-job-stuck.md](runbooks/scheduling-job-stuck.md) | Scheduled job triggered but never completes; scheduler queue depth growing |
| [communication-hub-disconnect.md](runbooks/communication-hub-disconnect.md) | Web UI shows disconnected state; agent responses stop; repeated `WebSocket disconnect` in logs |
| [telemetry.md](runbooks/telemetry.md) | Telemetry init failure at startup; no spans in Jaeger; frontend OTEL not initialising; file exporter disk pressure; Logfire or custom exporter credential errors; log level not applying |
| [agent-runtime.md](runbooks/agent-runtime.md) | Resolving stuck sessions, permission failures, OAuth expiry, timeouts, and queue backlogs in the Agent Runtime with LangGraph |
| [agent-execution-guardrails.md](runbooks/agent-execution-guardrails.md) | Triage for cycle blocks, iteration/timeout/delegation budget stops, configuration-authoritative delegation-depth stops (single-agent-type baselines, drill-in log scoping), conversational token continuation behavior, token fallback activation, and stop metadata integrity |
| [certificate-security.md](runbooks/certificate-security.md) | CA initialization failures, certificate expiry and renewal failures, certificate compromise response, agent identity token refresh failures, and token leakage investigation |
| [api-key-auth.md](runbooks/api-key-auth.md) | External agents receive auth errors after key provisioning; `api_key.auth_failed` WARN entries in CH logs; `ApiKeyAuthFailureSpike` alert firing; revoked key still works; `load_skills` returns empty; identity token refresh failures cause proxy errors |
| [service-segregation-boundary-enforcement.md](runbooks/service-segregation-boundary-enforcement.md) | Internal API deny spikes, unknown caller denials, certificate mismatch denials, allowlist contract drift, and revocation check failures |
| [super-admin-lockout.md](runbooks/super-admin-lockout.md) | Cannot log in with super admin; OIDC also unavailable; need emergency access |
| [setup-tool.md](runbooks/setup-tool.md) | CC fails to start with Keycloak config not found; Keycloak admin credentials detected in runtime log; setup command fails with Keycloak admin API unreachable |
| [startup-validation-failure.md](runbooks/startup-validation-failure.md) | Any service fails to start with a `startup.validation.*_failed` log event; service restart loop detected |
| [tenant-signin-failure.md](runbooks/tenant-signin-failure.md) | One or all tenants cannot sign in while the tenancy switch is on; `tenant.resolution` outcome `suspended` or `tenant.oidc.*` failures in `control-center.log`; browser cannot reach `https://<slug>.<base-domain>` |
| [tenant-adoption-and-scope-denials.md](runbooks/tenant-adoption-and-scope-denials.md) | 403/404 spikes after enabling the tenancy switch; `tenant.adoption.*` ERROR or `oidc.registry.*` events in `control-center.log`; suspected cross-tenant isolation probing |
| [tenant-context-missing.md](runbooks/tenant-context-missing.md) | Agent Runtime / Communication Hub reject all internal calls with `tenant context` / `rejected` after enabling the tenancy switch |
| [control-center-assistant.md](runbooks/control-center-assistant.md) | Assistant chat fails with 401/403, permission-denied on actions the UI allows, blank/missing assistant, turns hang or time out, replies not delivered after reconnect, end-session never stops the turn, `cc` entity errors, skill tool-binding failures |
| [conversational-turn-recovery.md](runbooks/conversational-turn-recovery.md) | A conversational turn was thinking/working/waiting across a restart, crash, or failover; a pending confirmation does nothing when answered; a turn says it is no longer resumable; "pause could not be persisted"; activity shows waiting but the turn is not answerable; checkpoint storage growing |
| [third-party-agent-integration.md](runbooks/third-party-agent-integration.md) | `/integrate/*` calls return `origin_denied`, `rate_limited`, `invalid_credential`, or `revoked_credential`; chat hangs with `timeout_or_failed`/`guardrail_*`; client cannot reach tools or MCP hub (input-interface-only) |
| [platform-email.md](runbooks/platform-email.md) | Platform mail not arriving; integration says configured but not working; verification/reset email missing; integration failing; **registration unavailable / says it cannot send**; **existing user locked out after upgrade**; **registered but cannot sign in — email not verified**; route shows not configured after save |
| [account-recovery.md](runbooks/account-recovery.md) | Cannot recover a password; forgot-password shows unavailable; reset link never arrives or is expired/used; reset done but old sessions still work; a network reports "try again later" en masse |

For boundary incidents that involve certificate class or identity problems, use [service-segregation-boundary-enforcement.md](runbooks/service-segregation-boundary-enforcement.md) for initial triage and [certificate-security.md](runbooks/certificate-security.md) for certificate lifecycle remediation.
