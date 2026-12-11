# Token Expiry Alerting Test Plan

## Scope

Covers token expiry alerting across Control Center, Communication Hub (gateway preflight), frontend dashboard cards and topology badges, and database schema/migrations. This feature enforces pre-execution token health checks with clear warnings/blocking, tenant isolation, and remediation paths.

## Coverage Areas

### 1. Token Health Classification (Backend)
- Classification boundaries for agent identities (`refresh_token_expires_at` authoritative when a refresh token exists; `token_expires_at` fallback) and MCP sessions (`oauth_refresh_expires_at` authoritative when present; `oauth_expires_at` fallback; `requires_reauth` → expired)
- States: `healthy`, `expiring` (within 7 days), `expired`, `unknown` (no usable timestamp). An expired access token with a valid refresh token is NOT expired.
- Regression: no surface (dashboard cards, identity list, MCP session list, topology) reports a refreshable credential as expired; identity/session labels explicitly identify refresh-token status and expiry.
- Read-time recomputation overrides stale persisted state
- Inactive MCP sessions excluded from aggregation

**Test files:**
- [backend/tests/services/test_token_health_service.py](../../../../backend/tests/services/test_token_health_service.py) — Health classification, persistence, preflight resolution

### 2. Token Refresh Engine & Persistence (Backend)
- Identity refresh persists `refresh_token_expires_at`, `last_token_refresh_outcome`, `token_health_state`
- MCP OAuth refresh persists health fields on `McpSession` and writes `TokenRefreshLog` with nullable `mcp_session_id`
- Failed refresh attempts recorded without corrupting health state

**Test files:**
- [backend/tests/services/test_token_health_service.py](../../../../backend/tests/services/test_token_health_service.py)

### 3. Dashboard Token Health API (Backend)
- `GET /api/v1/dashboard/token-health` returns counts and itemized details per category with remediation targets/paths
- JWT auth required; tenant scoping enforced
- Permission-checked visibility; remediation triggers (`/agents/identities/{id}/refresh`, `/mcp/sessions/{id}/re-auth`)

**Test files:**
- [backend/tests/api/v1/test_token_health_api.py](../../../../backend/tests/api/v1/test_token_health_api.py)

### 4. Execution Preflight API (Backend)
- PROCEED / PROCEED+WARN / BLOCKED resolution including full subagent composition (static + `AgentRunRelationship` trees)
- Per-target messages naming affected identity/session
- Fail-closed 401 without valid signed `X-Internal-Tenant-*` headers
- `TokenHealthCheck` audit rows written for every evaluation (insert-only)

**Test files:**
- [backend/tests/api/v1/test_token_health_api.py](../../../../backend/tests/api/v1/test_token_health_api.py)
- [backend/tests/services/test_token_health_service.py](../../../../backend/tests/services/test_token_health_service.py)

### 5. Agent Gateway Preflight Gate (Communication Hub)
- BLOCKED prevents execution start for agent and all associated subagents; user-facing message names identity/session
- PROCEED+WARN allows execution while surfacing warnings
- Uses `internal_httpx_client` only; no token material forwarded
- Fails closed on PermissionDenied/CC-unavailable

**Test files:**
- [backend/tests/communication_hub/test_gateway_preflight_gate.py](../../../../backend/tests/communication_hub/test_gateway_preflight_gate.py)

### 6. Dashboard Cards + Remediation Routing (Frontend)
- Separate expired/expiring indicators for agent identities and MCP sessions
- Click-through navigates to `AgentIdentityListPage` / `McpSessionManager`
- Permission-denied placeholder per `StatCard` pattern; i18n via `t()`
- Warnings disappear after refresh/re-auth (refetch)

**Test files:**
- [frontend/src/__tests__/TokenHealthDashboard.test.tsx](../../../../frontend/src/__tests__/TokenHealthDashboard.test.tsx)

### 7. Topology Badges (Frontend)
- Warning badge for containers with identity/MCP session ≤7 days to expiry; error badge for expired
- Badges rendered in `PanelTopologyCanvas` / `TopologyDiagramRenderer` in viewBox units
- Graceful handling when health data missing

**Test files:**
- [frontend/src/__tests__/PanelTopologyTokenHealth.test.tsx](../../../../frontend/src/__tests__/PanelTopologyTokenHealth.test.tsx)
- [frontend/src/__tests__/TopologyDiagramRenderer.test.tsx](../../../../frontend/src/__tests__/TopologyDiagramRenderer.test.tsx)

### 8. DB Migration & Schema (Backend)
- New columns/tables/indexes applied cleanly; `TokenHealthCheck` audit table created
- `TokenRefreshLog.mcp_session_id` nullable (backward compatible)
- ORM round-trips verified

**Test files:**
- [backend/tests/db/test_token_health_schema.py](../../../../backend/tests/db/test_token_health_schema.py)

### 9. E2E Flows (Mocked + Real-Backend Considerations)
- Dashboard alerts → click-through remediation → warnings cleared
- Execution BLOCKED with named identity (including subagent) when a refresh token is expired or its refresh failed; expiring refresh tokens warn and proceed; a refreshable expired access token does not block
- Topology warning/error badges

**Test files:**
- [e2e/tests/token-expiry-dashboard-remediation.spec.ts](../../../../e2e/tests/token-expiry-dashboard-remediation.spec.ts)
- [e2e/tests/token-expiry-execution-preflight.spec.ts](../../../../e2e/tests/token-expiry-execution-preflight.spec.ts)
- [e2e/tests/token-expiry-topology-badges.spec.ts](../../../../e2e/tests/token-expiry-topology-badges.spec.ts)

### 10. Security & Tenant Isolation
- Tenant-scoped data and audit records
- Agents never receive token material
- Internal preflight fails closed without signed headers
- Resource types registered in backend and frontend manifests

**Test files:**
- [backend/tests/api/v1/test_token_health_api.py](../../../../backend/tests/api/v1/test_token_health_api.py)
- [backend/tests/services/test_token_health_service.py](../../../../backend/tests/services/test_token_health_service.py)

## Critical Scenarios (WHEN/THEN)

Compact pass/fail statements for the coverage areas above.

| WHEN | THEN |
|---|---|
| An agent identity's refresh token is within the warning window | It is classified as expiring and appears in the dashboard's expiring indicator, not as expired |
| An agent identity's refresh token is past expiry or its refresh failed unrecoverably | It is classified as expired and execution is blocked with a message naming that identity |
| An identity's access token has expired but its refresh token is still valid | It is NOT reported as expired and execution proceeds |
| An MCP session's OAuth refresh is no longer possible | The session is flagged as needing re-authentication and is counted as expired for that session only |
| A run's target chain includes an expired token on a subagent | Execution is blocked and the message names the affected subagent |
| A run has only a warning-level token | Execution proceeds with the warning surfaced to the operator |
| The operator completes refresh or re-auth from the dashboard alert | The warning clears on the next read and the dashboard counts drop |
| A user without permission opens the dashboard | The token-health cards show a permission-denied placeholder rather than an error |
| A built-in (token-free) agent identity exists | It produces no state, count, badge or preflight target and never appears as expired |
| The internal preflight endpoint is called without signed tenant headers | It fails closed rather than answering |

## Acceptance Criteria
- Dashboard shows separate expired/expiring **refresh-token** indicators for agent identities and MCP sessions with click-through remediation; identity and session lists label the refresh-token status
- Expired refresh tokens (or unrecoverable refresh failures) block execution with named identity/session; expiring refresh tokens warn but proceed; refreshable expired access tokens do not block
- No token failure discoverable only at execution time
- Topology shows warning/error badges appropriately
- All preflight evaluations create `TokenHealthCheck` audit rows
- Internal preflight fails closed without signed headers
- Warnings clear after successful refresh/re-auth
- Tenant isolation enforced end-to-end
- All UI text uses i18next; types mirror backend enums

## Execution Results (2026-10-27)
| Layer | Suites | Result |
|---|---|---|
| Backend (pytest) | token health service 23 + gateway gate 8 + token-health API 6 + schema/migration 10 | 47 passed |
| Frontend (Vitest) | TokenHealthDashboard 5 + PanelTopologyTokenHealth 6 (full suite 1739 passed / 1 pre-existing unrelated failure) | pass |
| E2E (Playwright, mocked) | dashboard remediation 6 + execution preflight 2 + topology badges 4 | 12 passed |

---

## builtin-agent-identities Update (2026-12)

Token expiry alerting applies only to token-bearing (provider-backed) principals. A built-in agent identity holds
no credential, so it must never create a state, a count, a badge, a preflight target or an audit row.

**Behaviour deltas:**
- The token-bearing predicate returns false for a built-in identity; the classifier returns **no state** (never
  `unknown`), and `compute_identity_state` propagates "not applicable".
- Dashboard expired/expiring counts and the itemised identity list exclude built-ins; row-level token chip, expiry
  text and re-auth action are absent for them (the detail surface reads "not applicable / never expires / no
  re-authentication").
- Preflight for a built-in-bound run resolves an **empty** target list and returns `proceed`; the Communication Hub
  gate treats the empty list as a pass, and no token-health audit row is written.
- An expired provider-backed token still blocks as before — the empty-target path does not weaken the gate.
- Refresh-token and re-auth-url calls for a built-in return a kind-specific refusal, not a provider error.

**Test files (verified present):**
- `backend/tests/services/test_token_health_service.py` — predicate/classifier, dashboard exclusion, empty targets,
  zero audit rows.
- `backend/tests/api/v1/test_token_health_api.py` — dashboard exclusion and preflight verdict contract.
- `frontend/src/__tests__/AgentIdentityViewDialog.test.tsx` — no token-health card / re-auth action for built-ins.
- Regression: `e2e/tests/token-expiry-execution-preflight.spec.ts`, `e2e/tests/token-expiry-dashboard-remediation.spec.ts`,
  `e2e/tests/token-expiry-topology-badges.spec.ts`, `e2e/tests/agent-identity-token-refresh.spec.ts`.

See [`agent-identity-test-plan.md`](agent-identity-test-plan.md) for the full identity coverage map.
