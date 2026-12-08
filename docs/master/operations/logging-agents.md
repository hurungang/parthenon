# Logging — Agent Runtime and Guardrail Events

Agent execution logging: session lifecycle, permission evaluation, OAuth identity validation, and the guardrail event taxonomy with its required fields.

Hub: [logging.md](logging.md) · Operations index: [README.md](README.md)

## Agent Runtime Log Events

### Log Sources

| Component | Log Source | Access |
|-----------|-----------|--------|
| `SessionDispatcher` | `control-center` container stdout | `docker compose logs control-center` or Loki: `{service="control-center"} \|= "session_dispatcher"` |
| `AgentRuntimeExecutor` | `control-center` container stdout | `docker compose logs control-center` or Loki: `{service="control-center"} \|= "runtime_executor"` |
| `AgentPermissionManager` | `control-center` container stdout | Loki: `{service="control-center"} \|= "permission_manager"` |
| `AgentSessionService` | `control-center` container stdout | Loki: `{service="control-center"} \|= "agent_session_service"` |
| `LifecycleHandler` (Gateway) | `control-center` container stdout | Loki: `{service="control-center"} \|= "lifecycle_handler"` |

### Agent Session Lifecycle Events

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `session.enqueued` | INFO | `session_id`, `agent_type_id`, `triggered_by` | Session inserted with `status=queued` |
| `session.dispatched` | INFO | `session_id`, `agent_type_id`, `role_id` | `SessionDispatcher` picks up and hands to `AgentRuntimeExecutor` |
| `session.running` | INFO | `session_id`, `started_at` | Session status updated to `running` |
| `session.completed` | INFO | `session_id`, `duration_ms`, `output_size_bytes` | Session reached `completed` state |
| `session.failed` | ERROR | `session_id`, `error`, `duration_ms` | Session reached `failed` state; `error` contains the exception summary |
| `session.timeout` | WARN | `session_id`, `timeout_s`, `elapsed_ms` | Session exceeded the configured execution timeout |
| `langgraph.node_transition` | DEBUG | `session_id`, `from_node`, `to_node`, `state_snapshot` | LangGraph state machine transitions between nodes |

### Permission Evaluation Events

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `permission.cache_hit` | DEBUG | `role_id`, `tool_count` | Permission resolved from LRU cache |
| `permission.cache_miss` | DEBUG | `role_id` | Cache miss; DB query initiated |
| `permission.resolved` | INFO | `role_id`, `tool_count`, `duration_ms` | Full permission graph resolved from DB |
| `permission.denied` | WARN | `job_id`, `role_id`, `tool_id` | Agent attempted to call a tool not in its allowed set |
| `permission.cache_invalidated` | INFO | `role_id` | Role was updated or deleted; cache entry evicted |

### OAuth Identity Validation Events

| Event | Level | Key Fields | When Logged |
|-------|-------|-----------|-------------|
| `identity.token_acquired` | DEBUG | `identity_id`, `identity_type` | Agent client credentials successfully exchanged for access token |
| `identity.token_refresh_failed` | ERROR | `identity_id`, `oidc_error` | Token refresh failed; OIDC provider error detail included |
| `identity.token_expired` | WARN | `identity_id`, `job_id` | Token discovered expired mid-execution |

Built-in agent identities never emit the three `identity.token_*` events: they hold no token, no refresh token and no expiry, so absence of these lines for a built-in identity is correct.

### Agent Identity Lifecycle and Refusal Log Lines

Identity lifecycle changes are ordinary Control Center **application log lines**, not structured events, and are not written to the tenant audit table — the identity row (with `identity_kind`) is the durable record. The one audit exception is quota exhaustion (see [logging-security.md](logging-security.md) under Quota Exhaustion Audit Event).

| Message fragment (as emitted) | Level | Fields that matter | When |
|---|---|---|---|
| `Created built-in AgentIdentity <id> (<name>)` | INFO | identity id, name | Built-in creation — no provider call, token, or expiry; the "built-in" wording is the only kind marker on the line |
| `Created AgentIdentity <id> (<name>)` | INFO | identity id, name | Provider-backed creation (unchanged) |
| `Updated AgentIdentity <id>` | INFO | identity id | Kind-aware name/status update |
| `Retired AgentIdentity <id> (status=deprovisioned)` | INFO | identity id, `status=deprovisioned` | Idempotent retire; roles, agent-type references and history kept, quota slot retained |
| `Deleted AgentIdentity <id> (name: <name>)` | INFO | identity id, name | Delete; quota slot released, name reusable |
| `Delete blocked: …` (service) / `Cannot delete agent identity <id>: …` (route) | ERROR | identity id, referencing agent-type id(s) and name(s) | Delete refused while an agent type still references the identity |
| `Token refresh refused (kind): …` | INFO | refusal reason | Refresh-token route called for a built-in identity (HTTP 400) |
| `Quota exhausted: tenant=<id> type=builtin_agent_identities used=<n> limit=<n>` | WARNING | tenant, quota type, used, limit | Built-in creation refused; the HTTP 403 carries the structured payload and the `quota_exhausted` audit row |
| `Quota gate refused <METHOD> <path>: {…}` | WARNING | method, path, structured payload | Same refusal at the HTTP boundary |

Reading rules:

- Retire/delete/update lines do **not** carry an `identity_kind` field. Use the `Created built-in AgentIdentity …` line or the row's `identity_kind` column; do not infer the kind from empty token columns.
- A save-time binding refusal logs nothing. `credential_requirement_failed` and `identity_deprovisioned` are returned in the 422 response body (naming the server, requirement, affected tools, and remedy route) and rendered in the agent-type save banner; there is no matching log event.
- A refused save writes no agent-type row. Absence of a new/updated agent type is the expected outcome, not a failed write.
- **Wording rule:** a save-time or token-operation refusal must be logged as a configuration/policy refusal — never phrased `auth_failed`, `token_expired`, `401`, `reauth_required`, or `credential_invalid`. Those phrasings imply a runtime authentication failure and send operators into the token-refresh runbooks for expected product behaviour.
- A built-in identity's execution log is indistinguishable in detail from a provider-backed run: the run is attributed to the session's identity id, which resolves to either kind with the same detail. No credentials are involved on the built-in path, so there is no new sensitive-data field to redact.

---

## Agent Execution Guardrail Events

| Event | Level | Description |
|-------|-------|-------------|
| `guardrail.precheck.allowed` | INFO | Pre-execution guardrail checks passed |
| `guardrail.precheck.blocked_cycle` | WARN | Recursive delegation cycle detected and blocked before execution |
| `guardrail.runtime.iteration_limit_exceeded` | WARN | Cumulative iteration ceiling reached |
| `guardrail.runtime.timeout_exceeded` | WARN | Per-agent wall-clock timeout reached |
| `guardrail.runtime.delegation_depth_exceeded` | WARN | Delegation depth limit reached; `threshold_value` is the session agent type's configured Max Delegation Depth, not a platform constant |
| `guardrail.runtime.delegated_steps_exceeded` | WARN | Delegated-step budget reached |
| `guardrail.runtime.token_budget_exceeded_non_conversational` | WARN | Non-conversational or automated execution exceeded hard token budget |
| `guardrail.runtime.conversational_token_threshold_observed` | INFO | Conversational token threshold reached, continuation still allowed |
| `guardrail.runtime.conversational_token_usage_snapshot` | INFO | Conversational current-session token usage snapshot emitted |
| `guardrail.runtime.token_fallback_applied` | INFO | Fallback mode activated where strict token enforcement is unavailable |
| `guardrail.session.terminal` | INFO | Session ended by guardrail with canonical stop reason |

### Guardrail Reason Taxonomy (Canonical)

Use a stable `guardrail_reason` value set for metrics and logs:

- `cycle_blocked`
- `iteration_limit_exceeded`
- `timeout_exceeded`
- `delegation_depth_exceeded`
- `delegated_steps_exceeded`
- `token_budget_exceeded_non_conversational`
- `conversational_token_threshold_observed`
- `token_fallback_applied`

### Required Fields for Guardrail Events

All guardrail events must include the following fields.

| Field | Requirement |
|-------|-------------|
| `timestamp` | ISO 8601 UTC with millisecond precision |
| `service_name` | Emitting service identifier |
| `trace_id` | Correlates to distributed trace |
| `span_id` | Correlates to specific trace span |
| `session_id` | Agent session identifier |
| `agent_type_id` | Agent type associated with the guardrail decision |
| `guardrail_reason` | Canonical reason from the taxonomy above |
| `execution_mode` | Mode used for policy resolution |
| `current_value` | Observed value at decision time |
| `threshold_value` | Policy threshold value used in the decision |
| `policy_snapshot_id` | Policy/version snapshot used to evaluate the guardrail |

Conditional fields:
- `token_usage_current_session` and `continuation_allowed` for conversational token events.
- `fallback_mode` for fallback events.
- `delegation_chain_depth` for delegation-depth and delegated-step events; use it to locate a stop within a chain.

### Delegation depth logging and log scoping

- The delegation-depth guardrail reports the agent type's configured maximum as its threshold, not a fixed platform value; a `delegation_depth_blocked` lifecycle event names the target, current depth, next depth and configured maximum.
- A depth block is recorded in the **blocking agent's own session log** (and returned as a blocked tool outcome). The parent log does not contain the grandchild's entries; follow a chain one hop at a time by drilling into the delegated agent's log.
- The canonical reason taxonomy is unchanged, and depth blocks remain distinguishable from functional failures. Cycle detection, delegated-step budgets, iteration ceilings, timeouts and token budgets are independent of depth and unaffected.

### Sensitive Data Exclusions for Guardrail Events

- Never log identity tokens, refresh tokens, JWT payload bodies, API keys, decrypted secrets, or credential material.
- Never log full prompt or tool payload contents in guardrail events.
- Log operational identifiers and counters only; keep guardrail analytics fields stable and non-secret.
