# Services — Master Inventory

All containers and pods that make up a complete Parthenon deployment. Update this file whenever a service is added, removed, or renamed.

This inventory applies to both deployment targets:
- **Docker Compose** (self-hosted / development): container names match the `Container / Pod Name` column
- **Kubernetes / Helm** (production): pod names are derived from the Helm release name and the service name using the `_helpers.tpl` `fullname` helper

---

## Service Inventory

| Service | Container / Pod Name | Role |
|---------|----------------------|------|
| API Gateway | `nginx` | Reverse proxy routing all inbound HTTP and WebSocket traffic to Control Center and Communication Hub; TLS termination in production |
| Control Center | `control-center` | Sole owner of the PostgreSQL database. Hosts the Platform REST API (identity, MCP Hub, skills, agents, scheduling, notifications, conversations, results), acts as Certificate Authority (issues X.509 certs to Agent Runtime and Communication Hub), manages identity tokens, runs the OIDC Provider Registry (dynamic discovery of identity providers configured in the database), authenticates super admin logins (local credential path for bootstrap/recovery), and triggers execution and message dispatch on peer services. Owns the persisted conversational state: the authoritative per-session activity record (`conversation_activities`), the durable paused-turn store (`conversation_turn_resumes` plus the opaque `conversation_turn_checkpoints` payload), the activity reaper that doubles as the Terminal Resolver, and the tenant-scoped turn-resume answerable window. Owns the agent identity **kind** discriminator (`provider_backed` vs `built_in`), the built-in identity quota dimension (derived live from records — no counter rows) and the save-time credential-requirement guard that refuses a built-in identity on a server declared per-identity credentials. Resolves effective licence limits as tenant override → tier plan default (the `license_tier_defaults` rows are the canonical per-tier defaults) and is the sole holder of the external master key: it wraps/unwraps tenant data keys and is the only service that decrypts protected secrets. Owns the **platform email integration**: the singleton platform-settings sender, its platform-scope protected credential, the platform mail dispatch path (verification, password reset, password-changed notice, test send) and the per-attempt platform delivery record — reusing the existing SMTP/SendGrid/Resend providers with no channel row and no recipient group. Drives the two admission gates it enables: self-serve registration is offered only while the integration is configured, enabled and not known-failing (**refused before any write otherwise**), and a platform-issued account cannot sign in until its address is verified. Also exposes the internal platform-token credential-generation validation route that Communication Hub calls (the hub gains no database access). At startup, validates the identity provider configuration (does NOT provision — provisioning is handled by the consolidated setup tool) and logs the configuration source for every infrastructure connection (env var, YAML, or default). |
| Setup Tool | `setup` (profiles: `[setup]`) | Consolidated setup CLI run as a one-shot service. Provisions the Keycloak realm, clients, roles, and admin user; verifies database readiness and seeds roles/permissions/skills; bootstraps the certificate authority for mTLS. Requires Keycloak admin credentials but runs independently of runtime services — never triggered by application startup. Exits after completing. |
| Agent Runtime | `agent-runtime` | LangChain executor with no durable local state. Receives execution triggers from Control Center over mTLS. Fetches all agent context (plan, skills, model config) from Control Center data APIs. Executes the observe-reason-act loop; conversational turns build the agent with a durable checkpointer whose paused state is persisted through Communication Hub to Control Center, so a paused turn is loadable and resumable by **any** instance. Posts results back to Control Center. No direct database access. |
| Communication Hub | `communication-hub` | Message broker and agent gateway. Accepts Web UI WebSocket connections authenticated by JWT. Accepts MCP connections from external third-party agents authenticated via API key (Bearer token or query parameter) in addition to internal Agent Runtime agents authenticated via mTLS certificates. Projects and hydrates the authoritative conversation activity state read from Control Center, relays AR checkpoint payloads (transport only — size guard, no inspection, no persistence), and performs a single de-duplicated conversation-scoped resume dispatch. Hosts the **third-party integration gateway** (`/integrate/*` public routes — conversation chat, typed submit, widget/theme config, SDK distribution; enabled via `INTEGRATION_GATEWAY_ENABLED`): validates client credentials via Control Center over mTLS, enforces per-client allowed origins and rate limits (in-memory counters), and routes client invocations to Agent Runtime with the target agent type's own identity — the client credential is never an identity. Receives message dispatch commands from Control Center over mTLS. Validates agent certificates and resolves identity per tool call via Control Center. Routes all tool calls using the unified `server____tool` convention — `system____*` to internal handlers (including `system____load_skills` for external agent skill discovery with incremental sync), `<server>____*` to MCP Hub. No direct database access. |
| Keycloak | `parthenon-keycloak` | Bundled OpenID Connect identity provider; manages the `parthenon` realm (human users) and `ai_agents` realm (agent identities). **Optional in production** — only required for dev/demo deployments or when no external OIDC providers are configured in the database. If all identity providers are configured via the System Config UI with external OIDC, the Keycloak service can be omitted. |
| Web UI | `web-ui` | React/Vite SPA providing admin configuration modules, real-time operations dashboards, observability panels, and user-to-agent chat |
| OTEL Collector | `otel-collector` | Receives OTLP telemetry (traces, metrics, logs) from all services; fans out to Prometheus, Jaeger, and Loki backends |
| PostgreSQL | `postgres` | Primary relational data store — accessed only by Control Center |
| Redis | `redis` | In-memory data store for Control Center cache/pubsub, Communication Hub session context, and Agent Session Queue |
| MCP Demo App | `parthenon-mcp-demo-app` | Standalone MCP server demonstrating end-to-end dual-identity propagation. Authenticates with the `ai_agents` realm (agent identities) and optionally the `parthenon` realm (user identities) when `KEYCLOAK_USER_REALM` is configured. Registers with the MCP Hub under slug `demo` and exposes ten tools in two modes: three greeting/identity tools — `helloWorld` (no role gating), `helloAgent` (requires agent `mcp_role: demo_agent`), `helloUser` (requires user `mcp_role: demo_user`) — and seven fictional airline-booking tools (`searchFlights`, `bookTicket`, `generatePaymentLink`, `checkTicketStatus`, `checkInPassenger`, `selectSeat`, `cancelBooking`) over a deterministic in-memory seed store. Requires either a single realm (backward-compatible) or two realms for full dual-identity validation coverage. |

---

## Data Access Boundaries

| Service | Database | Redis |
|---------|----------|-------|
| **Control Center** | Direct read/write (sole owner) | Read/write (cache, pubsub) |
| **Agent Runtime** | None — all data via Control Center APIs | None |
| **Communication Hub** | None — all data via Control Center APIs | Read/write (session context, pubsub) |

---

## Control Center Internal API Boundary Model

The Control Center internal API is caller-scoped and deny-by-default. Access is granted only when all of the following are true:
- caller certificate is valid and maps to a known service identity
- caller type matches policy (`agent_runtime` or `communication_hub`)
- route and method are explicitly allowlisted for that caller type

### Caller-specific deployment notes

| Caller Type | Allowed Internal API Surface | Explicitly Disallowed |
|-------------|------------------------------|-----------------------|
| Agent Runtime | Runtime-essential certificate lifecycle and execution support endpoints required to run agent sessions | Communication Hub-only internal routes, administrative policy routes, and any endpoint not explicitly in the Agent Runtime allowlist |
| Communication Hub | Hub-essential certificate validation, token-resolution support, API key validation (`POST /internal/auth/validate-api-key`), platform-issued token credential-generation validation, and routing support endpoints required for message and tool-call brokering | Agent Runtime-only internal routes, administrative policy routes, and any endpoint not explicitly in the Communication Hub allowlist |

### Service boundary guarantees

- Agent Runtime and Communication Hub never receive database credentials or direct database routes.
- Caller-specific policy ownership remains in Control Center and is versioned for audit and rollback.
- Unknown caller types, missing caller identity, and certificate mismatches are denied by default.

---

## Agent Execution Guardrails — Responsibility Boundaries and Rollout Order

Use this model for every execution-guardrail revision.

### Responsibility boundaries

| Service | Guardrail responsibility |
|---------|--------------------------|
| Control Center | Policy source of truth, policy snapshot resolution, and persistence of structured guardrail stop reasons and conversational token telemetry |
| Communication Hub | Forwarding boundary that preserves policy snapshot, stop-reason metadata, and conversational token telemetry without remapping |
| Agent Runtime | Execution-time guardrail enforcement (cycle detection, cumulative iteration limits, timeout, delegation depth/step budgets, mode-aware token behavior) |

### Rollout order

1. Deploy Control Center first to ensure policy and persistence readiness.
2. Deploy Communication Hub second to preserve guardrail metadata across direct and delegated routes.
3. Deploy Agent Runtime third to activate enforcement against an already compatible policy and forwarding contract.

### Boundary guardrails

- Agent Runtime and Communication Hub must not become policy owners.
- Agent Runtime and Communication Hub must not gain direct database access.
- Guardrail metadata contracts must remain stable across service boundaries during rollout and rollback.

---

## Multi-Tenancy — Runtime Mode Note

Multi-tenancy introduces **no new containers or pods**. It is a runtime mode of the existing three backend services, enabled via the `multi_tenancy_enabled` database platform setting (see [environment-variables.md](environment-variables.md) §Multi-Tenancy).

- `TENANT_CONTEXT_SIGNING_KEY` must be set **identically** on Control Center, Agent Runtime, and Communication Hub — CC signs tenant context headers; AR/CH verify them over the existing mTLS channels.
- `TENANT_ADDRESS_BASE_DOMAIN` is set on Control Center only, and only when subdomain tenant resolution is used.
- No changes to data access boundaries: PostgreSQL remains owned solely by Control Center; tenant scoping is enforced there and propagated to AR/CH via signed headers.

---

## Conversational Turn Durability — Responsibility Boundaries and Rollout Order

No new containers or pods: durable conversation state is a responsibility shift among the existing three services plus one tenant-scoped setting.

| Service | Responsibility |
|---------|----------------|
| Control Center | Sole writer of the activity record, the resume index, and the checkpoint payload. Runs the reaper / Terminal Resolver (protects live pauses, terminalises expired/superseded/abandoned ones, purges resolved payloads) and owns the answerable window (tenant policy over platform default). Arbitration of the single-active-resumer claim happens here. |
| Communication Hub | Transport and projection only. Forwards activity transitions to CC, hydrates activity on connect and for `status_ping`, beats a liveness touch for live turns, relays checkpoint save/load (size-guarded, never inspected or persisted), and dispatches a conversation-scoped resume exactly once. |
| Agent Runtime | Executor and courier. Emits activity transitions over the CH-bound turn stream, flushes the checkpoint before reporting a turn as waiting, and resumes from CC-owned state on any instance. Holds no datastore credential or endpoint. |

Rollout order: **migrate on CC → CC → CH → AR → Web UI**. New CC + old AR is supported (the legacy in-process pause path stays available). New CH or new AR against old CC is **not** supported — the relay target and checkpoint writes do not exist there.

Boundary guarantees:

- A turn shown as "waiting for your input" holds a live resume record; a turn with no live record is never shown as waiting.
- Paused-turn durability does not depend on Redis or on instance affinity — a Redis flush or an AR/CH replacement does not lose a pause.
- The checkpoint payload carries conversation/agent state only — never identity tokens, credentials, or decrypted secrets.

---

## Built-in Agent Identities — Responsibility Boundaries and Rollout Order

No new containers or pods. A built-in identity is a second **kind** of agent principal in the existing identity model, not a new service or trust path.

| Service | Change |
|---------|--------|
| Control Center | Owns the identity-kind discriminator, the built-in identity quota dimension (live-derived, no counter rows), the save-time credential-requirement guard, and the retire route. Provider-backed identities keep their token-health, refresh and re-authentication behaviour unchanged. |
| Agent Runtime | **No change.** Consumes the preflight verdict and never sees the identity kind. No rebuild required. |
| Communication Hub | **No change.** No rebuild required. |

Rollout order: **migration → Control Center → Web UI**. The licence decision for existing tenants is made in the platform tenants console (see [database-migrations.md](database-migrations.md) for the tier-default reconciliation).

---

## Platform Account Lifecycle — Responsibility Boundaries and Rollout Order

No new container, port, database user/role, outbound dependency class, queue, or cache. Platform email reuses the operator's existing SMTP / SendGrid / Resend provider account as a new **sender identity**; account verification and password reset are responsibilities inside the existing services.

| Service | Change |
|---------|--------|
| Control Center | Owns the platform email integration (platform-scope credential, derived four-state availability, platform delivery record, test send), the registration-availability and sign-in verification gates, email verification requests, the password reset/change endpoints and the account-lifecycle audit events. Exposes a new internal platform-token credential-generation validation route. |
| Communication Hub | **No database access and no mail path.** Its `/mcp*` platform-token check is delegated to the Control Center internal validation route; the hub validates no credential generation locally. Otherwise unchanged (restarts with the backend set). |
| Agent Runtime | **No change.** No rebuild required; the hub and runtime never receive platform mail, verification/reset tokens, or the platform credential. |
| Web UI | New platform settings card, check-email and verification result pages, forgot/reset password and signed-in change surfaces; ships last. |

Rollout order: **backup → migrate `8f3940ed743a` → migrate `2fa75d5b298e` → Control Center → Agent Runtime (restart only) → Communication Hub → Web UI → configure and test the integration**. Control Center must be live before Communication Hub; a new hub against an old Control Center fails closed on platform-account MCP access.

Boundary guarantees:

- Account-lifecycle mail leaves Control Center only. It never resolves a tenant, a tenant channel, a recipient group, or a tenant delivery log — a reset request arrives before any tenant context exists.
- The platform credential is a platform-scope envelope; Agent Runtime and Communication Hub hold no key material and receive no credential.
- Email is optional for the platform as a whole (deploy, existing verified accounts, and OIDC-federated sign-in work without it) but **mandatory for self-serve onboarding**: absent, disabled or failing, registration is refused up front with nothing written and unverified accounts cannot sign in. Existing verified accounts and federated sign-in are unaffected, so the degradation is silent unless watched.

---

## Tenant Secret Protection — Key Custody Boundary

No new container, external dependency, or cloud key service. The two new tables (wrapped per-tenant data keys and rotation runs) live in the existing Control Center database.

| Service | Key material |
|---------|--------------|
| Control Center | Sole holder of the external master key and the only service that decrypts protected secrets. Supplies the key through the deployment secret store, identical on every replica. |
| Agent Runtime | **None.** The deployment manifest must carry no key variable. |
| Communication Hub | **None.** The deployment manifest must carry no key variable. |

Data access boundaries in the table above are unchanged: PostgreSQL remains owned solely by Control Center; AR and CH gain no data path and no key.

The database stores only **wrapped** data keys. A database dump or volume snapshot must remain worthless without the externally held key, so never co-locate the key with a database backup.

---

## Service Dependencies

```mermaid
flowchart TD
    postgres --> keycloak
    redis --> keycloak
    setup[setup — one-shot] --> keycloak
    keycloak --> control-center
    postgres --> control-center
    redis --> control-center
    control-center --> agent-runtime
    control-center --> communication-hub
    agent-runtime -->|tool calls| communication-hub
    control-center --> nginx
    communication-hub --> nginx
    nginx --> web-ui
    agent-runtime --> otel-collector
    communication-hub --> otel-collector
    control-center --> otel-collector
```

All services depend on `postgres` and `redis` being healthy. Keycloak is optional in production — only start it for dev/demo deployments or when `SUPER_ADMIN_ENABLED=true` with no OIDC DB config and the setup wizard provisions the bundled Keycloak. Agent Runtime and Communication Hub bootstrap by requesting certificates from Control Center — Control Center must be healthy before they start. `nginx` must be deployed after all backend services are healthy. `mcp-demo-app` depends on `keycloak` (healthy) and `control-center` (healthy).

The **setup tool** (`profiles: [setup]`) is a one-shot service that runs BEFORE the runtime services. It provisions the Keycloak realm and bootstraps certificates using Keycloak admin credentials, then exits. The Control Center no longer auto-provisions Keycloak — it validates the existing configuration at startup and fails if the realm is not found.
