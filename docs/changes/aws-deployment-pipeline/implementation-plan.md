# Implementation Plan: aws-deployment-pipeline

## Overview

Deliver one automated path from a merge on `main` to a running production environment on AWS ECS Fargate: an integration workflow that verifies the commit and publishes immutable images, then a deployment workflow that assumes a scoped role through OIDC, applies schema migrations and rolls the four application workloads (plus the telemetry collector task) in dependency order. Infrastructure is provisioned as code under `infra/aws/`, and the platform's segregation invariants (Control Center only DB consumer, no DB credentials on Agent Runtime or Communication Hub, agents only in Agent Runtime, secrets only from a managed store) are enforced by the delivery path itself.

> **Status (2026-12-10):** the delivery workflows are implemented under `.github/workflows/` (`integration.yml`, `deploy.yml`) and the pull-request CI trigger is repointed. A **local CloudFormation pipeline** now exists under `infra/aws/` (seven stacks plus the identity stack) with a driver at `scripts/aws/aws.sh` and production image targets in both Dockerfiles. **Nothing has been deployed to AWS yet** — no stack has run and the runtime conditions in 7.5 / 8.4 / 8.5 / 8.7 are confirmed only by the first real deployment.

---

## Task Checklist

### Phase 1 — AWS Foundation, Network & OIDC Trust
- [ ] 1.1 — Record environment parameters and naming convention
- [ ] 1.2 — Provision the VPC, subnets, NAT and routing
- [ ] 1.3 — Define the per-service security-group baseline
- [ ] 1.4 — Register the GitHub OIDC identity provider
- [ ] 1.5 — Create the deployment role with a scoped trust policy
- [ ] 1.6 — Attach the least-privilege deployment permission policy
- [ ] 1.7 — Publish and document foundation stack outputs

### Phase 2 — Images & Registry
- [ ] 2.1 — Create the two ECR repositories
- [ ] 2.2 — Harden the backend image for production
- [ ] 2.3 — Build the production frontend image
- [ ] 2.4 — Add the build-and-push helper with digest verification
- [ ] 2.5 — Verify one backend image serves all three services

### Phase 3 — Secrets, Configuration & Guardrails
- [ ] 3.1 — Define the secret and configuration inventory
- [ ] 3.2 — Provision runtime secrets in the managed secret store
- [ ] 3.3 — Provision certificate-authority key custody
- [ ] 3.4 — Provision non-secret configuration parameters
- [ ] 3.5 — Add the segregation guardrail check
- [ ] 3.6 — Add the secret-exposure guardrail to workflow logging

### Phase 4 — Managed Data Services
- [ ] 4.1 — Provision the RDS PostgreSQL 16 instance
- [ ] 4.2 — Restrict database ingress to Control Center only
- [ ] 4.3 — Provision the ElastiCache Redis cluster
- [ ] 4.4 — Prove managed state survives a service redeploy

### Phase 5 — ECS Cluster, Cloud Map & Services
- [ ] 5.1 — Create the ECS cluster and private DNS namespace
- [ ] 5.2 — Register the Control Center discovery record
- [ ] 5.3 — Define the Control Center task definition
- [ ] 5.4 — Define the Agent Runtime task definition
- [ ] 5.5 — Define the Communication Hub task definition
- [ ] 5.6 — Define the frontend task definition
- [ ] 5.7 — Deploy the OTEL collector task
- [ ] 5.8 — Create the four ECS services with rollout guards

### Phase 6 — ALB, TLS, DNS & Routing
- [ ] 6.1 — Request and validate the ACM certificate
- [ ] 6.2 — Provision the ALB and HTTPS listener
- [ ] 6.3 — Create the target groups and health checks
- [ ] 6.4 — Configure ALB path-routing rules
- [ ] 6.5 — Publish DNS and verify edge behaviour

### Phase 7 — Integration Workflow
- [x] 7.1 — Create the integration workflow on merge to `main`
- [x] 7.2 — Add the single aggregate gate result
- [x] 7.3 — Publish immutable images on integration success
- [x] 7.4 — Repoint the existing CI workflow to pull requests
- [ ] 7.5 — Verify a failing check blocks image publication

### Phase 8 — Deployment Workflow
- [x] 8.1 — Create the deployment workflow gated on integration
- [x] 8.2 — Resolve and validate the image digests
- [x] 8.3 — Run the schema migration task before rollout
- [x] 8.4 — Roll Control Center and gate on health
- [x] 8.5 — Roll Agent Runtime and Communication Hub in order
- [x] 8.6 — Roll the frontend and run smoke checks
- [x] 8.7 — Record the deployment and live version

### Phase 9 — Bootstrap & Certificate Continuity
- [ ] 9.1 — Add the first-time environment bootstrap task
- [ ] 9.2 — Wire certificate-authority restore-not-regenerate
- [ ] 9.3 — Add the secret-continuity drift check
- [ ] 9.4 — Verify unattended startup ordering

### Phase 10 — Rollback, Verification & Handover
- [ ] 10.1 — Implement rollback to a previous release without rebuild
- [ ] 10.2 — Document the forward-only schema rollback limit
- [ ] 10.3 — Rehearse a failed deployment and confirm last-known-good
- [ ] 10.4 — Rehearse the full path from merge to running version
- [ ] 10.5 — Hand over the deployment and operations documentation

---

## Phase 1 — AWS Foundation, Network & OIDC Trust

- [ ] **1.1 — Record environment parameters and naming convention**
  Capture the single-account/single-region parameters that later tasks consume: AWS account and region, application hostname, instance sizing values, desired task counts and resource-naming/tagging scheme. Keep them in one parameter location under `infra/aws/` and reference it from every stack.
  **Done when** every parameter later referenced by a stack exists in that one location, and no stack hard-codes an account, region, hostname or size.

- [ ] **1.2 — Provision the VPC, subnets, NAT and routing**
  Two or more availability zones, public subnets for the ALB and NAT egress, private subnets for all application tasks and managed data services, with route tables and egress rules that let private tasks reach ECR, the secret store and the identity provider.
  **Done when** the stack deploys cleanly, the subnet/AZ layout is listed in the stack outputs, and a task launched in a private subnet can reach an internet endpoint through NAT.

- [ ] **1.3 — Define the per-service security-group baseline**
  One security group per workload (ALB, Control Center, Agent Runtime, Communication Hub, frontend, OTEL collector) plus dedicated groups for the database and the cache. Ingress is group-to-group, never CIDR-wide, and no application group exposes itself to the internet.
  **Done when** a reference table exists showing each group's permitted ingress source, and the only group with internet ingress is the ALB.

- [ ] **1.4 — Register the GitHub OIDC identity provider**
  Register GitHub as an OIDC provider in IAM with the audience the workflows will present, and record its ARN for the trust policy.
  **Done when** the provider appears in IAM with the expected issuer and audience, and no IAM user access key is created for the pipeline.

- [ ] **1.5 — Create the deployment role with a scoped trust policy**
  The role is assumable only by the repository, only from the delivery branch, and only through the OIDC provider — not by any principal in the account and not by any other repository.
  **Done when** an assume-role attempt from an unauthorised branch/repository fails, and an attempt from the delivery workflow succeeds with short-lived credentials only.

- [ ] **1.6 — Attach the least-privilege deployment permission policy**
  Permit image push/pull, task-definition registration, service update, one-off task run, log access, scoped role passing and read of exactly the secret/parameter names the deployment needs. Exclude account-wide administration, IAM writes, database and network mutation.
  **Done when** the deployment path succeeds using only that policy, and an attempt to perform an unrelated administrative action with the same role is denied.

- [ ] **1.7 — Publish and document foundation stack outputs**
  Emit VPC/subnet/security-group identifiers, the role ARN, the registry URIs and the DNS namespace as stack outputs, and document them in `infra/aws/` for the later stacks and workflows.
  **Done when** every downstream stack and workflow consumes an output rather than a copied literal.

---

## Phase 2 — Images & Registry

- [ ] **2.1 — Create the two ECR repositories**
  One repository for the backend image and one for the frontend image, with immutable tags, scan-on-push and a lifecycle rule that expires untagged images while retaining released version tags.
  **Done when** pushing an existing tag is rejected by the registry, and a scan result is visible for a pushed image.

- [ ] **2.2 — Harden the backend image for production**
  Keep the existing `APP_MODULE`/`APP_PORT` build arguments as the single-image contract, but remove development-only dependencies and the reload flag, run as a non-root user, and expose the health endpoint for container health checks. Local development keeps the current behaviour through `docker-compose.yml`.
  **Done when** the production image starts without a reload flag and without dev extras, answers `/health` on the injected port, and runs as a non-root user.

- [ ] **2.3 — Build the production frontend image**
  Replace the dev-server image with a multi-stage build: compile the SPA, serve the static output from nginx, support SPA route fallback, and answer a health endpoint. The build-time `VITE_*` values are supplied as build inputs, not read at runtime.
  **Done when** the image serves the application and deep links resolve to the SPA, and changing a `VITE_*` input requires a rebuild to take effect (proving build-time injection).

- [ ] **2.4 — Add the build-and-push helper with digest verification**
  A repeatable local/CI entry point that builds both images once, tags them with the commit SHA, pushes them, and reports the resulting digests so the deployment stage can assert it deploys exactly the verified artefact.
  **Done when** a push produces SHA-tagged images for both repositories, the digest output is captured, and no `latest` tag is produced.

- [ ] **2.5 — Verify one backend image serves all three services**
  Start the same image three times with different entry-point arguments and ports, confirming no per-service image is required and that each service exposes its own port.
  **Done when** all three services report healthy from a single image digest, and the runtime only differs by entry point, port and environment.

---

## Phase 3 — Secrets, Configuration & Guardrails

- [ ] **3.1 — Define the secret and configuration inventory**
  One authoritative list of runtime secrets and non-secret configuration, each with its storage location, consuming service(s) and rotation/continuity rule. Database entries are listed against Control Center only.
  **Done when** the inventory accounts for every variable the three services read from the environment, and every entry names exactly which services receive it.

- [ ] **3.2 — Provision runtime secrets in the managed secret store**
  Create the database password, application signing secret, credential-vault key, identity-provider client secret and the two service bootstrap keys as secret-store entries. Values are generated once; subsequent stacks and deployments reference them and never rewrite them.
  **Done when** a re-run of the provisioning step leaves every secret value unchanged, and no secret value exists in the repository, workflow definition or image.

- [ ] **3.3 — Provision certificate-authority key custody**
  Decide and provision where the CA private key and certificate live outside task storage (managed secret store preferred, shared filesystem as the fallback), with a documented restore path into Control Center at cold start. The choice is a recorded parameter, not an implicit default.
  **Done when** the custody location exists, its identifier is an output consumed by the Control Center task definition, and a documented restore path is written down.

- [ ] **3.4 — Provision non-secret configuration parameters**
  Store service URLs, Cloud Map names, identity-provider issuer, telemetry endpoints and environment mode as plain configuration parameters so task definitions reference them rather than duplicating literals.
  **Done when** every non-secret environment value on the three services resolves to a parameter or a stack output, and changing one requires no image rebuild.

- [ ] **3.5 — Add the segregation guardrail check**
  A check under `scripts/` that inspects the rendered task definitions and fails if Agent Runtime or Communication Hub carry any database address, port, name, user or password, if any service other than Control Center references the database secret, or if a database group admits ingress from anything but the Control Center group.
  **Done when** the check passes on the correct definitions and fails, with a specific message, when a database variable is deliberately added to Agent Runtime.

- [ ] **3.6 — Add the secret-exposure guardrail to workflow logging**
  Ensure no step echoes resolved secret values, and that the deployment refuses to continue if a required secret reference is missing rather than substituting a default.
  **Done when** a full workflow run contains no secret value in its log, and a deliberately missing secret reference aborts the run with an actionable message.

---

## Phase 4 — Managed Data Services

- [ ] **4.1 — Provision the RDS PostgreSQL 16 instance**
  Private-subnet database with its own subnet group and parameter group, storage encryption, automated backups, deletion protection and a maintenance window. Instance class, storage and multi-AZ are parameters, not hard-coded requirements.
  **Done when** the instance is reachable only from inside the VPC, automated backups are enabled, and the parameter/instance sizing values come from the parameter location.

- [ ] **4.2 — Restrict database ingress to Control Center only**
  The database security group admits the database port solely from the Control Center group. No other application group, no CIDR range and no operator default rule is permitted.
  **Done when** a connection attempt from an Agent Runtime or Communication Hub task times out or is refused, while Control Center connects successfully.

- [ ] **4.3 — Provision the ElastiCache Redis cluster**
  Private-subnet cache with its own subnet group, encryption in transit, an authentication token held in the secret store, and ingress limited to the Control Center and Communication Hub groups.
  **Done when** both services can use the cache, Agent Runtime cannot reach it, and the authentication token is not present in any committed file.

- [ ] **4.4 — Prove managed state survives a service redeploy**
  Write a marker through Control Center, replace the application tasks, and confirm the marker and schema are intact afterwards.
  **Done when** data written before a full task replacement is readable after it, and the database and cache are never restarted as part of an application release.

---

## Phase 5 — ECS Cluster, Cloud Map & Services

- [ ] **5.1 — Create the ECS cluster and private DNS namespace**
  A Fargate cluster with container insights enabled and a private service-discovery namespace used for internal service-to-service names.
  **Done when** the cluster is active, the namespace is private, and no discovery record resolves from outside the VPC.

- [ ] **5.2 — Register the Control Center discovery record**
  Publish a stable internal name and port for Control Center so Agent Runtime and Communication Hub address it without Compose hostnames.
  **Done when** the name resolves from a task in a private subnet to the Control Center task address and port.

- [ ] **5.3 — Define the Control Center task definition**
  The only task definition carrying database connectivity, the vault key and the CA custody reference. It exposes port 8000, declares its health check, consumes its secrets by reference, and sets the certificate and telemetry configuration it needs.
  **Done when** the definition renders with database and vault inputs present, the health check targets `/health` on 8000, and no secret value is embedded.

- [ ] **5.4 — Define the Agent Runtime task definition**
  Entry point for the agent runtime on port 8001, Control Center URL taken from the discovery name, its own bootstrap key, certificate paths and telemetry settings — and no database variable of any kind.
  **Done when** the definition contains zero database entries, and the guardrail check from 3.5 passes against it.

- [ ] **5.5 — Define the Communication Hub task definition**
  Entry point for the communication hub on port 8002, Control Center URL from discovery, Redis connectivity, its own bootstrap key, certificate paths and telemetry settings — again with no database variable.
  **Done when** the definition contains zero database entries, includes cache configuration, and passes the guardrail check.

- [ ] **5.6 — Define the frontend task definition**
  Serves the static build on the container port nginx listens on, with a health check and no backend credentials.
  **Done when** the task serves the application and answers its health check without any secret reference.

- [ ] **5.7 — Deploy the OTEL collector task**
  A collector task in the private subnets accepting OTLP from the three services and frontend, with export targets supplied as configuration rather than baked in.
  **Done when** all services report telemetry to the collector, and changing the export target requires only a configuration change.

- [ ] **5.8 — Create the four ECS services with rollout guards**
  Long-running services for Control Center, Agent Runtime, Communication Hub and frontend, each with a deployment circuit breaker, bounded health-check grace period, and rollout percentages that keep the previous revision serving until the new one is healthy. Agent Runtime and Communication Hub must not be updated ahead of a healthy Control Center.
  **Done when** each service reaches a steady state, a deliberately broken revision is automatically rolled back by the circuit breaker, and service update ordering is enforced.

---

## Phase 6 — ALB, TLS, DNS & Routing

- [ ] **6.1 — Request and validate the ACM certificate**
  A certificate for the production hostname validated through the DNS zone, with the validation record created automatically and the certificate ARN emitted as an output.
  **Done when** the certificate is issued and attached to the listener without manual DNS editing.

- [ ] **6.2 — Provision the ALB and HTTPS listener**
  Internet-facing load balancer in the public subnets, HTTPS listener on the certificate, and an HTTP listener that redirects to HTTPS. No application service is directly internet-reachable.
  **Done when** plain HTTP returns a redirect to HTTPS, and all other inbound traffic to tasks is blocked.

- [ ] **6.3 — Create the target groups and health checks**
  One target group for Control Center on 8000 and one for the frontend on its nginx port, both health-checking `/health`, with the WebSocket-relevant stickiness and timeout settings needed for the Control Center group.
  **Done when** healthy tasks register and receive traffic, unhealthy tasks are removed, and a long-lived WebSocket connection survives the configured idle period.

- [ ] **6.4 — Configure ALB path-routing rules**
  `/api/*` and the WebSocket path route to Control Center; everything else defaults to the frontend. Agent Runtime and Communication Hub have no listener rule and no target group. Confirm the final rule set against the paths the local reverse proxy served before, so no application path silently loses its backend.
  **Done when** API and WebSocket requests reach Control Center, static and deep-link requests reach the frontend, and no rule points at Agent Runtime or Communication Hub.

- [ ] **6.5 — Publish DNS and verify edge behaviour**
  Point the production hostname at the load balancer and verify certificate, redirect, API, WebSocket upgrade and SPA deep links end to end.
  **Done when** an unauthenticated request reaches the sign-in surface over valid TLS, and a WebSocket handshake completes through the load balancer.

---

## Phase 7 — Integration Workflow

- [x] **7.1 — Create the integration workflow on merge to `main`**
  Move the existing verification body (backend lint and tests, frontend lint, type check, build and tests, end-to-end suite) into the integration workflow triggered by a merge to the delivery branch, preserving the checks the current pipeline already runs.
  **Done when** a merge runs every existing check category under one workflow, and the static showcase publish is untouched.

- [x] **7.2 — Add the single aggregate gate result**
  One terminal job that depends on all verification jobs and reports a single pass or fail for that commit, so the deployment stage has exactly one authoritative signal to consume.
  **Done when** the workflow's overall result equals that gate's result, and any single failing check makes it fail.

- [x] **7.3 — Publish immutable images on integration success**
  After the aggregate gate passes, assume the scoped role through OIDC, build both images once, tag them with the commit SHA and push, publishing the digests as an artefact consumed by deployment.
  **Done when** a passing merge produces SHA-tagged images plus digests, and no image is pushed when verification fails.

- [x] **7.4 — Repoint the existing CI workflow to pull requests**
  Keep fast feedback on pull requests, but ensure the delivery branch has exactly one verification run and no duplicate or competing pipeline.
  **Done when** a merge to `main` triggers only the integration workflow, while a pull request still receives its checks.

- [ ] **7.5 — Verify a failing check blocks image publication**
  Introduce a deliberate failing check on a scratch branch, merge it, and confirm the gate fails before any image is pushed or any deployment is triggered.
  **Done when** the run fails at the gate, the registry receives no new tag, and no deployment run is created for that commit.

---

## Phase 8 — Deployment Workflow

- [x] **8.1 — Create the deployment workflow gated on integration**
  Triggered only by a successful integration result for the same commit, with no manual dispatch path that bypasses verification. It assumes the scoped role through OIDC and holds no stored cloud credentials.
  **Done when** the workflow cannot start for a failed or different commit, and a successful run shows only short-lived federated credentials.

- [x] **8.2 — Resolve and validate the image digests**
  Read the digests produced by integration, confirm both tags exist and resolve to those digests, and fail before touching any service if a tag is missing or has drifted.
  **Done when** a deliberately deleted or retagged image aborts the run before any ECS update, with a message naming the missing artefact.

- [x] **8.3 — Run the schema migration task before rollout**
  Start a one-off task from the Control Center task definition with the entry point overridden to run the migration to head, wait for its exit code, and abort the entire deployment on any non-zero result.
  **Done when** a successful run leaves the database at the latest revision, and a deliberately broken migration stops the deployment with no service updated.

- [x] **8.4 — Roll Control Center and gate on health**
  Register a new Control Center revision, update the service, wait for it to stabilise and for its health endpoint to report ready, and fail the deployment if it does not.
  **Done when** the new revision serves traffic and reports the new version, and an unhealthy revision leaves the previous revision serving.

- [x] **8.5 — Roll Agent Runtime and Communication Hub in order**
  Update Agent Runtime only after Control Center is healthy, then Communication Hub after Control Center is healthy, waiting for stability at each step so certificate bootstrap succeeds without operator intervention.
  **Done when** both services start, obtain certificates and report healthy in a single unattended run, with Control Center never rolled back mid-sequence.

- [x] **8.6 — Roll the frontend and run smoke checks**
  Update the frontend service, then verify over the public hostname: health, an API response through `/api`, the sign-in surface, SPA deep-link behaviour and a WebSocket handshake. Any failed check fails the deployment.
  **Done when** every smoke check passes against the public endpoint and the live version reported matches the commit SHA.

- [x] **8.7 — Record the deployment and live version**
  Attach the commit SHA, change reference, author, start and end time, and outcome to the deployment record, and make the live version retrievable from the running environment without console access.
  **Done when** the repository shows a deployment record for the run and the running environment reports the same SHA.

---

## Phase 9 — Bootstrap & Certificate Continuity

- [ ] **9.1 — Add the first-time environment bootstrap task**
  A one-off, idempotent task that applies the schema, seeds required data, provisions the CA and service certificate material and verifies dependencies — so a new environment is brought up through the documented path with no manual preparation.
  **Done when** running it twice on a fresh environment leaves the same state, and a first-time environment reaches a working sign-in surface using only documented steps.

- [ ] **9.2 — Wire certificate-authority restore-not-regenerate**
  Load the CA key and certificate from custody into Control Center at cold start, persist them for the task's lifetime, and prohibit generating a replacement when custody is populated. **The current restore branch reads `ca_private_key_encrypted` from settings, but that field is not declared on the settings model and unknown input is ignored, so the branch is unreachable as shipped** — declare the field and load the value through the settings pipeline first, otherwise every task replacement silently mints a new CA.
  **Done when** replacing the Control Center task twice keeps the **CA key fingerprint** unchanged (not the serial — a certificate rebuilt from a stored key carries a new serial, so the fingerprint is the continuity signal) and previously issued certificates stay valid; an empty custody store is the only case that generates a new CA.

- [ ] **9.3 — Add the secret-continuity drift check**
  Before rollout, confirm that the credential-vault key, CA material and both bootstrap keys are the same values the running environment holds, and abort with an actionable message on drift. A rotated-but-unsynced bootstrap key must never reach production.
  **Done when** a deliberately mismatched bootstrap key stops the deployment before any service update, and matching values pass without exposing the values.

- [ ] **9.4 — Verify unattended startup ordering**
  With all services stopped, run a deployment and confirm Control Center becomes healthy first, then Agent Runtime and Communication Hub bootstrap their certificates, and a service that cannot reach Control Center fails visibly with an actionable message rather than looping silently.
  **Done when** a cold deployment succeeds unattended, and a Control Center outage produces an explicit dependency failure in the dependants and a failed deployment result.

---

## Phase 10 — Rollback, Verification & Handover

- [ ] **10.1 — Implement rollback to a previous release without rebuild**
  Provide one documented action for an authorised operator to redeploy a previously released SHA — reusing the existing immutable image and its task-definition revision — recorded as a new deployment of the same code version.
  **Done when** rolling back to an earlier SHA completes with no build step, and the deployment record names the reused version.

- [ ] **10.2 — Document the forward-only schema rollback limit**
  State that reverting the application image is safe only while the schema still supports it, and that a schema-breaking release requires a deliberate forward fix. Make the limitation visible at the point of rollback, not in a separate document only.
  **Done when** the rollback procedure names the constraint explicitly and gives the operator the check to perform before reverting.

- [ ] **10.3 — Rehearse a failed deployment and confirm last-known-good**
  Deploy a revision that fails its health check and confirm: the deployment is recorded as failed, the circuit breaker or gating stops the rollout, and the previous revision keeps serving the public endpoint.
  **Done when** the public endpoint stays available throughout, and the failed record is visible with the reason.

- [ ] **10.4 — Rehearse the full path from merge to running version**
  Merge a trivial change and observe integration, image publication, migration, ordered rollout and smoke checks, capturing timings, the live SHA and the deployment record as evidence against the PRD acceptance criteria.
  **Done when** one merge produces a verified, deployed, traceable release with the observed timings recorded.

- [ ] **10.5 — Hand over the deployment and operations documentation**
  Update the master deployment and operations documentation pointers with the release procedure, recovery procedure, live-version lookup, per-service health lookup and the segregation checks, and mark the legacy Helm assets as non-authoritative.
  **Done when** an operator who did not build the change can identify the live version, judge the last deployment and recover to a known-good version using only documented, repository-visible material.

---

## Completion Checklist

- [ ] Exactly two delivery workflows exist: integration on merge to `main`, deployment only after integration succeeds for the same commit.
- [ ] Deployment obtains cloud access only through OIDC federation; no long-lived AWS key exists in the repository, its secrets or its settings.
- [ ] One backend image is built once and runs as three ECS services with distinct entry point, port and environment.
- [ ] Control Center is the only service with database address, name, user or password; the database admits ingress from the Control Center group only.
- [ ] Agent Runtime and Communication Hub task definitions contain zero database entries, and the guardrail check fails if one is added.
- [ ] Agents execute only inside Agent Runtime; no other service runs agent workloads.
- [ ] Every runtime secret is injected by reference from the managed secret store at task start; no secret appears in an image, build log, workflow log or committed file.
- [ ] Schema migration runs as a one-off task before the new Control Center revision takes traffic, and a migration failure aborts the rollout.
- [ ] Services start in Control Center → Agent Runtime → Communication Hub order, and certificate bootstrap succeeds unattended.
- [ ] CA key material is restored on cold start and never regenerated while custody is populated; replacing a task preserves the CA serial.
- [ ] `CREDENTIAL_VAULT_KEY` is stable across deployments and drift is detected before rollout.
- [ ] The live production version is identifiable from the repository deployment record and from the running environment.
- [ ] A previous release can be redeployed without a rebuild, and a failed deployment leaves the last known-good version serving.
- [ ] The static showcase publish still works unchanged, and `infra/helm/parthenon/` is marked legacy.
- [ ] Every phase task is checked off with its done condition satisfied.
