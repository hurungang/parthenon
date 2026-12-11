# Test Plan: aws-deployment-pipeline

## 1. Test Strategy

Most of this change is infrastructure and delivery automation, not application behaviour. There is no new API, no schema change and no UI, so the bulk of the "tests" are **contract assertions about the delivery path** plus **verification that a deployed environment behaves as designed** — not application unit tests.

Four layers, cheapest-first:

| Layer | What it proves | Where it runs | Blocking? |
|---|---|---|---|
| **1. Pipeline policy / contract tests** | The delivery path itself obeys the rules: exactly two delivery workflows, no static AWS keys, deployment gated on the same-commit integration result, SHA-only image tags, AR/CH task definitions carry no database variables, no secret values reach logs. | Repository test run (`backend/tests/`, `frontend/src/__tests__/`) | Yes — pre-merge |
| **2. Pre-merge CI (existing suite)** | Application code still passes lint, type, unit and E2E checks. Unchanged in behaviour; only its trigger moves to pull requests. | Existing `ci.yml` body | Yes — pre-merge |
| **3. Integration gate** | The authoritative single pass/fail per commit that authorises image publication and, in turn, deployment. | GitHub Actions on merge to `main` | Yes — post-merge |
| **4. Post-deploy smoke + verification gates** | A deployed environment serves the real surface: health, API through `/api`, sign-in, SPA deep links, WebSocket handshake, live version equals the deployed SHA, DB at head, managed state intact, rollback restores service. | Against the deployed environment | Yes — deployment gate |

**Deliberately human gates.** A small set of properties cannot be asserted repeatedly without destroying production or reaching outside the repository (IAM scope exhaustiveness, managed-service failover, DNS propagation, GitHub org-level access controls). These are documented as rehearsed manual gates and listed in §4 rather than pretended to be automated.

**Test data discipline.** Every scenario that writes state uses an identifiable marker (`deploy-test-<timestamp>`), asserts through both the pipeline record and the running service, and restores state (marker removed, previous revision restored) so repeat runs start clean.

---

## 2. Coverage Areas

| Area | Why it matters |
|---|---|
| **Gate ordering (verification → publication → deployment)** | The epic's central promise. If a failing commit can still publish or deploy, "zero deployments from a failing merge" is unmet and every other guarantee is decorative. |
| **Commit-SHA traceability** | Without an immutable SHA link between verified artefact, deployment record and running task, an incident cannot be traced to a change. `latest` silently reintroduces "which code is live?". |
| **No static cloud credentials** | A single long-lived AWS key in repo settings defeats the whole OIDC design and is the highest-impact finding a security reviewer can raise. |
| **Database segregation on task definitions** | The top-priority architecture rule. Enforced at three places (no variables, secret scoped to CC, SG admits only CC) — each must be independently checked, because network reachability alone is not the control. |
| **Startup ordering / certificate bootstrap** | AR and CH cannot serve until CC issues their certificates. Automated deployment must reproduce an ordering operators previously did by hand. |
| **CA key continuity** | Fargate task storage is ephemeral. Regeneration invalidates every issued certificate and every stored agent identity binding — a silent data-loss event with no error. |
| **Secret injection from the managed store** | Secrets must never appear in images, build logs, pipeline output or commits; the reverse (a missing secret silently defaulted) turns a broken deploy into a running-but-wrong deploy. |
| **Migration as a pre-rollout gate** | Forward-only schema. A half-applied migration plus a new revision is the worst outcome: not forward-recoverable, not backward-recoverable. |
| **ALB path routing parity** | Routing that nginx performed in Compose becomes listener rules. A dropped path silently 404s a working feature. |
| **Managed state durability** | RDS/ElastiCache must never be restarted as part of an application release, and data must survive task replacement. |
| **Recovery** | Redeploying a previous revision without a rebuild is the operator's only fast path back. |
| **Deployment record + live version visibility** | The operability acceptance criteria; the record is what an uninvolved reviewer uses. |

---

## 3. Critical Scenarios

### A. Gate ordering and artefacts

- **S1** WHEN a pull request fails lint or tests THEN no image is published to the registry and no deployment run is created.
- **S2** WHEN a merge to `main` fails any Integration job THEN the aggregate gate reports fail and the Deployment workflow never starts.
- **S3** WHEN Integration succeeds for commit N THEN Deployment runs for commit N and deploys exactly the images tagged N, never another commit and never `latest`.
- **S4** WHEN Integration for commit N is still running or has failed THEN no Deployment run exists for N, and no Deployment run is ever created ahead of or in parallel with its Integration run.
- **S5** WHEN Integration fails THEN the registry receives no new tag for that commit, and re-pushing an existing tag is rejected as immutable.
- **S6** WHEN the pull-request CI workflow runs THEN it holds no AWS credentials and produces no registry write or deployment.

### B. Deployment sequencing and segregation

- **S7** WHEN the migration task exits non-zero THEN the Control Center rollout is aborted, no AR/CH/frontend update occurs, and the previous Control Center revision keeps serving.
- **S8** WHEN the migration task exits zero THEN the database is at the latest revision before the new Control Center revision receives traffic.
- **S9** WHEN the Agent Runtime or Communication Hub task definitions are inspected THEN they contain no database host, port, name, user or password, and no reference to the database secret.
- **S10** WHEN an AR or CH task attempts to reach the database THEN the connection is refused by the security group, while Control Center connects successfully.
- **S11** WHEN Control Center is unhealthy THEN Agent Runtime and Communication Hub do not reach a healthy steady state, and the deployment is reported failed with the dependency message.
- **S12** WHEN a Control Center task is replaced THEN the CA material is restored from custody, the CA serial is unchanged, and previously issued certificates remain trusted.
- **S13** WHEN a deployment completes THEN a repository-visible record exists with commit SHA, change, author, start/end time and outcome, and the running environment reports the same SHA.
- **S14** WHEN a bootstrap key, vault key or CA value has drifted from what the running environment holds THEN the deployment aborts before any service update, with an actionable message and no secret value printed.
- **S15** WHEN a deployment must be withdrawn THEN redeploying the previous task-definition revision and image restores service without a rebuild and is recorded as a new deployment of that same code version.
- **S16** WHEN a new revision fails its health gate THEN the circuit breaker or gate leaves the previous revision serving the public endpoint and records the deployment as failed.

### C. Credentials, secrets and ingress

- **S17** WHEN the repository and its settings are audited THEN no long-lived AWS access key exists and the only cloud access path is OIDC federation with a branch- and repository-scoped trust policy.
- **S18** WHEN a deployment runs THEN no secret value appears in the build log, workflow log, image layers or committed files, and a missing secret reference aborts the run instead of substituting a default.
- **S19** WHEN the ALB receives `/api/`, `/gateway/`, `/ws/`, `/health` and `/mcp` THEN `/api/`, `/ws` and `/health` reach Control Center, static and SPA deep links reach the frontend, and `/gateway/` and `/mcp` resolve to a decided target — never silently to AR or CH.

### D. Deployed-environment behaviour

- **S20** WHEN the post-deploy smoke run executes against the public hostname THEN health, an API response through `/api`, the sign-in surface, a SPA deep link and a WebSocket handshake all pass; any failure records the deployment as failed.
- **S21** WHEN a first-time environment is brought up through the documented path only THEN it reaches a working sign-in surface with no undocumented manual step, and a second run of the bootstrap leaves the same state.
- **S22** WHEN a marker is written, then every application task is replaced THEN the marker and the schema are intact and the database and cache were never restarted.
- **S23** WHEN the frontend production image is built with new `VITE_*` inputs THEN the served bundle reflects them only after a rebuild, and the app performs no runtime configuration fetch.

---

## 4. Edge Cases & Risks

| Risk | Failure mode | Mitigation to test |
|---|---|---|
| **Cold start with empty CA custody** | New CA generated, every issued cert untrusted | First-time bootstrap path; assert serial stable after a second CC task replacement, and that an empty store is the only regeneration case |
| **Secret rotation / regeneration** | Vault key or bootstrap key rotated on one side only; deploy looks healthy, fails on first cert request | Drift check aborts before rollout; rotation is a deliberate two-sided operation |
| **ECS circuit-breaker retry loops** | Repeated failing task starts mask the real cause and delay the failure report | Health-gate failure surfaces the dependency message once and records failed; bounded retries |
| **RDS connection limits with multiple CC tasks** | Rolling deploy briefly runs old + new CC tasks; connection pool exhaustion | Rollout percentages keep previous revision serving; assert deploy with the configured task count |
| **ElastiCache failover / auth token drift** | CH loses cache, sessions degrade; token mismatch after rotation | Token referenced from the store, not baked; failover is a rehearsed manual gate |
| **ACM certificate expiry** | Silent TLS failure at the edge, no pipeline signal | `/health` surfaces CA expiry; ACM renewal is DNS-validated and monitored — expiry itself is a manual/observability gate |
| **Frontend build-time env baked wrong** | Bundle points at the wrong API/WS/OIDC host; UI loads but every call fails | Build-input assertion plus post-deploy smoke through the real hostname |
| **DNS / TLS misconfiguration** | Records not propagated, hostname mismatch, HTTP not redirected | Edge verification gate: HTTP→HTTPS redirect, valid cert, sign-in reachable |
| **Partial rollout (CC new, CH old)** | New CC issues certs the old CH cannot bootstrap against, or vice versa | Ordered rollout with CC-healthy gate before AR/CH; each step waits for stability |
| **`/gateway/*` and public MCP left undecided** | A working Compose path silently 404s in production | Routing parity check against the local proxy rules; both paths must have an explicit decision |
| **Forward-only schema** | Rollback redeploys an image the schema no longer supports | Rollback procedure names the constraint and the pre-revert check; rehearsed, not automated |
| **Showcase publish collateral** | Splitting CI breaks the unrelated GitHub Pages workflow | Regression check that the showcase workflow still runs unchanged |

---

## 5. Acceptance Criteria Checklist

Maps 1:1 to `prd.md` §Acceptance Criteria.

**Verification gates the release**
- [ ] A merge to `main` triggers the verification stage automatically, with no manual action.
- [ ] Verification covers backend quality/tests, frontend quality/tests and the E2E suite, and reports one overall pass or fail.
- [ ] If any part of verification fails, no deployment occurs and the failure is visible in the pipeline result.
- [ ] Deployment runs only after verification succeeded for that same commit; never in parallel with or ahead of it.

**Every release is traceable**
- [ ] Every production deployment is identified by its commit SHA, visible in both the pipeline record and the running environment.
- [ ] Each deployment record shows change, author, start/end time and outcome.
- [ ] A deployment record can be opened from the repository without AWS console access.

**Recovery is repeatable**
- [ ] A previously successful release can be re-deployed as-is, without rebuild or manual reconfiguration, recorded as a new deployment of the same version.
- [ ] A deployment failing health verification is recorded failed and production keeps serving the last known-good version.
- [ ] Returning production to the last known-good version is a single documented action available to an authorised operator.

**Credentials are short-lived and scoped**
- [ ] Cloud access is obtained only through short-lived federation; no long-lived cloud access key exists in the repository, its secrets or its settings.
- [ ] The pipeline's cloud permissions are limited to what a deployment needs and do not extend to unrelated account-wide administration.
- [ ] Nothing in the repository or its settings contains a production secret of any kind.

**Segregation is enforced by delivery, not convention**
- [ ] Agent Runtime is provisioned with no database address, name, user or password of any kind.
- [ ] Communication Hub is provisioned with no database address, name, user or password of any kind.
- [ ] Control Center is the only service provisioned with database connectivity.
- [ ] All runtime secrets are supplied from the managed secret store at start-up; none appear in images, build logs, pipeline output or committed files.

**The platform starts correctly unattended**
- [ ] A deployment brings services up in the required order so AR and CH obtain identities from a healthy Control Center before serving traffic.
- [ ] A service that cannot reach a required dependency fails visibly with an actionable message, and the deployment is reported failed rather than silently completing.
- [ ] A first-time environment reaches a working production state through the documented path only.

**Data is durable and managed**
- [ ] Production relational state and cache are provided by managed AWS services, not by application workloads.
- [ ] Schema changes required by a release are applied as part of the deployment, and a failure stops the deployment rather than leaving a half-upgraded platform.
- [ ] Stored data survives a redeploy of the application services.

**Operability**
- [ ] An authorised operator can determine the live version, the most recent deployment outcome and per-service health from documented, non-interactive places.
- [ ] Access to production and to the pipeline's deployment permissions is limited to identified roles, and changes to them are reviewable.

---

## 6. Test File References

Paths use the configured `source.tests` roots from `easyspec-config.yaml`.

| Area | Root | File | Status | Covers |
|---|---|---|---|---|
| Delivery-path policy & workflow contract | `backend/tests/` | `test_deployment_pipeline_contract.py` | **new** | S1–S6, S13, S17, S18 — exactly two delivery workflows, no static keys, SHA-only tags, gate references same-commit success, PR workflow has no AWS access, no secret echoed |
| Task-definition segregation guardrail | `backend/tests/` | `test_task_definition_segregation.py` | **new** | S9, S10, S19 — asserts the guardrail check fails when a DB variable is seeded onto AR/CH, passes on rendered definitions, and that the DB secret/ingress is scoped to CC only |
| Secret-continuity drift guard | `backend/tests/` | `test_secret_continuity_guard.py` | **new** | S14, S12 (guard side) — mismatched bootstrap key aborts before any service update; matching values pass without printing values |
| Migration-as-gate ordering | `backend/tests/` | `test_deployment_sequence_contract.py` | **new** | S7, S8, S15, S16 — declared step order (migrate → CC → AR → CH → frontend → smoke), migration failure aborts rollout, rollback path reuses a prior revision |
| Code-level segregation (AR/CH import no DB) | `backend/tests/` | `test_service_segregation_structure.py` | existing | Reinforces S9 at the source level (agents only inside AR; no datastore imports in AR/CH) |
| Internal endpoint fail-closed | `backend/tests/` | `test_internal_endpoint_allowlist_coverage.py` | existing | S9/S10 supporting evidence — internal routes reject unsigned/un-certificated callers |
| Frontend build-time configuration | `frontend/src/__tests__/` | `buildTimeConfig.test.ts` | **new** | S23 — base URLs derive from build-time env; no runtime config fetch |
| Post-deploy production smoke | `e2e/tests/` | `production-deployment-smoke.spec.ts` | **new** | S20, S13 (live version), S19 (routing) — health, `/api`, sign-in, SPA deep link, WS handshake, live SHA; skips when no target hostname is supplied |
| Service segregation deny paths | `e2e/tests/` | `service-segregation-security-audit.spec.ts` | existing | S10 — internal authorize/system-tool endpoints reject missing service certificates |
| Three-service health & cert expiry | `e2e/tests/` | `three-service-architecture.spec.ts` | existing | S11, S12 (surface) — per-service health and certificate expiry reporting |
| Agent runtime security segregation | `e2e/tests/` | `agent-security-segregation.spec.ts` | existing | S9 — no identity tokens/credentials surface from AR; cert-authenticated tool calls |
| App health / SPA load | `e2e/tests/` | `health.spec.ts` | existing | S20 (SPA surface), S23 |
| Showcase unaffected | `e2e/tests/` | `github-pages-showcase.spec.ts` | existing | Regression: static showcase publish unchanged |

**Guardrail harness under test** (invoked by the tests above; not itself under a test root):

| Harness | Location | Status | Asserts |
|---|---|---|---|
| Segregation check | `scripts/check-segregation` | **new** | Fails on any DB variable/reference on AR/CH, DB secret referenced outside CC, or DB ingress wider than the CC group |
| Secret-continuity check | `scripts/check-secret-continuity` | **new** | Vault key, CA material and bootstrap keys match the running environment; aborts on drift |
| Build/publish helper | `scripts/build-and-push` | **new** | SHA-only tags, digest output captured, no `latest` |

**No new coverage (unchanged):**
- `mcp-demo-app/tests/`, `sdk/parthenon-python/test/` — the public MCP ingress path is an open parameter (§9 of the tech spec), not a delivered capability; existing suites remain the regression baseline.
- Application behaviour, data model and UI are out of scope by the PRD.

---

## 7. Gaps Not Covered by Automated Tests

Stated explicitly rather than implied green:

1. **IAM scope exhaustiveness** ("permissions do not extend to unrelated account-wide administration") — proven once by a denied-action probe during Phase 1.6; not repeatable in CI without a live account. Rehearsed manually at handover.
2. **GitHub org-level access control** (branch protection, role membership, reviewability of changes to them) — lives outside the repository and cannot be asserted from a test run.
3. **RDS Multi-AZ / ElastiCache failover** — requires destructive infrastructure exercise; manual gate.
4. **ACM certificate expiry and renewal** — only the expiry *value* is observable (via health); actual expiry handling is an observability/ops concern.
5. **DNS propagation and external OIDC provider reachability** — external dependencies; verified once at edge acceptance (Phase 6.5), not continuously.
6. **Forward-only schema rollback limit** — cannot be proven automatically without endangering production data; covered by documentation plus a rehearsed rehearsal (Phase 10.2/10.3).
7. **Concurrency of two simultaneous merges** — GitHub queueing behaviour ensures serialisation, but a true race is not reproducible deterministically in test.
8. **"Agents execute only inside Agent Runtime" in production** — structural tests prove AR/CH have no DB access and CC has no execution path, but runtime proof requires log inspection rather than an assertion.
