# Architecture Changes: Production Delivery Pipeline on AWS

Production hosting moves from self-hosted Kubernetes/Helm assets to **AWS ECS Fargate in a single account and region**, delivered by exactly two GitHub Actions workflows. Application behaviour, the data model, and the three-service segregation do not change — only *how* the platform is hosted, provisioned and promoted.

> **Legacy note:** `infra/helm/parthenon/` describes the previous Kubernetes hosting model. It is retained — not deleted — as reference only, is not part of this delivery path, and no decision below is built on it. `docker-compose.yml` remains the local development model.

---

## 1. Changed Components

| Component | Change |
|---|---|
| **Backend image** | One image serves all three Python services. The build already parameterises the entry point per service (Control Center, Agent Runtime, Communication Hub), so the pipeline **builds once and publishes one immutable image**, then runs three ECS services against it with different command and environment. No per-service images. |
| **Control Center** | Becomes the only DB-connected service and the sole owner of the Certificate Authority and vault keys. Must survive task replacement without losing CA key material (see §Deployment Risks). Receives the ALB paths `/api` and `/ws`. |
| **Agent Runtime** | Provisioned with **no database address, name, user or password** — none in task definition, none in secrets. Reaches Control Center over a private DNS name instead of a Compose hostname; must wait for a healthy Control Center before it can bootstrap its instance certificate. |
| **Communication Hub** | Same segregation: **no database credentials**. Also serves the MCP protocol endpoint. Keeps its Redis dependency (cache, not relational state). Same Control Center-first bootstrap ordering. AR/CH are reachable only inside the private network, never from the ALB. |
| **Frontend** | Ships as a **static SPA build served by nginx**, not the dev server. Public at `/` behind the ALB. Driven from the same release: its built assets read the API/WS/OIDC endpoints injected at build time. |
| **Reverse proxy** | The Compose nginx proxy is replaced in production by the **ALB + ACM TLS**. Path routing that nginx performed (`/api`, `/ws`, `/`) becomes ALB listener rules. |
| **CI workflow** | Split in responsibility: the existing lint/test/e2e suite becomes the body of **Workflow A (Integration)** on merge to `main`; **Workflow B (Deployment)** consumes its result and never runs ahead of it. The existing static-showcase publish is unrelated to this delivery path and is unchanged. |
| **Identity provider** | Moves out of the Compose stack. Either an ECS-run Keycloak with its own RDS database, or an external OIDC provider — see the recommendation below. |
| **Configuration & secrets** | No file editing inside images. Every component receives per-component environment configuration at deploy time, and all secrets are injected from a managed secret store at start-up. Environment values continue to take precedence over file configuration. |

---

## 2. New Components

Production topology: a public edge, private long-running tasks, and managed state. Only the ALB is internet-facing. Segregation is preserved exactly: Control Center is the only service with a database connection, agents execute only inside Agent Runtime, and Agent Runtime and Communication Hub carry no database address, name, user or password.

```mermaid
flowchart TB
    DEV[Developer merges to main] --> GH[GitHub Actions<br/>Integration → Deployment]
    GH -->|push immutable tags| ECR[(ECR<br/>backend + frontend images)]
    GH -->|secret references only| SM[(Secrets Manager<br/>SSM SecureString)]

    U[Users / MCP clients] --> ALB[ALB + ACM TLS<br/>WAF optional]

    subgraph VPC[VPC — 2+ AZs, one region]
        ALB -->|/ and static| WEB[Frontend nginx task]
        ALB -->|/api, /gateway, /health, /ws| CC[Control Center task]
        AR[Agent Runtime task] -->|private DNS via Cloud Map| CC
        CH[Communication Hub task] -->|private DNS via Cloud Map| CC
        AR --> OTEL[OTEL Collector task]
        CH --> OTEL
        CC --> OTEL
        CC -->|only DB consumer| RDS[(RDS PostgreSQL 16)]
        CC -->|cache| EC[(ElastiCache Redis)]
        CH -->|cache| EC
    end

    CC -->|token validation| IDP[OIDC Identity Provider]
    WEB -->|sign-in| IDP
```

Node count: 14 (edge + pipeline + tasks + managed state).

---

## 3. Integration Points

| Integration | Direction | Purpose & boundary |
|---|---|---|
| **GitHub Actions → AWS (OIDC federation)** | GitHub → AWS | Workflow B assumes a **scoped IAM role** through short-lived federation. No static AWS keys exist in the repository, its secrets, or its settings. Permissions cover image push, service update, migration run and secret read — nothing account-wide. |
| **GitHub Actions → ECR** | Pipeline → registry | Integration publishes images tagged by **commit SHA**; Deployment consumes exactly that tag. `latest` is never deployed; the deployed artefact is exactly the verified commit. |
| **GitHub Actions → ECS / Secrets Manager** | Pipeline → control plane | Deployment registers a new task-definition revision, runs the migration task, and rolls services. Secrets are referenced, resolved by the platform at task start — never passed through the pipeline. |
| **ALB → Control Center / Frontend** | Edge → tasks | `/api/*`, `/gateway/*`, `/health` and `/ws` (WebSocket upgrade preserved) route to Control Center; everything else serves the frontend; TLS terminates at ACM. `/gateway/*` and `/health` exist because the local reverse proxy forwards them today and dropping them would silently break Agent Gateway calls and edge health checks. Agent Runtime has no listener on the ALB. Communication Hub has no listener **except** `/mcp*`, which is a distinct product decision: external MCP clients must reach its MCP protocol server, while its `/internal/*` endpoints are deliberately never routed at the ALB so the internal data plane stays fail-closed. |
| **Agent Runtime / Communication Hub → Control Center** | Task → task | Private DNS via **Cloud Map** (e.g. `control-center.<namespace>`), plain internal HTTP dialled by the existing internal client with signed tenant headers. This replaces Compose hostnames and is what wires the segregation boundary. |
| **Agent Runtime / Communication Hub → Control Center (certificates)** | Task → task | Startup bootstrap: each service presents its bootstrap key and receives its certificate (24h instance / 30d service). Requires Control Center healthy *first* — an ordering dependency, not an optional retry. |
| **Control Center → RDS** | Service → managed state | The only path from any task to the relational database. The database security group admits ingress **solely from the Control Center service security group**. |
| **Services → ElastiCache** | Service → managed cache | Private subnet reachability only; no public endpoint. |
| **Control Center / Frontend → OIDC provider** | Service/edge → IdP | Token validation and interactive sign-in. The provider is an external dependency, configured as it is today. |
| **Tasks → OTEL Collector → backend** | Telemetry | Collector runs as a task in the private subnets; export targets are configured per environment, not baked in. |
| **Control Center ↔ AWS Secrets Manager** | Runtime ↔ managed secret store | Source of CA key material, vault key and stable identifiers on cold start. |

---

## 4. Data Flow Changes

A merge now produces a verified build, a gated deployment, a schema step, and a health-gated rollout — in that order, with the previous revision still serving until the new one passes.

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant GH as GitHub (main)
    participant A as Workflow A — Integration
    participant B as Workflow B — Deployment
    participant ECR as Image Registry
    participant MIG as Schema Migration Task
    participant ECS as ECS Services
    participant LB as ALB

    Dev->>GH: merge to main
    GH->>A: trigger on that commit
    A->>A: backend lint + tests, frontend lint + build + tests, e2e
    alt verification fails
        A-->>Dev: failed — no deployment occurs
    else verification passes
        A->>ECR: publish images tagged with commit SHA
        A->>B: on success, hand off the same commit
        B->>B: assume scoped role via OIDC (no static keys)
        B->>MIG: run schema migration to head
        alt migration fails
            MIG-->>B: non-zero exit
            B-->>Dev: rollout aborted — previous revision keeps serving
        else migration succeeds
            B->>ECS: update Control Center, wait healthy
            B->>ECS: update Agent Runtime and Communication Hub
            ECS->>ECS: bootstrap certificates from healthy Control Center
            ECS->>LB: pass health checks and register targets
            LB-->>Dev: new revision serves traffic, version = commit SHA
        end
    end
```

Two properties this flow enforces structurally: deployment can never run ahead of, or in parallel with, verification for the same commit; and Control Center is updated and healthy before dependants start, so certificate bootstrap succeeds unattended.

---

## Hosting Recommendation

| Criterion | **ECS Fargate (chosen)** | EKS | App Runner | Single EC2 |
|---|---|---|---|---|
| **Operational burden** | Low — no nodes, no control plane, no cluster upgrades; services, target groups and task definitions only | High — control plane lifecycle, node groups, cluster add-ons, upgrade cadence, and Kubernetes expertise on call | Lowest — push an image, get a URL | Highest — OS patching, Docker, TLS, proxy, process supervision, backups all manual |
| **Fixed cost floor** | Pay per task vCPU/memory; no cluster fee. Baseline ≈ three small tasks + collector | Control plane fee plus node capacity even at zero load | Low per-service, but no private networking or per-service VPC placement | One instance, but idle cost is the whole VM |
| **Fit for the 3-service segregated topology** | Native — three services, three security groups, private subnets, per-service secrets, internal-only services, ordered rollout | Fits, but oversized; the segregation the platform needs is achievable in ECS with far less machinery | Poor — no private-subnet-only services, no internal service-to-service DNS, no per-service SG ingress rules → would relax the segregation boundary |
| **Internal-only services (AR/CH)** | Yes — no public listener, Cloud Map DNS, SG-restricted ingress | Yes | No public ingress control per service | Only with hand-rolled firewall rules and a second network device |
| **Managed-state integration** | RDS/ElastiCache reachable from private subnets; SG-to-SG ingress | Yes | Not cleanly from a private VPC | Needs manual network plumbing |
| **Verdict** | **Selected** — the only option that satisfies per-service network isolation and DB scoping at a predictable floor without a control plane | Rejected — operational overhead disproportionate to three services | Rejected — cannot hold the segregation invariant | Rejected — reintroduces the manual hosting this epic removes |

**Identity provider choice.** AWS offers no managed Keycloak. Two viable options:

1. **External OIDC provider (recommended)** — e.g. Azure Entra ID. The platform supports external providers natively (configured through System Config, no YAML editing), so this removes an entire stateful workload, its database and its upgrade path from the delivery surface. Lowest operational burden, and the IdP's own availability is someone else's SLA.
2. **Keycloak as an ECS service** — possible if self-hosting the IdP is a hard requirement. It then needs its **own RDS database** (separate from the platform database, and never reachable by Agent Runtime or Communication Hub) plus its own secret custody and upgrade cadence. This re-adds a stateful service to operate for no architectural gain.

The bundled-Keycloak path remains supported; it is simply not the recommended production default.

---

## Deployment Risks

**1. Certificate Authority material on ephemeral task storage (highest risk).** Fargate task storage is destroyed with the task. Control Center owns the CA private key and issues all agent-instance and service certificates; if that key material lives only in the task's filesystem, **every task replacement creates a new CA**, and every previously issued certificate — plus every stored agent identity bound to it — becomes untrusted. Mitigation: CA key material is held in the managed secret store (Secrets Manager / SSM SecureString) or on an EFS mount, and Control Center restores it on cold start. The same continuity requirement applies to the credential-vault key and any other key whose loss breaks stored tenant secrets. Cold start must **restore, not regenerate** — regeneration is a silent data-loss event.

**2. Startup ordering.** Agent Runtime and Communication Hub cannot serve traffic until they hold a certificate issued by a healthy Control Center. ECS dependency ordering plus health checks plus bounded retry must cover this; a service that starts first must fail visibly with an actionable message rather than looping silently. Persistent bootstrap-key secrets are also a prerequisite here: a rotated-but-unsynced bootstrap key produces a deployment that looks healthy and fails only on first certificate request.

**3. Forward-only schema.** Migrations apply to head before the new Control Center revision takes traffic, and a failed migration aborts the rollout rather than leaving a half-upgraded platform. Rollback therefore has a hard limit: reverting the application image is safe only while the schema still supports the previous revision. Older migrations are not automatically reversible, so a schema-breaking release cannot be undone by redeploying the previous task-definition revision — recovery there requires a deliberate forward fix. Blue/green for the services does not extend to the database.

**4. Secret continuity across deploys.** `SECRET_KEY`, `CREDENTIAL_VAULT_KEY`, the OIDC client secret, the bootstrap keys and the database password must persist unchanged across deployments. Losing the vault key makes stored tenant secrets undecryptable; losing the CA key breaks agent identity; rotating a bootstrap key without updating both sides breaks certificate bootstrap. These are deploy-time *references*, never regenerated values — a first-time environment provisions them once, and every subsequent deployment reads the same ones.

**5. Segregation drift.** The rules are only enforced if the delivery path keeps them: RDS ingress limited to the Control Center security group, and Agent Runtime / Communication Hub task definitions carrying no DB address, user or password. The pipeline is the place this is checked — a task definition that acquires a database variable is an architecture violation, not a configuration choice.

---

## 5. Master Arch Update Instructions

Target: `docs/master/architecture/`.

1. **`system-overview.md` — add a cross-cutting section "Production Hosting & Delivery Path"** immediately after *Infrastructure & Configuration*: the two-workflow delivery path (integration → deployment), the single-image/three-service fact, the ECS Fargate single-account/region model, the managed-state dependency view (RDS PostgreSQL 16, ElastiCache Redis), and the segregation restatement — database access for Control Center only, no DB credentials on Agent Runtime or Communication Hub, agents only inside Agent Runtime. Include the §2 topology flowchart (≤15 nodes).
2. **`system-overview.md` — rewrite *Infrastructure & Configuration***: production is composed of three application services + frontend + OTEL collector + managed database + managed cache, plus an external OIDC provider; the setup tool remains the one-time operator step and the runtime still validates dependencies at startup. Mark `infra/helm/parthenon/` as legacy reference in one sentence.
3. **New page `modules/delivery-pipeline.md`** (register it in the README table): hosting comparison (Fargate vs EKS vs App Runner vs single EC2), the OIDC-federation access model, image tagging by commit SHA, the deployment sequence diagram from §4, and the rollback constraint for forward-only schema. Link to it from the System Overview section rather than duplicating the table.
4. **`security/certificate-management.md`** — add the production custody rule: CA key material is not task-local; it is restored from the managed secret store (or EFS) on cold start, and regeneration on task replacement is prohibited. State the 24h instance / 30d service validity as unchanged.
5. **`security/secret-protection.md`** — add the production custody model: all runtime secrets injected from the managed secret store at task start; vault key, CA key and bootstrap keys stable across deploys; no secret in images, build logs, pipeline output or committed files.
6. **`README.md`** — add the new module row and, if the observability/compose notes reference Kubernetes hosting, correct them to the ECS Fargate model.
7. Keep the existing conventions: Mermaid only, ≤15 nodes per diagram, service level only — no task-definition, pipeline or infrastructure excerpts.
