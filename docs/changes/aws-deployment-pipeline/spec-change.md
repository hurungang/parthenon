# Spec Delta: Production Delivery Pipeline on AWS

## Affected Spec Areas

| Spec area | Impact |
|-----------|--------|
| `docs/master/deployment/` | Primary. Gains the production delivery model, environment composition, release and recovery procedure. |
| `docs/master/operations/` | Gains deployment health, version visibility and release-failure handling. |
| `docs/master/architecture/` | Gains the hosting model (ECS Fargate in one account/region), the managed-state dependency view, and the hosting comparison with alternatives. |
| `docs/master/technology/` | Reference-level updates only: where release automation lives and how per-service configuration is supplied. |
| `docs/master/product/` | Small delta: the product is described as having an automated production delivery path; no feature behaviour changes. |
| `docs/master/reference/` | Optional: hosting decision record retained for reviewability. |

No product feature spec, data model spec, or UI spec area is affected.

## New Capabilities

- **Verified integration gate on merge to `main`** — every merge runs the full verification suite and produces one authoritative pass/fail result for that commit.
- **Automated production deployment gated on that result** — deployment happens only for a commit whose integration result is a pass, and is recorded.
- **Release traceability** — every production release is identified by its code version (commit SHA) and linked to the change, author, timestamps and outcome, reviewable from the repository.
- **Repeatable recovery** — a previously successful release can be re-deployed as-is, and a failed deployment leaves production on the last known-good version.
- **Short-lived federated cloud access** — the delivery path obtains cloud permissions through federation with a scoped role; no standing cloud keys exist in the repository.
- **Managed production state** — relational database and cache are managed AWS services, not application workloads, and survive application redeploys.
- **Per-service least-privilege provisioning** — database connectivity and database credentials are provisioned to Control Center only; Agent Runtime and Communication Hub receive no database credentials; all secrets are supplied from a managed secret store at run time.
- **Orchestrated service start-up** — deployment brings services up in dependency order so internal identity bootstrap against a healthy Control Center succeeds without operator intervention.
- **Deployment health and version visibility** — the live production version, most recent deployment outcome, and per-service health are discoverable from documented, non-interactive places.

## Modified Capabilities

**Release and delivery process**
- *Before*: a merge to `main` produced lint and test results only; shipping the platform was a manual, undocumented procedure with no guaranteed link between tested code and running code.
- *After*: a merge to `main` produces a verified build and, on success, a recorded production deployment; shipping requires no manual steps.

**Quality gate authority**
- *Before*: CI results were informational on push and pull request, with some checks main-only; they did not gate any delivery.
- *After*: the integration result is authoritative — a failing result blocks production delivery for that commit.

**Production hosting model**
- *Before*: production hosting was described by Kubernetes/Helm assets under `infra/helm/parthenon/`, self-hosted in character, with Postgres and Redis as workload components.
- *After*: production hosting is AWS ECS Fargate in a single account and region; the Helm assets are retained only as legacy reference and are not an active deployment path.

**Environment composition**
- *Before*: an environment was assembled from local tooling and local container definitions, with stateful dependencies running alongside the services.
- *After*: an environment is composed of the three application services plus managed relational database and managed cache; there is one environment type (production).

**Configuration and secrets**
- *Before*: configuration and secrets were supplied through files and local environment values, with no defined production-secret custody model.
- *After*: every component receives per-component environment configuration at deploy time, environment values take precedence over file-based configuration, and all production secrets are retrieved from a managed secret store — never baked into images or committed.

**Service start-up and dependency handling**
- *Before*: correct start-up order and internal identity bootstrap were an operator responsibility, handled with local management tooling.
- *After*: the deployment path orchestrates start-up order and health gating so bootstrap succeeds unattended, and an unreachable dependency fails the deployment with an actionable message.

**Schema change delivery**
- *Before*: database schema state was managed out-of-band relative to any release.
- *After*: schema changes required by a release are applied as part of the deployment and a failure stops the deployment instead of leaving the platform partially upgraded.

**Deployment observability**
- *Before*: no record existed of which version was live, when it was deployed, or whether the last deployment succeeded.
- *After*: live version, most recent deployment outcome, and per-service health are documented and inspectable without console access.

## Removed Capabilities

- None removed from the product surface.
- Two capabilities are **demoted, not deleted**: the Kubernetes/Helm production path becomes explicitly legacy and non-authoritative, and rate-limited manual release steps cease to be the documented way to ship.
- The static showcase publish is unaffected and remains out of this change's scope.
- No environment-creation capability for staging or preview environments is introduced; the absence of those environments is now explicit rather than accidental.

## Spec Update Instructions

- `docs/master/deployment/`: replace the production hosting description with the ECS Fargate single-account/region model; add the two-stage delivery path (integration, then deployment), the environment composition (three services + managed database + managed cache), the release procedure, and the recovery procedure; mark the Helm assets as legacy.
- `docs/master/deployment/`: document the secret and configuration custody model — managed secret store as the only source of production secrets, per-component environment configuration, environment values taking precedence, database connectivity provisioned to Control Center only.
- `docs/master/deployment/`: document schema-change delivery as part of a release and the rule that a schema failure halts the deployment.
- `docs/master/operations/`: add where to find the live production version, the most recent deployment outcome, and per-service health; add the release-failure handling path (identify version, revert to last known-good, confirm health).
- `docs/master/operations/`: note the start-up ordering and internal identity bootstrap dependency on a healthy Control Center as a known operational characteristic.
- `docs/master/architecture/`: add the hosting decision — chosen option plus comparison against EKS, App Runner and single EC2, with cost and operational trade-offs — and the managed-state dependency view.
- `docs/master/architecture/`: reflect the delivery path as a component (source control → verification → deployment → environment) in the system overview.
- `docs/master/technology/`: reference where release automation is defined and note that no application code path changes; keep the code reference map accurate if any file locations shift.
- `docs/master/product/`: add a single line stating the platform is delivered to production through an automated, verified path; do not describe tooling or infrastructure there.
- `docs/master/reference/`: optionally retain the hosting decision record alongside the delivery model for future review.
- Keep `top_priority_rules` conformance explicit in the deployment spec: database access for Control Center only, agents only inside Agent Runtime, no sensitive data to agents.
