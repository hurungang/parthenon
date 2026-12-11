# Epic PRD: Production Delivery Pipeline on AWS

## Epic Overview

Parthenon can be built and tested automatically, but it cannot yet be *shipped* automatically. This epic gives the platform one automated path to production on AWS: an integration stage that verifies every merge to `main`, and a deployment stage that runs only after that verification succeeds, delivering the three segregated services and the web UI to managed infrastructure in a single account and region. Today a merge only produces lint, test and static-site output, so each release depends on undocumented manual steps with no guaranteed link between tested and running code, no record of the live version, and no proof that secrets and database access stayed inside the architecture's boundaries. The business buys confidence: every release becomes a tested, traceable, repeatable event, and the platform's core segregation rules (only Control Center touches the database; agents only ever run inside Agent Runtime; no sensitive data reaches agents) are enforced by the delivery path itself, not by operator discipline.

## Business Goals

- Reduce production releases from a manual, undocumented procedure to a single automated path, so a merge to `main` is the only action required to ship and a team member who did not build the change can ship it safely.
- Guarantee that nothing reaches production unless the full verification suite passes, targeting zero production deployments from a failing merge.
- Make every production release traceable to an exact code version and to the person and change that produced it, so any incident can be traced back to a specific commit.
- Eliminate standing cloud credentials from the delivery path, targeting zero long-lived AWS access keys stored in the repository or its settings.
- Enforce the platform's data-segregation rules structurally: database access exists for Control Center only, and Agent Runtime and Communication Hub operate with no database credentials at all.

## Users & Personas

- **Platform Engineers / Release Owners** — Merge changes to `main` and are accountable for what is running in production. They need releases to be automatic, repeatable, and reversible, and need to know exactly which version is live.
- **Engineering Managers / Delivery Leads** — Report on delivery cadence and release confidence. They need evidence that what is live has passed verification and can be traced to a change.
- **Security & Compliance Reviewers** — Approve how production is accessed and how secrets are handled. They need proof that no standing cloud credentials exist and that database credentials never leave Control Center.
- **Platform Operators / On-call** — Respond when production misbehaves. They need to identify the running version quickly and return to a known-good version without a rebuild.
- **Application Developers** — Ship features. They need feedback that their merge is verified, and a predictable, visible promotion path to production.
- **Solution Architects** — Own the hosting decision and the service topology. They need the chosen hosting model documented and justified against alternatives.

## User Stories

- As a release owner, I want a merge to `main` to automatically verify the whole platform, so that I never promote code that has not passed its checks.
- As a release owner, I want the production deployment to start only after verification succeeds, so that a failing change cannot reach customers.
- As a release owner, I want to see, for any production release, which commit, which change and which person it came from, so that I can answer "what is running and why" in minutes.
- As a release owner, I want to re-deploy the exact version that previously worked, so that recovering from a bad release does not require rebuilding anything.
- As an engineering manager, I want a single, visible record of every production deployment and its outcome, so that I can report delivery cadence and release confidence without asking engineers.
- As a security reviewer, I want the pipeline to obtain cloud access through short-lived, scoped federation, so that no standing cloud keys exist to steal or leak.
- As a security reviewer, I want database credentials to be available only to Control Center, so that the platform's segregation rule is enforced by the delivery path rather than by convention.
- As a security reviewer, I want all secrets to be supplied from a managed secret store at run time, so that no secret is ever baked into an image or committed to the repository.
- As a platform operator, I want the three services to start in the correct order and establish their internal identities before serving traffic, so that an automated deployment does not fail for reasons an operator would have handled by hand.
- As a platform operator, I want a deployment that fails its health checks to be reported as failed and leave production on the last known-good version, so that a bad release does not take the platform down.
- As an application developer, I want to know within the pipeline whether my merge is verified and deployed, so that I do not have to ask whether my change is live.
- As a solution architect, I want the hosting choice documented with its alternatives and trade-offs, so that the decision is reviewable and not personal preference.

## Acceptance Criteria

**Verification gates the release**
- A merge to `main` triggers the verification stage automatically, with no manual action.
- The verification stage covers backend quality checks and tests, frontend quality checks and tests, and the end-to-end suite, and reports one overall pass or fail.
- If any part of verification fails, no deployment occurs and the failure is visible in the pipeline result.
- Deployment runs only after verification has succeeded for that same commit; it never runs in parallel with or ahead of verification.

**Every release is traceable**
- Every production deployment is identified by the commit SHA it was built from, and that SHA is visible both in the pipeline record and in the running production environment.
- Each deployment record shows the change, the author, the start and end time, and the outcome.
- A deployment record can be opened from the repository without accessing the AWS console.

**Recovery is repeatable**
- A previously successful release can be re-deployed as-is, without rebuilding or manual reconfiguration, and the result is recorded as a new deployment of the same code version.
- A deployment that fails health verification is recorded as failed, and production continues serving the last known-good version.
- Returning production to the last known-good version is a single documented action available to an authorised operator.

**Credentials are short-lived and scoped**
- The pipeline obtains cloud access only through short-lived federation, with no long-lived cloud access keys stored in the repository, its secrets, or its settings.
- The cloud permissions the pipeline can use are limited to what a deployment needs; they do not extend to unrelated account-wide administration.
- Nothing in the repository or its settings contains a production secret of any kind.

**Segregation is enforced by delivery, not convention**
- Agent Runtime is provisioned with no database address, name, user or password of any kind.
- Communication Hub is provisioned with no database address, name, user or password of any kind.
- Control Center is the only service provisioned with database connectivity.
- All runtime secrets used in production are supplied from a managed secret store at start-up; none appear in images, build logs, pipeline output, or committed files.

**The platform starts correctly unattended**
- A production deployment brings services up in the required order, so that Agent Runtime and Communication Hub can obtain their internal identities from a healthy Control Center before serving traffic.
- A service that cannot reach a required dependency fails visibly with an actionable message, and the deployment is reported as failed rather than silently completing.
- A first-time environment can be brought to a working production state through the documented path only — no undocumented manual preparation is required.

**Data is durable and managed**
- Production state for the relational database and the cache is provided by managed AWS services; neither runs as a workload of the application services themselves.
- Database schema changes required by a release are applied as part of the deployment, and a failure to apply them stops the deployment rather than leaving the platform half-upgraded.
- Stored data survives a redeploy of the application services.

**Operability**
- An authorised operator can determine the live production version, the most recent deployment outcome, and the health of each service from documented, non-interactive places.
- Access to the production environment and to the pipeline's deployment permissions is limited to identified roles, and changes to them are reviewable.

## Out of Scope

- Multiple environments. There is no staging, QA, sandbox, or per-pull-request preview environment; production is the only environment delivered by this epic.
- Multi-account or multi-region topologies, disaster recovery across regions, and cross-account promotion.
- Kubernetes/EKS. The existing Helm-based deployment assets are treated as legacy and are not part of this delivery path.
- Changes to the platform's application behaviour, UI, user-facing features, or data model.
- Rewriting the verification suites themselves; this epic consumes existing checks as the gate, and only extends them where a gap prevents deployment from being gated.
- Ongoing application monitoring, alerting and on-call tooling beyond the health and version visibility needed to judge a deployment.
- Tenancy, licensing, billing, or identity-provider changes; the identity provider remains an external dependency configured as it is today.
- Migration of existing customer data into the new environment.
- Cost-optimisation programmes, reserved capacity planning, and autoscaling tuning beyond what a working production deployment requires.

## Dependencies & Constraints

- **Hosting decision**: production runs on AWS ECS Fargate in a single account and region. The comparison against EKS, App Runner and single-EC2 alternatives, with rationale and cost/operational trade-offs, is owned by the architecture documentation for this change, not by this PRD.
- **Managed stateful services**: RDS for PostgreSQL 16 and ElastiCache for Redis are prerequisites for a working environment; they are not provided by this epic's delivery path as application workloads.
- **Identity provider**: an OIDC-compliant identity provider (bundled Keycloak or an external provider such as Azure EntraID) must exist and be reachable from production before the UI and services are usable.
- **Source control and automation**: GitHub is the system of record, and GitHub Actions is the only automation runner. Exactly two workflows are in scope: an integration workflow on merge to `main`, and a deployment workflow gated on integration success. Additional workflows are a deviation requiring explicit approval.
- **Platform segregation rules are non-negotiable**: only Control Center connects to the database, agents only run inside Agent Runtime, agents never receive sensitive data, and secrets live in a managed secret store. Any design that relaxes these is rejected.
- **Startup ordering and internal identity bootstrap**: Agent Runtime and Communication Hub depend on a healthy Control Center to obtain their internal certificates; deployment design must accommodate this, not work around it.
- **Configuration is per component**, supplied through environment variables that take precedence over file-based configuration; deployment must provide configuration this way rather than editing files inside images.
- **Verification baseline**: the existing continuous-integration pipeline defines the current quality gate (backend and frontend lint/test plus end-to-end checks); the integration stage must cover at least the same checks. The existing static showcase publish is unrelated to this epic and must keep working unchanged.
- **Existing infrastructure assets**: `infra/helm/parthenon/` and `infra/nginx/` describe the legacy hosting model and are not active work for this epic; treating them as authoritative would contradict the chosen hosting decision.
- **Cost constraint**: production must run at a predictable baseline cost appropriate to a single-account deployment; the chosen hosting model must not require a control plane or operational overhead disproportionate to the workload.
- **Auditability constraint**: release history must be reviewable by someone who was not involved in the release, using only repository-visible records.
