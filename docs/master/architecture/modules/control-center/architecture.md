# Control Center Architecture

Control Center (CC) is the platform's single database-connected service: the security authority (certificates, tenant authentication, API keys, permissions), the sole owner of the Platform DB, and the internal data plane that Agent Runtime and Communication Hub reach over mTLS. This page covers the authentication surface, core platform services, data management, and the Control Center Assistant; turn state, optimization, and runtime monitoring live on their own pages (index below).

## Position in the Platform

```mermaid
flowchart LR
    UI[Web UI]
    EXT[External MCP client]

    subgraph CC["Control Center — sole database owner"]
        API[API Surface<br/>tenant context · auth middleware]
        SEC[Security Services<br/>certificates · OIDC · API keys · permissions]
        CORE[Core Platform Services<br/>context · policy · governance · topology · logs]
        TURN[Conversation & Turn State<br/>activity · resume · checkpoint]
        MGMT[Assistant & Management Tools]
        DB[(Platform DB)]
    end

    CH[Communication Hub]
    AR[Agent Runtime]

    UI --> API
    EXT --> CH
    CH <-->|mTLS internal data plane| API
    AR <-->|mTLS internal data plane| API
    API --> SEC
    API --> CORE
    API --> TURN
    API --> MGMT
    SEC --> DB
    CORE --> DB
    TURN --> DB
    MGMT --> DB
    CORE -->|governed dispatch| CH
```

## Service Segregation Responsibilities

- **Only Control Center touches the database.** Agent Runtime executes and Communication Hub transports; neither holds database credentials, and every persistence need is an internal CC endpoint over mTLS.
- **One signing origin.** CC is the only signer of internal tenant headers; signed context is propagated to Agent Runtime and Communication Hub over the existing mTLS channels.
- **Data plane vs. non-data-plane.** Internal data-plane paths require the signed tenant binding; internal paths that are not data-plane (certificates, bootstrap, API-key validation) keep certificate-only auth.
- **Tenant context is established once**, before any feature logic, and is fail-closed — an unresolvable tenant is rejected, never defaulted.

## Core Services at a Glance

| Service | Responsibility | Detail |
|---|---|---|
| **Certificate authority** | Issues and renews agent-instance and service certificates for Agent Runtime and Communication Hub | [Certificate Management](../../security/certificate-management.md) |
| **Authentication & tenant context** | Tenant resolution plus the three-tier auth pipeline, with JWT validation bound to the resolved tenant | this page |
| **Permission resolution** | Role permissions intersected with agent-type visibility, resolved identically from certificate, API key, or user token | [API Key Security](../../security/api-key-security.md) |
| **Token health & refresh** | On-demand token refresh and token-health signal for identities and sessions; built-in (token-free) identities are not applicable | [Token Refresh](../token-refresh.md) |
| **Credential vault & key custody** | Sole crypto holder: tenant- and record-bound envelopes, wrapped tenant data keys, rotation, protection audit, startup key validation | this page, *Credential Vault & Key Custody* |
| **Licensing & tier defaults** | Per-tier default limit sets, licence seeding on tenant creation, and effective-limit resolution (override → tier default) | [Multi-Tenancy](../multi-tenancy.md) |
| **Platform email integration** | Platform-scoped, Control-Center-only sender: singleton platform-settings entity, protected platform-scope credential, derived four-state availability, test send | [Platform Email](../platform-email.md) |
| **Platform mail dispatch** | The one outbound path for platform lifecycle mail (registration verification, password reset, password-changed notice, test send); reuses the existing provider implementations and requires no channel row or recipient group | [Platform Email](../platform-email.md) |
| **Platform email delivery record** | One platform-scoped record per attempt — consumer, recipient, outcome, time, failure reason; never a credential, body, link or token | [Platform Email](../platform-email.md) |
| **Registration availability gate** | Refuses self-serve registration before any account, tenant or membership write when platform email cannot send | [Platform Email](../platform-email.md) |
| **Sign-in admission gate** | After password verification, refuses an unverified platform account with a distinct `email_not_verified` outcome and resend affordance; federated sign-in bypasses it | [Identity](../identity.md) |
| **Internal data plane** | Certificate-gated routers with per-caller allowlists for Communication Hub and Agent Runtime | this page, *Core Platform Services* |

The platform email path is **Control-Center-only and platform-scoped**: the provider implementations (SMTP / SendGrid / Resend), the protected-property handling and the delivery-outcome reporting are reused unchanged, but a platform send requires no channel row and no recipient group and never resolves a tenant. Its outcomes are deliberately narrow — a refusal (registration unavailable) or a verification-required result — and never a session; the account credential lifecycle, its tokens and its session invalidation remain owned by the platform account path.

## Module Pages

| Page | Covers |
|---|---|
| **[Conversations & Durable Turns](conversations.md)** | Intervention persistence, activity state, resume index, checkpoint store, terminal resolution, and the operator answer flow |
| **[Optimization, Authoring Models & Plans](optimization-and-plans.md)** | Optimize gate, authoring/optimizer model resolution, optimization mode, single-use live-test approvals, plan status and requires-fix |
| **[Agent Runtime Monitoring](runtime-monitoring.md)** | Live topology view: push channel, stream-first flow, canvas guarantees, permission parity, provenance |
| **[Control Center Assistant Security](../../security/control-center-assistant.md)** | Layered security model for delegated management capability |

## API Layer and Authentication

```mermaid
flowchart LR
    UI[Web UI]
    CH[Communication Hub]
    AR[Agent Runtime]
    API[Control Center APIs]
    AM[Auth Middleware]
    SAR[Super Admin Auth Service]
    OPR[Per-Tenant OIDC Provider Registry]
    SCAPI[System Config API]
    OCR[OIDC Config Service]
    DB[(Platform DB)]

    UI --> API
    CH -->|Caller: communication_hub| API
    AR -->|Caller: agent_runtime| API
    API --> AM
    AM -->|1. super admin| SAR
    AM -->|2. OIDC JWT| OPR
    API --> SCAPI
    SCAPI --> OCR
    SAR --> DB
    OCR --> DB
    OPR --> DB
```

## Core Platform Services

```mermaid
flowchart LR
    API[Control Center APIs]
    AKM[API Key Management Service]
    POL[Policy Resolution Service]
    CTX[Governed Context Assembler]
    CFG[Authoring Model Resolver]
    SOP[Default SOP Resolver]
    GOV[Governance and Audit Service]
    ELS[Execution Log Store]
    IRS[Intervene Request Store]
    CIT[Conversation Intervention Turns]
    TOPO[Runtime Topology Controller]
    TERM[Termination Orchestrator]
    CH[Communication Hub]
    DB[(Platform DB)]

    API --> AKM
    API --> POL
    API --> CTX
    API --> ELS
    API --> IRS
    API --> CIT
    API --> TOPO
    API --> TERM
    API --> GOV
    AKM --> DB
    CTX --> CFG
    CTX --> SOP
    CFG --> DB
    SOP --> DB
    POL --> DB
    GOV --> DB
    TOPO --> DB
    TERM --> CH
    CTX --> CH
```

## Credential Vault, Key Custody & Rotation

Every credential-bearing location — MCP OAuth client secrets and session credentials, model and decision-provider API keys, identity-provider client secrets, identity tokens, notification channel properties — is stored as a **tenant- and record-bound envelope**. Control Center is the only component that holds key material or performs crypto; Agent Runtime and Communication Hub never decrypt. The vault interface keeps its existing call shape for every consumer (MCP proxy, tool sync, OAuth refresh, model binding, config and identity services, token refresh, permission resolution, notifications, certificate authority, API routers); what changed is that tenant scope is mandatory and resolves from the request or the signed internal tenant context.

| Service | Responsibility |
|---|---|
| **Key & envelope service** | Loads the operator-held root key at startup with its generation identifier, unwraps the calling tenant's data key, encrypts/decrypts with an authenticated binding, and owns the envelope contract (format version · tenant · key generation) |
| **Tenant key store** | Per-tenant **wrapped** data keys with lifecycle state and generation, plus a platform scope for rows with no tenant assignment; the root key never enters the database |
| **Rotation & backfill** | Root-key rotation re-wraps tenant data keys without touching data; tenant data-key rotation re-encrypts that tenant's envelopes in resumable batches; legacy-format values upgrade on read/write |
| **Protection audit** | Classifies every secret-bearing value as protected, legacy-format, or plaintext-suspect and scans address fields for embedded credentials — counts and locations only, never a value |
| **API response layer** | Every secret-bearing response converges on the configured / not-configured indicator; a newly supplied or rotated secret is never echoed |

```mermaid
flowchart TB
    KEK["Operator-held root key<br/>outside the database"]
    subgraph CC["Control Center"]
        KS["Key & envelope service<br/>unwrap · encrypt · decrypt"]
        TKS[("Tenant key store<br/>wrapped data keys")]
        ROT["Rotation & backfill"]
        AUD["Protection audit"]
        CON["Call-time consumers<br/>MCP proxy · model · tokens · channels"]
        API["API response layer<br/>configured indicators"]
    end
    SEC[("Secret-bearing tables<br/>envelopes only")]
    AR["Agent Runtime<br/>no keys"]
    CH["Communication Hub<br/>no keys"]
    TGT["External systems<br/>MCP · model · IdP · channel"]

    KEK -->|"startup validation + load"| KS
    KS <-->|"wrap / unwrap"| TKS
    ROT -->|"re-wrap · re-encrypt"| KS
    AUD -->|"classify in place"| SEC
    KS <-->|"envelope read / write"| SEC
    SEC -->|"indicator only"| API
    CON -->|"decrypt at call time"| KS
    CON -->|"resolved credential, one call"| TGT
    AR -->|"tool call · no credential"| CH
    CH -->|"signed internal call"| CON
```

### Startup Key Validation

Before serving traffic, Control Center validates the external root key: an absent, known-placeholder, or insufficient-strength key is a **hard refusal to boot in production** with an actionable message, and an explicit warning elsewhere. A key-store or root-key load failure is a startup failure, not a degraded mode — secrets are never served unprotected to compensate.

### Tenant-Scoped Key Resolution & Adoption

Tenant scope is mandatory on every vault call and resolves from the resolved request or the signed internal tenant context; no caller can encrypt or decrypt outside a tenant scope. When a tenant is created and legacy rows are adopted, adopted secrets are **re-protected for the adopting tenant** with a new key generation and authenticated binding, so adopted integrations keep working and become tenant-bound instead of carrying an old binding forward. An unwrap failure — or a binding mismatch from another tenant, field, or record — fails closed with an attributable error and a recorded security event; there is no fallback to another tenant's key, and a mixed estate (legacy-format rows still readable) is a normal, non-erroring state.

## Licensing & Tier Defaults

Plan limits are data, not constants. Each commercial tier (free / team / enterprise) carries one editable default set covering the four governed dimensions — users, agent types, monthly executions, and built-in agent identities — with a built-in fallback when a tier row is missing. Resolution is **tenant licence override → tier default**. Provisioning seeds a new tenant with an explicit, editable licence derived from its tier, so no tenant starts unlicensed; editing a tier default affects tenants created afterwards and any dimension a licence does not override, and never rewrites an explicit tenant value. Licence history keeps supersede semantics (a new licence deactivates the previous active row), and every limit is enforced only here.

```mermaid
flowchart LR
    ADM["Platform console<br/>edit defaults + overrides"] --> TD[("Tier default limit sets<br/>free · team · enterprise")]
    TD --> PROV["Tenant provisioning<br/>seeds licence from tier"]
    PROV --> LIC[("Tenant licence<br/>explicit override")]
    ADM --> LIC
    LIC --> RES["Effective-limit resolution<br/>override → tier default"]
    TD --> RES
    RES --> Q["Quota gates<br/>users · agent types · built-in identities · executions"]
```

## Data Management and Observability

```mermaid
flowchart LR
    API[Control Center APIs]
    DTR[Data Type Registry]
    OS[Output Store]
    SV[Schema Validation Service]
    DB[(Platform DB)]
    OBS[Observability]
    POL[Policy Resolution Service]
    GOV[Governance and Audit Service]
    TERM[Termination Orchestrator]

    API --> DTR
    API --> OS
    API --> SV
    DTR --> DB
    OS --> DB
    SV --> DTR
    POL --> OBS
    GOV --> OBS
    TERM --> OBS
```

```mermaid
flowchart TB
    CALL[Inbound caller request]
    AUTH[Caller scope check]
    POLICY[Resolve effective guardrail policy]
    CONTEXT[Assemble governed context]
    DECIDE[Allow or deny decision]
    LOG[Governance event recording]
    REPLY[Policy and context response]
    DB[(Platform DB)]

    CALL --> AUTH
    AUTH --> POLICY
    POLICY --> CONTEXT
    CONTEXT --> DECIDE
    DECIDE --> LOG
    LOG --> DB
    DECIDE --> REPLY
    AUTH -->|Scope mismatch| LOG
```

## Auth Middleware & Tenant Context

Every inbound request first passes **tenant resolution middleware**: in multi-tenant mode the tenant is resolved exactly once from a verified source (tenant address subdomain, or tenant header for API/MCP clients) and bound to an immutable per-request tenant context — fail-closed, so an unresolvable tenant is rejected before any feature logic. The public registration endpoint group is the only switch-gated exemption; when the tenancy switch is off, resolution is bypassed and requests bind to the root tenant. Signed tenant context headers propagate to Agent Runtime and Communication Hub over the existing mTLS channels. On `/api/v1/internal/*` **data-plane** endpoints, the signed `X-Internal-Tenant-*` headers are **mandatory**: a shared dependency verifies the binding and rejects missing, stale, or invalidly signed requests with 401 before any handler or DB access; DB sessions without a resolved tenant are rejected (or bound to root when tenancy is off) and every data-plane service adds explicit tenant predicates as defense in depth. CC is the **only signing origin** for internal tenant headers; internal paths that are not data-plane (certificates, bootstrap, API-key validation) keep certificate-only auth.

Authentication is a three-tier pipeline shared across all inbound API calls; JWT validation is bound to the resolved tenant (a validated token's tenant claim must match, otherwise the request is rejected):

```mermaid
flowchart TD
    REQ[Inbound Request] --> TRM[Tenant Resolution Middleware<br/>resolve once · fail-closed]
    TRM --> AM[Auth Middleware]

    AM --> SA{Super-Admin Break-Glass<br/>enabled & token?}
    SA -->|yes| SAR[Super Admin Auth Service<br/>root workspace sign-in]
    SAR -->|bcrypt verify| SAC[(super_admin_credentials)]
    SAR -->|short-lived JWT| ID[Identity + Permissions<br/>tenant-bound]

    SA -->|no| OIDC{OIDC Bearer<br/>token?}
    OIDC -->|yes| OPR[Per-Tenant OIDC Provider Registry<br/>own slot only · root slot when tenancy off]
    OPR -->|hot-reload| IPC[(identity_provider_configs<br/>keyed by tenant)]
    OPR -->|JWKS validate + tenant claim check| ID

    OIDC -->|no| PUB{Public Path?}
    PUB -->|yes| ANON[Anonymous<br/>registration · verification · reset · sign-in]
    PUB -->|no| DENY[403]
```

### Platform Account Sign-In & Workspace Selection

Platform-issued accounts (email + password) authenticate outside the OIDC registry, through public account surfaces rather than a bearer token, and the tokens they eventually receive are indistinguishable to the rest of the pipeline.

- **Sign-in admission** — password verification is followed by an email-verification admission check: a verified account proceeds to session issuance, an unverified one is refused with the distinct `email_not_verified` outcome plus a resend affordance, and a wrong password stays generic. Federated sign-in never reaches the gate.
- **Selection endpoint** — when an account holds several active memberships, sign-in returns a chooser and a **selection credential** instead of a session; the workspace-selection endpoint re-checks the membership (and that the workspace is active) before it binds a tenant-bound session. The credential names only the subject and the permitted workspace ids.
- **Token-purpose rejection** — the selection credential is short-lived, single-purpose and **rejected by the normal authentication path**: any API call presenting it is refused at the middleware boundary, because it carries no tenant-bound claims. Only a workspace-selected session carries them, and API calls continue to carry the bound workspace in the tenant header.

The path, the chooser and the credential purpose are diagrammed in [Identity](../identity.md#tier-4-platform-account-sign-in--lifecycle); Control Center owns all of it and Agent Runtime and Communication Hub gain no new path.

### Super Admin Auth Service

- Stores bcrypt-hashed credentials in the `super_admin_credentials` table
- Issues short-lived internal JWTs (default 15-minute expiry, configurable)
- Seeded on first launch from environment variables (`SUPER_ADMIN_ENABLED`, `SUPER_ADMIN_USERNAME`, `SUPER_ADMIN_PASSWORD_HASH`)
- Enable/disable toggle: when disabled, all super admin login attempts are refused regardless of credentials
- Bypasses OIDC entirely — retained as the super-admin break-glass path at the root workspace sign-in

### Per-Tenant OIDC Provider Registry

- Registry keyed by tenant — the former global registry now resolves provider configurations per resolved tenant; each tenant's credentials are valid only inside that tenant
- Strict per-tenant resolution — each tenant validates only against its **own provider slot** (no shared/root fallback chain); the root slot serves platform sign-in and tenancy-off deployments
- Hot-reload: invalidated and refreshed when OIDC Config Service updates a provider, no restart required
- Caches JWKS keys per provider with TTL-based refresh
- Resolves provider type (`user` vs `agent`) from token claims or request context
- Supports concurrent multi-provider operation — separate issuers for users and agents
- JWT validation binds the token's tenant claim to the resolved tenant — mismatch is rejected; the owner's platform-issued account (email + password) authenticates outside this registry

## OIDC Config Service

- Full CRUD for identity provider configurations in the `identity_provider_configs` table
- Validates OIDC Discovery endpoints (issuer reachability, `.well-known/openid-configuration` fetch)
- Stores client secrets as tenant-bound protected envelopes; reads decrypt through the credential vault, and the configuration response exposes only a configured indicator
- Supports provider type enumeration: `user` and `agent`
- Each provider entry: issuer URL, client ID, protected client secret, scopes, claims mapping
- Replaces the legacy static `config/identity.yaml` approach; DB is the source of truth

## System Config API — Identity Provider Endpoints

JWT-protected endpoints for managing identity provider configurations, super admin settings, and OIDC connectivity testing. All provider configuration is stored in the database and loaded at startup by the OIDC Provider Registry. Client secrets are stored as tenant-bound protected envelopes and never returned.

## API Key Management Service

A new set of CC API endpoints and service logic for CRUD operations on API keys. Platform administrators provision API keys for external agent identities through JWT-protected REST endpoints.

- **Create**: Admin selects an existing agent identity and agent role; CC generates a cryptographically random key, stores its SHA-256 hash, and returns the clear-text key once
- **List**: Returns all keys with bound identity, role, status, creation date, and last-used date
- **Revoke**: Sets key status to `revoked`; immediately invalidates it for future authentication
- **Internal Validation**: mTLS-protected endpoint called exclusively by Communication Hub. CH sends the hashed key value; CC looks up the hash, checks status, resolves the bound identity/role/permission set, and returns the identity token. External agents never receive this token — CH holds it internally for MCP proxying.

### API Key Store (`agent_api_keys` table)

New table in the Platform DB storing SHA-256 hashed key values with metadata including identity binding, role assignment, status, and timestamp tracking. Managed through CC's standard model and Alembic migration toolchain.

### Permission Resolution Chain (API Key Path)

API keys reuse the existing permission engine without modification. The resolution chain is:

`API Key → bound agent identity → bound agent role → policy evaluation → allowed tools/skills/SOPs`

This is the same model used by internal agents — the API key provides an alternative entry point into the identity → role → permission resolution chain.

## Task Delegation Event Persistence

- **Execution Log Store**: Accepts new delegation-related execution log event types: `delegation_started`, `delegation_waiting`, `delegation_resumed`, `delegation_depth_blocked`, `delegation_timeout`, `delegation_failed`. These are persisted to the `ExecutionLogEntry` table via the internal log append endpoint and delivered to log viewers via the existing NDJSON stream.
- **Parent-Child Resolution**: Non-conversational intervention requests use the existing `AgentJob.parent_job_id` FK chain to resolve parent context — `InterveneRequest.agent_session_id` identifies the sub-agent session, and the parent is reached via FK traversal. No new schema columns were added.
- **Pending Intervention Query**: Returns outstanding intervention requests for a task agent session, used by the execution log viewer on reconnect to re-surface dialogs.
- **Delegation Status Query**: Returns current delegation state (active sub-agent types, depths, exit conditions) by querying recent delegation-related `ExecutionLogEntry` entries.

## Agent Data Type Registry

- **Data Type Registry**: Centralized catalogue of reusable typed schemas (`AgentDataType` model) stored in the `agent_data_types` table. Each data type defines a name, slug (canonical runtime identifier), description, and an ordered array of field definitions with types: `string`, `number`, `boolean`, `date`, `enum`. Administrators manage data types via CRUD REST endpoints. The registry enforces uniqueness on name and slug, blocks deletion when referenced by agent types (409 Conflict with referencing type list), and requires at least one field per data type.
- **API**: JWT-protected CRUD endpoints for data types. A `?usage=true` query returns referencing agent type counts for delete-guard UI.

## Output Store

- **Output Store** (`AgentOutput` model): Immutable typed output records in the `agent_outputs` table. Each record links to a data type, agent type, execution session, stores field values matching the data type schema, validation status (valid or validation_error), and raw output fallback. Queried by data type, agent type, date range, and session.
- **Agent Outputs Page**: Paginated JWT-protected query and CSV export endpoints.
- **Internal API**: mTLS-protected endpoints for Agent Runtime output persistence and `query_result` tool queries.
- **System Tool Endpoints** (mTLS-protected): Persists `AgentData` intermediate records, queries `AgentData` with filter guard, queries `AgentOutput` by filters, and resolves data type names to return matching typed outputs.

## Schema Validation Service

- **Schema Validation Service**: Lightweight payload validator invoked by Agent Runtime via mTLS. Accepts a data type ID and a payload, fetches the schema from the Data Type Registry, validates field types (string, number, boolean, ISO 8601 date, enum membership), required field presence, and default values. Returns validation result with field-level error details. Validation failure does not block execution — results are persisted with `validation_error` status and the raw output as fallback.

## Control Center Assistant

The Control Center Assistant is a **seeded, system-provided conversational agent type** that lets a Control Center user perform management tasks across the **Agents, Integrations, System and Tenant Admin** families — create / update / read of skills, SOPs, agent types, roles, identities, model configurations, schedules, data types, MCP Hub servers and sessions, notification channels and recipient groups, agent clients and API keys, user roles and permission policies, system configuration, decision providers and their model availability, dashboard indicators, execution and session history, tenant settings, members and invitations, and the tenant's own identity-provider slot. It is an ordinary agent: it executes in Agent Runtime and reaches management capability **only** through MCP tools. There is no Control Center-internal bypass and no elevated service path.

- **System-provided agent type** — provisioned idempotently for every tenant and marked system-protected (no user edit or delete), mirroring the system skill/role convention. Model selection stays a per-tenant operator decision; the chat surface guides the operator when no model is selected.
- **Knowledge-driven, not scripted** — a deterministic platform knowledge corpus plus an always-on instruction digest carry generic principles (understand before acting, resource completeness, prerequisite ordering, grant at the right level, reuse first) and reference facts, retrieved on demand during a turn. Seeded provisioning refreshes drifted knowledge/instruction text on restart.
- **Progressive tool disclosure** — the conversational context carries only a small constant meta set (dispatch a management tool, fetch one tool's schema, list the catalogue, search knowledge, request human approval); the full execution toolset stays registered for dispatch, grants, and external MCP clients. The catalogue gains a keyword filter so it stays navigable as families multiply, and the meta set itself does not grow with them.
- **Verb vocabulary with per-family subsets** — each family registers only the verbs its REST surface actually offers: `create`, `update`, `list`, `get`, plus one non-destructive state verb, `revoke_<singular>` (API keys, client deactivation, invitations, key revocation). The revoke verb carries the family's write action and never a delete; deletion is not registered at any layer. Read-only observation families register no write verb at all, so no write path exists for them.
- **Parent-scoped families** — a family nested under a parent resolves that parent by id or name **inside the tenant** before the child is written; an unknown parent returns not-found with no partial write. Sessions sit under their server, model availability under its provider, permission policies under their role, and members and invitations under their tenant.
- **No destructive operations** — deletion is not registered as a tool at any layer.

```mermaid
flowchart LR
    subgraph CC["Control Center (sole DB owner)"]
        SEED["Assistant Seeder<br/>per-tenant · idempotent"]
        AT["Assistant Agent Type<br/>system-provided"]
        KN["Knowledge Corpus<br/>principles + facts"]
        MT["Management MCP Tools<br/>create · update · read · revoke"]
        PAR["Permission Parity Map"]
        PE["Permission Engine"]
        DB[("PostgreSQL")]
    end
    AR["Agent Runtime"]
    CH["Communication Hub"]

    SEED --> AT
    SEED --> MT
    AT --> KN
    AR -->|"tools/call"| CH
    CH -->|"authorized dispatch"| MT
    MT --> PAR
    PAR --> PE
    MT --> DB
    PE --> DB
```

## Management MCP Toolset & Control Center MCP Entity

Management capability is served as MCP tools on a dedicated, per-tenant **Control Center MCP entity** (reserved slug `cc`), separate from the System entity that carries general system tools and from the decision namespace.

- **Namespace split** — management tools are canonically `cc____<verb>_<resource>`; general system tools keep `system____<bare>` and decision tools `decision____<name>`. `cc` is a reserved server slug, so no custom MCP server can collide with it. Splitting the families makes management capability independently grantable and keeps general agent tooling untouched.
- **Entity contents** — the create/update/read/revoke execution tools for the **twenty-eight** resource families (eighteen of them added when the assistant's remit widened to Integrations, System and Tenant Admin) plus the assistant meta tools, and the read-only observation families (dashboard indicators, MCP tool discovery, notification delivery log, execution and session history), which register `list` / `get` only. Read covers `list_*` / `get_*`; no delete verb exists in the namespace.
- **System-managed lifecycle** — the seeder is the only writer. The entity is immutable (update, delete, sync, and OAuth configuration are refused for everyone, including `manage` holders) and sessionless (no MCP sessions; access flows through role/skill grants). Reads expose the system-managed flag and the UI presents it as a protected integration; tool grants onto its tools remain available to `manage` holders.
- **Visibility permission** — `integration::control_center` with `read` (see the entity, its tools, and management-toolset reads) and `manage` (grant/revoke its tools and define configuration around it). Deny-by-default; existing `integration::*` and `*::*` wildcards cover administrators. The type is registered in both the backend manifest and the frontend mirror.
- **Read-only dependency visibility** — a `cc` tool already referenced by a tenant's skill stays visible (read-only) to a caller without the entity permission, so saving can never silently drop a dependency; the rest of the catalogue is never exposed.

**Permission parity** — every management tool is keyed to the same `(resource_type, action)` its REST equivalent enforces, so an MCP call can never perform an action the REST API would deny:

| Resource family | Resource type | Write action | Read action |
|---|---|---|---|
| Skills | `agent::skills` | `create` / `update` | `read` |
| SOPs | `agent::sops` | `manage` | `read` |
| Agent types | `agent` | `create` / `update` | `read` |
| Agent roles | `agent` | `create` / `update` | `read` |
| Agent identities | `agent` | `create` / `update` | `read` |
| Model configurations | `agent` | `create` / `update` | `read` |
| Schedules | `agent::schedules` | `create` / `update` | `read` |
| Data types | `agent::data_types` | `create` / `update` | `read` |
| MCP Hub connections | `integration::mcp_hub` | `create` / `update` | `read` |
| Notification channels | `integration::notifications` | `manage` | `read` |
| Recipient groups | `integration::notifications` | `manage` | `read` |
| Notification delivery log *(read-only)* | `integration::notifications` | — | `read` |
| MCP sessions *(parent: server)* | `integration::mcp_hub` | `manage` | `manage` — mirrors REST, which guards even the list on `manage` |
| MCP tool discovery *(read-only)* | `integration::mcp_hub` | — | `read` |
| Agent clients | `agent::clients` *(new submodule)* | `manage` | `read` |
| Agent API keys | `agent::api_keys` | `manage` (revoke = `manage`) | `manage` — the router guards list/get on `manage`, so a `read` would be looser than REST |
| User roles | `system::permissions` | `create` / `manage` | `read` |
| Permission policies *(parent: role)* | `system::permissions` | `create` / `manage` | `read` |
| System configuration | bare `agent` (consolidation onto `system::system_config` is a follow-up) | `update` | `read` |
| Decision model providers | `system::system_one` | `manage` | `read` |
| Decision model availability *(parent: provider)* | `system::system_one` | `manage` | `read` |
| Dashboard indicators *(read-only)* | `system::observability` entry, then per-card domain checks | — | `read` + the same per-domain permissions the screen uses |
| Execution and session history *(read-only)* | `agent::trails` | — | `read` |
| Tenant settings | `tenant::settings` | `manage` (single row, update only) | `read` |
| Tenant members *(parent: tenant)* | `tenant::members` | `create` / `manage` | `read` |
| Tenant invitations *(parent: tenant)* | `tenant::members` | `create` / `manage` (revoke = `manage`) | `read` |
| Tenant identity-provider config | `tenant::identity_providers` *(new submodule)* | `manage` | `read` |

Two parity corrections were taken rather than inherited, because the alternative would have made the assistant looser than REST: agent clients moved off the bare `agent` type (which cannot express `manage` in a manifest-driven UI) onto `agent::clients`, and the tenant identity-provider routes moved off path-only authentication onto `tenant::identity_providers` — path-only auth would otherwise have let any authenticated member rewire sign-in policy through conversation. Platform-console provider routes stay platform-gated and out of the assistant's reach; the unauthenticated sign-in discovery probe stays public.

**Credential boundary.** Six families can mint or hold credentials — agent API keys, agent clients, notification channels, MCP sessions, decision-model providers and tenant identity providers. None declares a secret field as writable: the assistant returns configured indicators only, omission on update preserves the stored value, and rotation or one-time reveal stays in the UI. Where a family mints a one-time value, the assistant states the UI delivery path **before** the write rather than after. No secret, token or clear-text key ever enters a prompt or a transcript.

**Read-only observation families.** Dashboard indicators, MCP tool discovery, the notification delivery log, and execution/session history register no write verb, so no preview, no approval and no mutation path exists for them. They answer with the same values the screen shows and honour the same per-domain permissions, so a caller without the underlying domain grant reads a permission-denied answer instead of a hidden one.

Parity is evaluated twice: when the catalogue is listed (only tools the caller may invoke are shown) and again before the write is executed. Out-of-scope resources and delete-shaped requests are declined in-band before any mutation.

### Full-Field Management Payloads

Conversational management reaches **parity with the web UI edit surface**: each create/update handler accepts the complete field set its UI form accepts, and the system tool registry exposes typed per-resource parameter schemas instead of a free-form payload object. Enrichment of dependent fields (bindings, grants, tool associations) follows the same pattern at both routing layers.

```mermaid
flowchart LR
    A["Management tool invocation<br/>per resource family"] --> B["Payload validator / normalizer<br/>enums · id or name resolution · required fields"]
    B -->|valid| C["Domain service write<br/>sole database owner"]
    B -->|invalid| D["Structured validation error<br/>field · problem · remedy"]
    D -->|"agent self-corrects and retries"| A
    E["System tool registry<br/>typed per-resource schemas"] --> A
    F["Parity map<br/>resource type + action"] --> A
    C --> G[(Platform DB)]
```

Validation never substitutes for authorization: parity is re-checked per invocation before the handler runs, and a well-formed but out-of-scope payload is still refused. Structured errors exist so the assistant can repair its own request without widening what it may do.

### Confirmation & Human-in-the-Loop Flow

Every **create or update** is previewed and approved before execution; reads are unaffected.

- **Canonical preview** — a heading plus one field/value table of the exact payload (updates: only changed fields, old → new). Agent-type creation previews model, identity, role, skills, and grants, and an agent type without a working model and an identity or role is never created.
- **Approval as a tool call** — approval is requested through the platform human-intervention mechanism, so the same policy, audit, and UI path serves the assistant as any other agent.
- **Suspension, not replay** — a conversational approval is a pause on Control Center-owned durable state, so the confirmation survives a restart, failover, or instance replacement and resumes on whichever instance can load the turn; a replayed request is de-duplicated and an already-answered one returns the stored operator response, so approval can never execute twice. The pause itself is described in [Conversations & Durable Turns](conversations.md).
- **Rejection and timeout are explicit** — a rejection executes nothing; a timeout returns an explicit "not executed" result to the agent rather than a silent success. An unanswered confirmation beyond its validity window resolves terminally as not applied.

```mermaid
sequenceDiagram
    participant U as User
    participant AS as Assistant (Agent Runtime)
    participant CH as Communication Hub
    participant CC as Control Center

    U->>AS: "Create a skill that ..."
    AS->>AS: discover + assemble complete payload
    AS->>CH: request approval (human intervention)
    CH->>U: intervention request with table preview
    AS->>CH: paused turn checkpoint
    CH->>CC: persist pause state (resume index)
    Note over AS,CC: durable pause · answerable on any instance
    U->>CH: approve
    CH->>CC: intervention response (recorded once)
    CC-->>AS: single resume dispatch
    AS->>CH: tools/call cc____create_skill
    CH->>CC: user-scope dispatch + parity check
    CC-->>AS: result
    AS-->>U: natural-language confirmation
```

### Guardrails, Timeouts and Turn Supervision

- **Iteration budget** — the assistant is seeded with a guardrail iteration budget sized for multi-step management workflows (several discovery calls plus the writes), far above the platform default; the per-agent-type policy is the single source of truth for the runtime monitor.
- **Layered time bounds** — the strict per-turn model timeout still fires on a hung provider; while an approval is pending the wait is re-armed up to a longer intervention timeout, kept below the Communication Hub turn watchdog. Session end terminates in-flight work.
- **Actionable failures** — guardrail stops and turn failures are mapped to structured, human-readable error turns persisted exactly once, so a long management turn never ends in silence.
