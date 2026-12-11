# Technical Specification: aws-deployment-pipeline

## 1. Technical Overview

Production is one AWS account and region: a public ALB with ACM TLS in front of two public workloads (Control Center at `/api/*` and `/ws`, frontend nginx at `/`), private-only Agent Runtime and Communication Hub that reach Control Center through Cloud Map, RDS PostgreSQL 16 and ElastiCache Redis as the only stateful services, and one backend image built once and run three times with different entry point, port and environment. Everything is provisioned as code under `infra/aws/production/` with the environment-specific values kept in one parameter location.

Delivery is exactly two GitHub Actions workflows. Integration runs on a merge to `main`, executes the existing verification suite as a single authoritative gate, and on success publishes commit-SHA-tagged images to ECR. The pre-existing pull-request CI workflow is not a delivery workflow: it keeps developer feedback, gains no AWS credentials and publishes nothing. Deployment consumes that result for the same commit only, assumes a scoped IAM role through GitHub→AWS OIDC federation (no static keys), runs the schema migration as a one-off ECS task, then rolls Control Center → Agent Runtime → Communication Hub → frontend with health gating and a smoke check. A failed gate at any point leaves the previous revision serving.

Hosting rationale and alternative comparison are in `architecture.md` (Hosting Recommendation); this document covers only the technical design and file map.

A second, deliberately non-production path exists for evaluation: `infra/aws/eval/` deploys one `t4g.medium` instance running `docker-compose.eval.yml` behind Caddy, with Postgres, Redis and Keycloak as local containers. It keeps the three backend services in separate containers and isolates Agent Runtime on a network with no route to the database or cache, but it is not the target of the two delivery workflows and holds no managed AWS state.

---

## 2. Component Breakdown

| Component | Responsibility | Source location | Runtime |
|---|---|---|---|
| Integration workflow | Verify a merge (backend lint/tests, frontend lint/type/build/tests, e2e), report one gate result, publish immutable images | `.github/workflows/integration.yml` (new) | GitHub-hosted runner |
| Deployment workflow | Assume scoped role via OIDC, resolve digests, run migration task, roll services in order, smoke check, record deployment | `.github/workflows/deploy.yml` (new) | GitHub-hosted runner |
| AWS foundation stack | Account/region parameters, VPC with 2+ AZs, public/private subnets, NAT, route tables, security groups, tagging | `infra/aws/production/` (new) | CloudFormation deploy (operator-triggered via `scripts/aws/aws.sh`, not per-release) |
| Trust & permissions stack | GitHub OIDC provider, deployment role with branch-scoped trust, least-privilege policy | `infra/aws/production/` (new) | IAM |
| Registry | Two ECR repositories, immutable SHA tags, scan-on-push, lifecycle expiry | `infra/aws/production/` (new) | ECR |
| Secrets & parameters stack | Secrets Manager entries and SSM parameters for runtime secrets and non-secret configuration | `infra/aws/production/` (new) | Secrets Manager / SSM |
| Managed data stack | RDS PostgreSQL 16 subnet group/instance, ElastiCache subnet group/cluster, SG-to-SG ingress | `infra/aws/production/` (new) | RDS / ElastiCache |
| Runtime stack | ECS cluster, Cloud Map private namespace, four task definitions, four services, OTEL collector | `infra/aws/production/` (new) | ECS Fargate |
| Edge stack | ACM certificate, ALB, HTTPS listener, target groups, path rules, DNS record | `infra/aws/production/` (new) | ALB / ACM / Route 53 |
| Control Center | Only DB-connected service; owns CA, vault key, API and WebSocket endpoints | `backend/app/main.py` | ECS service, port 8000 |
| Agent Runtime | Sole agent execution surface; certificate bootstrap from Control Center | `backend/app/agent_runtime/main.py` | ECS service, port 8001, private |
| Communication Hub | Messaging broker, agent gateway, MCP endpoint; Redis client | `backend/app/communication_hub/main.py` | ECS service, port 8002, private |
| Frontend | Static SPA served by nginx with SPA fallback and health endpoint | `frontend/Dockerfile` (production stage) | ECS service, private, behind ALB `/` |
| OTEL collector | Receives OTLP from all workloads; export targets supplied by configuration | `infra/otel-collector-config.yaml` | ECS service, private |

---

## 3. API Changes

**No application API changes.** No endpoint is added, removed or modified by this change, and no request/response contract changes. The platform exposes the same REST and WebSocket surface it exposes today; only the ingress and hosting change. The items below are *operational* interfaces the delivery path depends on.

| Operational interface | Shape | Notes |
|---|---|---|
| ALB route `/api/*`, `/gateway/*`, `/health` | HTTPS → Control Center target group, port 8000 | Replaces the Compose reverse-proxy `/api/`, `/gateway/` and `/health` rules. Omitting `/gateway/*` breaks Agent Gateway calls; omitting `/health` breaks edge checks. |
| ALB route `/ws` (and sub-paths) | HTTPS → Control Center target group, WebSocket upgrade preserved | Sticky sessions and idle timeout configured on the target group. |
| ALB route `/mcp*` | HTTPS → Communication Hub target group, port 8002 | **Pending product ratification** (see §9). Required for external MCP clients; the `/internal/*` endpoints are never routed here. Until ratified, MCP requests return the documented 404. |
| ALB default route `/` | HTTPS → frontend target group | Static assets and SPA deep links. |
| Health endpoint, Control Center | `GET /health` on 8000 | Public through the ALB; already returns status, service, version and CA expiry. |
| Health endpoint, Agent Runtime | `GET /health` on 8001 | Internal only; no ALB listener. |
| Health endpoint, Communication Hub | `GET /health` on 8002 | Internal only; no ALB listener. |
| Internal service name | `control-center.<private-namespace>:8000` | Cloud Map A record; consumed by `CONTROL_CENTER_URL` in AR/CH. |
| Internal certificate bootstrap | Control Center internal bootstrap route used by AR/CH at startup | Existing route; only its reachability path changes. |
| Image registry | `backend` and `frontend` repositories; deployed tag is the commit SHA | `latest` is never deployed. |
| Integration trigger | Merge/push to `main` | One authoritative result per commit. |
| Deployment trigger | Successful integration result for the same commit | No manual bypass. |
| Migration interface | One-off ECS task from the Control Center task definition with command override to migrate to head | Exit code is the gate. |

Routing parity note: the local reverse proxy forwards `/api/`, `/gateway/`, `/ws/` and `/health` to the backend, so the ALB rule set carries all four to Control Center. The frontend builds a `VITE_MCP_ENDPOINT` pointing at the Communication Hub; that ingress is the one routing path still awaiting a product decision (§9), because exposing CH is a security-relevant choice. No path is silently dropped: `/gateway/*` and `/health` are included, and `/mcp*` carries an explicit pending decision with a documented 404 fallback.

---

## 4. State Management

**Frontend is build-time configured.** The SPA reads `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, `VITE_OIDC_AUTHORITY`, `VITE_OIDC_CLIENT_ID` and the `VITE_OTEL_*` values at compile time; they are baked into the static bundle. The deployment pipeline injects them as build inputs when the frontend image is produced, so changing any of them requires a new image and a release — there is no runtime configuration file or server-side injection in the frontend container. This is a deliberate trade: the artefact that is verified is exactly the artefact that ships. Backend service URLs are therefore expressed relative (`/api/v1`, `/ws`) so that environment differences do not force bundle changes.

**Backend is start-time configured.** Configuration arrives as environment variables on the task definition at task start, with secrets referenced (not values) from the managed secret store. Environment values take precedence over file-based configuration, and the resolved source for each connection is logged at startup. Nothing is written into the image.

| State | Owner | Lifetime |
|---|---|---|
| Relational data and schema | RDS PostgreSQL 16 | Survives every application release; schema advanced by the migration task. |
| Cache/session-adjacent data | ElastiCache Redis | Survives application task replacement; not relational state. |
| CA key + certificate | Managed secret store (or shared filesystem), restored by Control Center | Must outlive every Control Center task; regeneration prohibited while custody is populated. |
| Credential-vault key | Managed secret store | Stable across all deployments; loss makes stored tenant secrets unreadable. |
| Service bootstrap keys | Managed secret store | Stable on both sides; a one-sided rotation breaks certificate bootstrap. |
| Running version | Task environment + deployment record | Recomputed each release; used for live-version lookup. |

No frontend application state model changes.

---

## 5. Data Access Patterns

| Service | Relational DB | Cache | Access path |
|---|---|---|---|
| Control Center | Yes — the only consumer | Yes | Async SQLAlchemy over the private network; credentials injected at task start; database SG admits only the Control Center SG. |
| Agent Runtime | **None** | None | Reaches Control Center over Cloud Map for contracts and permissions; executes agents locally; holds no DB address, name, user or password. |
| Communication Hub | **None** | Yes | Relays and brokers; reaches Control Center over Cloud Map; holds no DB credentials. |
| Frontend | None | None | Browser → ALB → Control Center REST/WebSocket only. |

Why AR/CH have no database access: the platform's top-priority rules make Control Center the sole database consumer and forbid agents (which run only in Agent Runtime) from receiving sensitive data such as credentials. Any data AR/CH needs is obtained through internal Control Center calls carrying signed tenant headers, so a compromised or misconfigured AR/CH task cannot read or mutate platform state directly. The delivery path enforces this in three places: the task definitions contain no database variables, the database security group admits only the Control Center group, and a guardrail check fails the build if a database variable appears on AR/CH or if the database secret is referenced outside Control Center. Network reachability alone is not treated as the control — credentials and security-group scoping are.

---

## 6. Code Reference Map

| Symbol | Type | Description | File |
|---|---|---|---|
| `ci.yml` jobs (lint, backend tests, frontend lint/build/test, e2e, dependency check) | workflow | Existing verification body reused as the integration gate body; its main-branch trigger moves to `integration.yml`, pull-request trigger retained here. | `.github/workflows/ci.yml` |
| `integration.yml` | workflow (new) | Merge-to-`main` verification, single aggregate gate, SHA-tagged image publication. | `.github/workflows/integration.yml` |
| `deploy.yml` | workflow (new) | OIDC role assumption, digest validation, migration task, ordered rollout, smoke checks, deployment record. | `.github/workflows/deploy.yml` |
| `BackendImage` (`APP_MODULE`, `APP_PORT`, `CMD`) | container build definition | Single backend image for all three services; the `prod` target drops dev extras and reload and runs non-root. Default (`dev`) target keeps docker-compose behaviour. | `backend/Dockerfile` |
| `FrontendImage` | container build definition | Multi-stage static build served by nginx on port 80; the `prod` target replaces the dev server used by Compose. | `frontend/Dockerfile` |
| `nginx.prod.conf` | config (new) | Production SPA server: `/health`, immutable `/assets/`, SPA fallback. | `frontend/nginx.prod.conf` |
| `aws.sh` | script (new) | Local deployment driver: `preflight`, `deploy`, `build`, `migrate`, `start`, `stop`, `status`, `logs`, `identity`, `destroy`. | `scripts/aws/aws.sh` |
| `00-foundation.yaml` … `70-services.yaml` | infrastructure stack (new) | Seven CloudFormation stacks plus the identity stack, one file per bounded concern, under the parameter location `infra/aws/production/params.env`. | `infra/aws/production/` |
| `eval.sh` | script (new) | Cheap evaluation path: one EC2 instance, `docker-compose.eval.yml`, Caddy TLS; `deploy/update/start/stop/status/logs/destroy`. | `scripts/aws/eval.sh` |
| `docker-compose.eval.yml` | compose definition (new) | Evaluation topology: Postgres/Redis/Keycloak + three segregated backend containers + nginx + Caddy, split across `app` and `data` networks. | `docker-compose.eval.yml` |
| Compose nginx `location` rules (`/api/`, `/gw`-style, `/ws/`, `/health`, `/`) | reverse-proxy config | Source of truth for path-routing parity that becomes ALB listener rules. | `infra/nginx/nginx.conf` |
| Local service topology and dependency order (`depends_on`, `condition: service_healthy`) | compose definition | Local reference for start order (CC before AR/CH) and for the per-service environment shape production must reproduce. | `docker-compose.yml` |
| `AwsFoundationStack` | infrastructure stack (new) | VPC, subnets, NAT, route tables, security groups, tags. | `infra/aws/production/` |
| `DeploymentIdentityStack` | infrastructure stack (new) | GitHub OIDC provider, deployment role, trust policy, least-privilege policy. | `infra/aws/production/` |
| `RegistryStack` | infrastructure stack (new) | ECR repositories, immutability, scan-on-push, lifecycle. | `infra/aws/production/` |
| `SecretsStack` | infrastructure stack (new) | Secrets Manager entries, SSM parameters, CA custody location. | `infra/aws/production/` |
| `DataStack` | infrastructure stack (new) | RDS PostgreSQL 16, ElastiCache Redis, subnet groups, SG-to-SG ingress. | `infra/aws/production/` |
| `RuntimeStack` | infrastructure stack (new) | ECS cluster, Cloud Map namespace/records, task definitions, four services, OTEL collector. | `infra/aws/production/` |
| `EdgeStack` | infrastructure stack (new) | ACM certificate, ALB, listeners, target groups, rules, DNS record. | `infra/aws/production/` |
| `build-and-push` | script (new) | Builds both images once, tags by commit SHA, pushes, emits digests. | `scripts/` |
| `check-segregation` | script (new) | Fails when AR/CH carry any database variable, when the DB secret is referenced outside CC, or when DB ingress is wider than the CC group. | `scripts/` |
| `check-secret-continuity` | script (new) | Pre-rollout drift check for vault key, CA material and bootstrap keys. | `scripts/` |
| `resolve_cert_path` | function | Resolves relative certificate paths against the backend root, independent of process CWD. | `backend/app/core/cert_paths.py` |
| `ensure_cert_files_exist` | function | Startup fail-fast when configured certificate files are missing. | `backend/app/core/cert_paths.py` |
| `initialize_ca` | async function | Loads CA from disk, then from encrypted env custody, then generates; must restore rather than regenerate in production. | `backend/app/services/certificate_authority.py` |
| `_persist_ca_to_disk` | function | Writes CA key/cert for the task's lifetime; production custody is external and authoritative. | `backend/app/services/certificate_authority.py` |
| `_CA_STORAGE_DIR` | constant | Task-local CA path (`certs/control-center`); explains why external custody is required on Fargate. | `backend/app/services/certificate_authority.py` |
| `issue_agent_certificate` / `issue_service_certificate` | async functions | Issue 24h agent-instance and 30d service certificates; depend on stable CA material. | `backend/app/services/certificate_authority.py` |
| `validate_certificate` | async function | Validates presented certificates; used by AR/CH-facing internal routes. | `backend/app/services/certificate_authority.py` |
| `InternalBootstrapRouter` / `bootstrap_service_certificate` | router / endpoint | Internal route AR and CH call at startup with their bootstrap key. | `backend/app/api/v1/internal/bootstrap.py` |
| `computed_database_url` | property | Assembles the DB URL from per-component variables; only Control Center receives them. | `backend/app/core/config.py` |
| `computed_redis_url` | property | Assembles the cache URL from per-component variables; used by CC and CH. | `backend/app/core/config.py` |
| `log_config_sources` | method | Logs the resolved source of each connection at startup; used to verify secret injection and precedence. | `backend/app/core/config.py` |
| `health_check` (Control Center) | endpoint | Returns status, service, version and CA expiry; ALB target health and smoke check. | `backend/app/main.py` |
| `health_check` (Agent Runtime) | endpoint | Returns status, service, version and certificate expiry; ECS health gate. | `backend/app/agent_runtime/main.py` |
| `_load_certificate` (Agent Runtime) | async function | Loads or bootstraps the instance certificate; fails startup with an actionable message when CC is unreachable. | `backend/app/agent_runtime/main.py` |
| `health_check` (Communication Hub) | endpoint | Returns status, service, version and certificate expiry; ECS health gate. | `backend/app/communication_hub/main.py` |
| `_load_certificate` (Communication Hub) | async function | Loads or bootstraps the service certificate from CC at startup. | `backend/app/communication_hub/main.py` |
| Alembic migration set | directory | Ordered schema revisions applied by the one-off migration task. | `backend/alembic/` |
| `run_migrations_online` | function | Migration execution entry point used by the task command override. | `backend/alembic/env.py` |
| `ParthenonManager` (`parthenon.ps1`) | script | Local operator entry point; documents the start order and health probes production must reproduce, and remains the local-dev path. | `parthenon.ps1` |
| `restart-backend.sh` | script | macOS local restart with per-service bootstrap keys; the local analogue of certificate bootstrap ordering. | `scripts/restart-backend.sh` |

---

## 7. Secrets & Configuration Matrix

`SM` = AWS Secrets Manager, `SSM` = SSM Parameter Store (plain), `TF` = task definition environment (non-sensitive literal/reference).

| Name | Kind | Stored in | Control Center | Agent Runtime | Communication Hub | Frontend |
|---|---|---|---|---|---|---|
| `POSTGRES_HOST` / `POSTGRES_PORT` | config | SSM | yes | **no** | **no** | no |
| `POSTGRES_DB` | config | SSM | yes | **no** | **no** | no |
| `POSTGRES_USER` | sensitive config | SM | yes | **no** | **no** | no |
| `POSTGRES_PASSWORD` | secret | SM | yes | **no** | **no** | no |
| `DATABASE_URL` (fallback form) | secret | SM | yes (only if per-component form is unused) | **no** | **no** | no |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_DB` | config | SSM | yes | no | yes | no |
| `REDIS_PASSWORD` (cache auth token) | secret | SM | yes | no | yes | no |
| `SECRET_KEY` | secret | SM | yes | yes | yes | no |
| `CREDENTIAL_VAULT_KEY` | secret | SM | yes | **no** | **no** | no |
| `CA_PRIVATE_KEY_ENCRYPTED` / CA custody reference | secret | SM (or shared filesystem) | yes | no | no | no |
| `AGENT_RUNTIME_BOOTSTRAP_KEY` | secret | SM | yes | yes | **no** | no |
| `COMM_HUB_BOOTSTRAP_KEY` | secret | SM | yes | **no** | yes | no |
| `OIDC_ISSUER_URL` | config | SSM | yes | yes | yes | baked at build |
| `OIDC_CLIENT_SECRET` | secret | SM | yes | no | no | no |
| `OIDC_CLIENT_ID` (public client) | config | SSM | yes | no | no | baked at build |
| `CONTROL_CENTER_URL` (Cloud Map name) | config | SSM | n/a | yes | yes | no |
| `ENVIRONMENT` | config | TF | yes | yes | yes | n/a |
| `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_SERVICE_NAME` / `OTEL_ENABLED` | config | SSM/TF | yes | yes | yes | baked at build |
| `APP_VERSION` (release identity) | config | TF per revision | yes | yes | yes | baked at build |
| `AGENT_CERT_PATH` / `COMM_HUB_CERT_PATH` / `CA_CERT_PATH` and key paths | config | TF | n/a | yes | yes | no |
| `VITE_API_BASE_URL` / `VITE_WS_BASE_URL` | config | build input | n/a | n/a | n/a | baked at build |
| `VITE_OIDC_AUTHORITY` / `VITE_OIDC_CLIENT_ID` | config | build input | n/a | n/a | n/a | baked at build |
| `VITE_OTEL_COLLECTOR_URL` / `VITE_OTEL_SERVICE_NAME` | config | build input | n/a | n/a | n/a | baked at build |

Database rows are Control-Center-only by construction: no AR/CH row in this table has a database entry, and the guardrail check fails the build if one appears on their task definitions. AR and CH receive no `POSTGRES_*`, no `DATABASE_URL` and no database secret reference.

---

## 8. Deployment Sequence

Runtime order per release, with the failure behaviour at each gate. Every gate is fail-closed: the previous revision keeps serving and no later step runs.

| # | Step | Gate | Failure behaviour |
|---|---|---|---|
| 1 | Merge to `main` triggers Integration; all verification jobs run | Every check must pass and the aggregate gate must report pass | No image is built or pushed; no deployment run is created; the merge is visibly unverified. |
| 2 | Build both images once, tag by commit SHA, push to ECR, publish digests | Push succeeds and digests are recorded | Deployment never starts; there is no partial release because services are untouched. |
| 3 | Deployment starts for the same commit; assume scoped role via OIDC | Integration result is success for that exact SHA; role assumption succeeds | Run fails before any AWS mutation; no fallback credential path exists. |
| 4 | Resolve and validate image tags/digests | Both tags exist and match recorded digests | Abort before any task-definition registration or service update. |
| 5 | Run schema migration as a one-off ECS task | Task exit code is zero | Rollout aborted; previous Control Center revision keeps serving; platform is not left half-upgraded (migration itself may need a forward fix). |
| 6 | Register Control Center revision, update service, wait for stability and `/health` | Service reaches steady state and health passes | Circuit breaker reverts to the previous revision; deployment recorded failed; AR/CH/frontend not updated. |
| 7 | Update Agent Runtime, wait for health and certificate bootstrap | Steady state and `/health` pass; CC still healthy | AR reverts; CH and frontend not updated; deployment fails with the dependency message from the AR logs. |
| 8 | Update Communication Hub, wait for health and certificate bootstrap | Steady state and `/health` pass; CC still healthy | CH reverts; frontend not updated; deployment fails. |
| 9 | Update frontend service | Steady state and health endpoint pass | Frontend reverts; backend release stands; deployment recorded failed at the frontend gate. |
| 10 | Smoke check through the public hostname: `/health`, `/api` response, sign-in surface, SPA deep link, WebSocket handshake | All checks pass | Deployment recorded failed; operators follow the documented rollback (previous SHA, no rebuild) subject to the forward-only schema constraint. |
| 11 | Record deployment (SHA, change, author, start/end, outcome) and expose live version | Record exists and matches the running task image/version | Missing record is itself a pipeline failure; live version is still readable from the service image tag. |

Cold-start ordering is a property of steps 6–8: Control Center must be healthy before AR and CH are updated, because each obtains its certificate from Control Center at startup. A service that cannot reach Control Center fails visibly rather than looping silently, and the deployment is reported failed.

Rollback is the same sequence with an earlier verified SHA and no build step; it is safe only while the applied schema still supports the previous revision.

---

## 9. Open Parameters

Values that must be chosen per deployment and are **not** fixed by this design. They are consumed from the single parameter location under `infra/aws/production/`.

| Parameter | Why it is open | Suggested starting point |
|---|---|---|
| AWS account ID and region | Single-account/single-region is fixed; the specific values are deployment inputs. | One production account, region chosen for latency and service availability. |
| Production hostname and DNS zone | Needed for ACM validation and the ALB listener; not specified by the PRD. | A dedicated subdomain under an existing hosted zone. |
| RDS instance class, storage, Multi-AZ | Cost/availability trade-off, explicitly out of scope for tuning. | Small burstable class, Multi-AZ off initially, backups on. |
| ElastiCache node type and replica count | Same cost/availability trade-off. | Smallest node with encryption in transit, one node. |
| ECS task vCPU/memory per service and desired counts | Workload sizing is not fixed by the PRD; must fit predictable baseline cost. | Minimum viable Fargate sizes; single task per service initially, AR/CH scaled independently. |
| Cloud Map namespace name | Design fixes private DNS, not the literal name. | `parthenon.local` or an organisation-specific private namespace. |
| CA custody mechanism | Design fixes "restore, not regenerate"; the store may be Secrets Manager or a shared filesystem mount. | Secrets Manager entry holding the encrypted key and certificate. |
| Certificate-authority restore hook | Current code reads an encrypted CA value from settings and falls back to task-local disk; the production mapping of that value must be confirmed against the secret key name. | One secret holding the encrypted CA key; loaded before certificate issuance. |
| Identity provider mode in production | Architecture recommends an external OIDC provider; bundled Keycloak remains supported and would add a stateful workload plus its own database. | External OIDC provider. |
| `/gateway/*` routing | **Resolved:** the local reverse proxy forwards it, so the ALB carries an explicit `/gateway/*` rule to Control Center (see §3). Keep the rule even if unused today — its absence fails closed with a visible 404, which is tolerable, but it silently breaks Agent Gateway callers. | Rule included. |
| Public MCP endpoint | The frontend's `VITE_MCP_ENDPOINT` defaults to the Communication Hub, which has no general ALB listener. External MCP clients need a decided ingress path. | Ratify exposing `/mcp*` → CH (with `CH_MCP_PROTOCOL_SERVER_ENABLED` on) or publish a different endpoint; do not silently expose CH's other paths. |
| Frontend container port | The production image swaps the dev server for nginx; the listen port is an implementation choice. | Unprivileged nginx port behind the ALB target group, defaulting to 80. |
| Telemetry export targets | Design fixes "configured per environment, not baked in"; targets depend on the operator's backend. | Collector accepts OTLP; export target set by configuration. |
| Backup retention and maintenance windows | Operational policy, not fixed by the PRD. | Automated backups with a retention period approved by the operator. |
