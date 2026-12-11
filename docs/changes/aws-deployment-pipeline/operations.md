# Operations Notes: Production Delivery Pipeline on AWS

Change: `aws-deployment-pipeline` · Applies to the ECS Fargate production environment only. Local Compose behaviour is unchanged.

Operational premise: five long-running ECS services (Control Center, Agent Runtime, Communication Hub, frontend, OTEL collector) behind one ALB, with RDS and ElastiCache as managed state. Only Control Center touches the database; AR and CH hold no database credentials; AR and CH obtain short-lived certificates from Control Center at startup.

---

## 1. Monitoring

### 1.1 Signals and thresholds

| Area | Signal | Why it matters | Threshold / action |
|---|---|---|---|
| ALB | Target 5xx count (per target group) | First symptom of a bad release or an unhealthy dependency | >1% of requests over 5 min → page |
| ALB | ELB 5xx count | ALB-level failure (no healthy target, TLS, timeout) | Any sustained >0 for 5 min → page |
| ALB | Target response time p95 | CC degradation before errors appear | Set during implementation once a baseline exists (parameter) |
| ALB | `UnHealthyHostCount` per target group | A task failing health checks is being drained | ≥1 for 5 min → warn; all targets unhealthy → page |
| ALB | Rejected/target connection errors | Port or security-group mismatch after a rollout | >0 sustained → warn |
| ECS | Running vs desired task count, per service | A service that cannot stabilise is a failed deployment | Running < desired for 10 min → page |
| ECS | CPU / memory utilisation, per service | Sizing and leak detection | Set during implementation; alarm at a fixed percentage of the task's own limit (parameter) |
| ECS | Deployment failures / circuit-breaker activations | The deployment gate doing its job | Any activation → deployment failure record + warn |
| ECS | Stopped tasks with a non-zero exit | Crash loop, failed bootstrap, migration failure | Any → warn; repeated within 15 min → page |
| RDS | `DatabaseConnections` | Pool size × task count vs instance ceiling | Alarm at ~80% of the instance's max (parameter after pool sizing) |
| RDS | `CPUUtilization`, `FreeableMemory` | Saturation before errors | Set during implementation (parameter) |
| RDS | `FreeStorageSpace` | Growth trend; migration-heavy releases | Alarm at a fixed headroom (parameter) |
| RDS | Age of latest restorable backup | Backup silently disabled = no recovery | >26h (daily backup + window) → page |
| ElastiCache | `Evictions` | Cache pressure; CH behaviour degrades | >0 sustained → warn (a single eviction is normal) |
| ElastiCache | `DatabaseMemoryUsagePercentage` | Approaching eviction | >80% → warn (parameter) |
| ElastiCache | `CurrConnections`, `CacheHitRate` | Connection leaks and cache effectiveness | Set during implementation |
| Migration | One-off migration task exit code | The release gate | Non-zero → deployment failed; alarm on the task's stopped reason |
| Deployment | Workflow run result and duration | Delivery health and regression in lead time | Failed run → notify the release owner |

### 1.2 Certificate expiry — treat as an outage class, not housekeeping

| Certificate | Validity | Renewal | How it fails | What to monitor |
|---|---|---|---|---|
| Agent-instance (AR) | 24h | AR background loop renews at ~80% of lifetime (~19h) | Renewal cannot reach CC (network, CC unhealthy, key mismatch) → AR logs "expired without renewal", exits, and the replacement task bootstraps a fresh one. Consequence: a task-replacement loop every 24h and in-flight work lost. | Task replacement count for AR; the renewal-failure log line; a remaining-lifetime gauge if one is added |
| Service (CH) | 30d | CH background loop, same 80% pattern | Same shape as AR, slower to appear | Same signals for CH |
| Service (CC's own) | 365d | CC self-renewal when ≤`CC_SERVICE_CERT_RENEWAL_DAYS` (default 30) remain | **`/health` does not report it** (it reports CA expiry, 10 years). An expiry breaks every CC→AR/CH internal call while health stays green. | The renewal log line; a remaining-lifetime gauge is the reliable control |
| CA | 10 years | Never regenerated while custody is populated | A regenerated CA invalidates every issued certificate at once | Presence and fingerprint of the custody entry; "Initialized new CA certificate" must **never** appear after bootstrap |

A missing renewal is an outage, so the alert is on the *absence* of the renewal signal, not only on expiry. Where a remaining-lifetime gauge is available, warn at <6h for agent-instance certificates and <7d for service certificates; otherwise alarm on the renewal-failure log line.

### 1.3 Telemetry already emitted

- All three backend services export traces, metrics and logs over OTLP when `OTEL_ENABLED` is on, tagged by `OTEL_SERVICE_NAME` — point them at the collector task, never at an external endpoint directly.
- The frontend emits browser traces and web-vitals metrics from a config resolved by Control Center, not from build-time variables.
- Every `/health` returns `status`, `service`, `version` and `cert_expires_at` — `version` is the live release identity.
- Structured JSON logs carry shared correlation fields, so one request can be followed CC → CH → AR through the collector.
- Container insights on the ECS cluster supplies the CPU/memory/task-count series above without custom instrumentation.

---

## 2. Logging

### 2.1 Where logs go

| Stream | Destination | Notes |
|---|---|---|
| Control Center | CloudWatch Logs group `/ecs/parthenon-control-center` | Includes startup dependency validation and certificate-authority lines. |
| Agent Runtime | `/ecs/parthenon-agent-runtime` | Certificate bootstrap success/failure, renewal attempts, execution lifecycle. |
| Communication Hub | `/ecs/parthenon-communication-hub` | Certificate bootstrap, Redis connectivity, MCP protocol registration, routing decisions. |
| Frontend (nginx) | `/ecs/parthenon-frontend` | Access log and health-path probes only. |
| OTEL collector | `/ecs/parthenon-otel-collector` | Export diagnostics — the first place to look when telemetry stops. |
| Migration task | Same group as Control Center (same task definition) | Distinguish by stream prefix; consider a dedicated stream prefix for migrations so release gates are searchable. |
| Deployment | GitHub Actions run log | Immutable, reviewable without console access; carries SHA, digests and gate results. |

Retention per group is a parameter; set it explicitly rather than inheriting "never expire".

### 2.2 Why file logging must be switched off

`docker-compose.yml` configures `TELEMETRY__EXPORTERS` as `file` + `otlp`, with `TELEMETRY__FILE__PATH=logs/<service>.log`, 10 MB max size and 5 backups. That is a local-development convenience and is unsuitable on Fargate:

- task storage is ephemeral and destroyed with the task, so the files vanish at exactly the moment you need them;
- each task writes its own copy, so "the" log file is whichever task you happen to be on;
- rotation keeps 5 files per task and silently discards the rest;
- the image runs as a non-root user, and the application log directory is not guaranteed writable.

Production value: `otlp` only. Logs then reach the collector and its export target, are retained centrally, and survive task replacement. Keep the file exporter for Compose only.

### 2.3 Startup messages to look for

| Message shape | Meaning | Action if wrong |
|---|---|---|
| Resolved configuration-source lines (one per connection) | `log_config_sources` reports where each value came from | If a connection resolves to a file or default instead of the environment, the task definition is missing an environment reference. |
| "Loaded CA from disk" / "Loaded CA from environment" | CA restored from custody | Expected on every cold start. |
| **"Initialized new CA certificate"** | A new CA was generated | **Incident.** Custody was empty or unusable. Every issued certificate is now untrusted. |
| "Certificate Authority initialized" | CA ready, serial and expiry logged | Compare the key fingerprint with the previous task, not the serial. |
| "certificate loaded successfully" (AR/CH) | Bootstrap or load succeeded | Expected. |
| "startup FAILED: … certificate could not be loaded or bootstrapped" (AR/CH) | Certificate bootstrap failed; the message names the paths and the expected variables | Check CC health first, then the bootstrap key, then `CONTROL_CENTER_URL`. |
| "Redis connectivity verified" (CH) | Cache reachable | If absent, CH will fail its startup gate. |
| "MCP protocol server enabled and registered" (CH) | `/mcp` is live | If it says "disabled", external MCP clients get a 404 by config, not by networking. |
| Dependency-validation failure at CC startup | PostgreSQL, OIDC or Redis unreachable | The service fails fast by design; fix the dependency, not the timeout. |
| `config.keycloak_admin_detected_in_runtime` warning | Keycloak admin credentials reached a runtime service | Remove them from the task definition; they belong to the one-time setup tool only. |

---

## 3. Common Issues

| # | Symptom | Likely cause | Resolution |
|---|---|---|---|
| 1 | API returns 500s immediately after a deployment, while CC `/health` is green | Schema migration was not applied (task skipped, or the database is behind head) | Compare `alembic current` with the newest revision; run the migration task; confirm the release actually executed the migration gate. |
| 2 | AR or CH will not start; logs show "no certificate manager available" / "certificate could not be loaded or bootstrapped" | Bootstrap key mismatch (rotated on one side only), CC not healthy yet, wrong `CONTROL_CENTER_URL`, or `SERVICE_BOOTSTRAP_KEY` missing | Confirm CC is healthy and resolvable from the task, then compare the two bootstrap key values without printing them. Roll AR/CH only after CC is stable. |
| 3 | Certificate rejections across all services after a task replacement; CC log contains "Initialized new CA certificate" | The CA was regenerated because custody never loaded (the `CA_PRIVATE_KEY_ENCRYPTED` path is not wired today) | Restore custody, redeploy CC pinned to the previous revision, force AR/CH re-bootstrap, and fix the restore path before the next release. Every previously issued certificate is now untrusted. |
| 4 | CC returns 5xx/timeouts under load; logs show connection-pool or "too many connections"; RDS connections near maximum | Pool size × task count exceeds the instance ceiling, or a bad release is leaking sessions | Recompute pool size × desired count against the instance limit; scale tasks down while triaging; raise the instance ceiling only after the pool arithmetic is understood. |
| 5 | A target group reports all targets unhealthy while the same request succeeds inside the task | Port or path mismatch between task definition and target group (e.g. TG on 80 vs task on 5173; frontend probed on `/health`, which belongs to CC; CC probed on a frontend-only path) | Match the container port to the TG port and give each TG a path its own container serves. Target-group health checks bypass listener rules — do not assume the public routing applies. |
| 6 | UI loads but every call fails (network error, CORS, wrong origin, sign-in loops) | The bundle was built with dev or wrong `VITE_*` values | Rebuild with production `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, `VITE_OIDC_AUTHORITY`, `VITE_OIDC_CLIENT_ID`, `VITE_MCP_ENDPOINT`. These are build-time only; there is no runtime override. |
| 7 | Auth fails everywhere, stored tenant secrets cannot be decrypted, or CC refuses to start in production with a weak-key error | A secret was rotated accidentally, or `CREDENTIAL_VAULT_KEY` differs between a new task and existing data | Identify the active `CREDENTIAL_VAULT_KEY_ID`, restore the original value, and use the documented rotation procedure (previous-key) — never replace the key in place. Reverting a reference does not un-rotate a value. |
| 8 | CH starts but messaging and broker paths fail; startup shows a Redis connection error or timeout | ElastiCache unreachable — missing CH ingress, wrong host/port in `REDIS_URL`, TLS or auth-token mismatch, or no route from the subnet | Verify cache-group ingress from the CH security group, verify the secret value, verify the auth token and TLS mode. AR must still have no Redis access — do not "fix" it by opening the cache to AR. |
| 9 | Migration task exits non-zero: "type … already exists" | A PostgreSQL enum was created by model import before the migration ran, or the migration used a creating enum type | Correct the migration (non-creating enum / existence guard), publish a new SHA, re-run. Forward fix only. |
| 10 | Migration task fails partway and the database sits at an intermediate revision | Non-transactional DDL in the revision (e.g. concurrent index build) or a lock/timeout | The rollout is already stopped. Inspect `alembic current` and the created objects, then complete the revision forward. Do not trigger an automatic downgrade. |
| 11 | External MCP clients get 404 at `/mcp` | `CH_MCP_PROTOCOL_SERVER_ENABLED` is false (default), or the `/mcp*` ALB rule was not added because public MCP ingress is not ratified | Enable the flag and add the rule only when the product decision is made. Otherwise the 404 is the intended fail-closed behaviour — never expose CH's `/internal/*` to compensate. |
| 12 | Agent gateway links and `/health` return the SPA or 404 | The ALB rule set omitted `/gateway/*` or `/health` | Add the missing rules. Compare the rule set against `infra/nginx/nginx.conf` path by path; this is the parity check that prevents a silent regression. |
| 13 | The AR task is replaced repeatedly; its log ends with "Agent certificate expired without renewal" | Renewal could not reach CC (CC unhealthy, key changed, network) and the 24h certificate expired | Verify CC reachability and bootstrap-key continuity. The replacement bootstraps a new certificate, but the cause recurs every 24h until fixed. |

---

## 4. Master Operations Update Instructions

Target: `docs/master/operations/`.

| File | What to add / change |
|---|---|
| `monitoring-metrics.md` | Add the production infrastructure series — ALB (target 5xx, ELB 5xx, p95, healthy/unhealthy targets), ECS (running vs desired, CPU, memory, stopped-task exits), RDS (connections, CPU, storage, backup age), ElastiCache (evictions, memory, connections) — and a certificate remaining-lifetime series per service. Mark every threshold that is sizing-dependent as a parameter. |
| `monitoring-alerts.md` | Add the alert rows from §1.1 and the certificate-expiry alerts from §1.2, with severity and first action. Include the two alerts that catch silent failure: "Initialized new CA certificate" after bootstrap, and absence of the certificate-renewal signal. |
| `monitoring-dashboards.md` | Add a **release/production health** dashboard: live version per service, most recent deployment outcome, target-group health, service running-vs-desired, migration task result, certificate remaining lifetime. |
| `logging-platform.md` | Add the production log-destination table (one CloudWatch group per service, migration logs in the Control Center group), the rule that production sets `otlp`-only exporters, and the startup message table from §2.3 including the CA-regeneration line as an incident signal. |
| `README.md` | Add the quick-reference answers an on-call needs on one screen: where the live version is found, where the last deployment result is found, and the first three checks for a failed release. Note the startup-ordering dependency (CC before AR/CH) as a known characteristic. |
| `runbooks/` | Add: *release failed / return to previous revision* (pins each service, verifies version, records the rollback); *certificate bootstrap failure* (CC-health-first diagnostic order); *certificate expiry / renewal missing* (per-service validity and renewal window); *migration task failure* (transactional vs non-transactional, forward fix); *CA custody restore failure* (the highest-severity case). Cross-link rather than duplicate `startup-validation-failure.md` and `certificate-security.md`. |
