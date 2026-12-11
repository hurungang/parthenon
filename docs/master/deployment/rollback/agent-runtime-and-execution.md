# Rollback — Agent Runtime and Execution

Rollback procedures for the agent execution plane: the runtime gateway, execution guardrails, and durable conversational turns.

Part of the [capability rollback hub](../rollback-change-specific.md). Execute **Steps 1–2** of the [general rollback runbook](../rollback.md) first, and its **Steps 6–7** afterwards.

> **Boundary rule:** Agent Runtime and Communication Hub never connect to the database. Never restore a rollback by granting either service database credentials or a direct database route.

---

## Agent Runtime and Gateway

Rollback of the runtime/gateway split: the agent role, identity, and session tables, the gateway endpoints on Communication Hub, and the asynchronous session queue.

*Historical annotation: `implement-agent-runtime-with-gateway` (migration `df2225d787c5`).*

### Trigger Conditions

- Control Center health fails and cannot be restored by restart
- The asynchronous session worker stops dequeuing sessions and the session queue (`AGENT_SESSION_QUEUE_NAME`) grows unbounded
- Agent-framework dependency issues or state-machine errors prevent session execution
- The migration caused unexpected constraint violations or data loss
- The Agent Gateway on Communication Hub returns 5xx for all inbound lifecycle requests

### Steps

1. **Revert Communication Hub.** Deploy the previous image and remove `AGENT_GATEWAY_BASE_URL` and `AGENT_GATEWAY_REQUEST_TIMEOUT_SECONDS` from its environment. Completion: health passes and WebSocket messaging for existing conversations is restored.
2. **Stop the asynchronous session worker.** Remove the worker container. Completion: no worker containers are running. Sessions remaining in the queue stay queued; discard or replay them after the incident is resolved.
3. **Revert Control Center.** Deploy the previous image and remove the `AGENT_RUNTIME_*`, `AGENT_SESSION_*`, `AGENT_PERMISSION_*`, and `AGENT_GATEWAY_*` environment variables. Completion: health passes and existing endpoints respond normally.
4. **Database rollback (conditional).** Only if the migration must be reversed, downgrade one revision. **Warning — data loss:** this drops the agent role, role-SOP, role-skill, identity, and session tables and reverts the agent-type column changes; any data entered through the agent administration UI is permanently lost. Confirm with the team before executing. Completion: the previous revision is active, the agent-role table is absent, and the agent-type table has its original columns.
5. **Flush the permission cache.** Remove every key with the agent-permission cache prefix from Redis so stale entries cannot affect a redeployment attempt. Completion: no keys with that prefix remain.

---

## Execution Guardrails

Rollback of runtime execution guardrails: cycle detection, cumulative iteration limits, timeouts, delegation budgets, and token-budget fallback.

*Historical annotation: `add-agent-execution-guardrails`.*

### Trigger Conditions

- Unexpected guardrail stops on known-good workloads
- Conversational sessions hard-stop solely because the token threshold is reached
- Missing or corrupted guardrail stop metadata in status or log paths
- Missing or corrupted conversational token-usage or continuation metadata
- Cross-service contract mismatch causing execution failures

### Steps

1. **Disable the runtime guardrail enforcement flags** on Agent Runtime while keeping baseline execution available. Completion: new guardrail-triggered stops cease and baseline execution paths recover.
2. **Revert Communication Hub guardrail forwarding flags** to last known-good behaviour. Completion: session outcome routing is stable and metadata forwarding no longer regresses traffic.
3. **Revert Control Center guardrail policy and persistence toggles** to the previous stable mode. Completion: policy payloads and persistence paths match last known-good expectations.
4. **Redeploy last known-good versions in reverse rollout order:** Agent Runtime → Communication Hub → Control Center. Completion: all three are healthy and contract-compatible at prior stable versions.
5. **Stabilization validation.** Run direct and delegated smoke sessions. Guardrail stop metadata is present and parseable where expected; conversational sessions no longer hard-stop on the token threshold alone; no service acquires direct database access.

### Guardrails

- Do **not** grant direct database access to Agent Runtime or Communication Hub.
- Do **not** remove stop-outcome visibility needed for audit and triage.
- Keep the stop-reason field contract stable to prevent downstream parsing regressions.

---

## Conversational Turn Durability

Rollback of persisted conversation activity and resumable paused turns. The schema change is **additive**, so the default rollback is **code-only**.

*Historical annotation: `persistent-agent-activity-state` and `resumable-agent-turn-persistence` (migrations `7127b840ae80`, `992bbc77bf6a`).*

### Trigger Conditions

- Sustained 401/403 on the internal activity, resume, or checkpoint routes from legitimate Communication Hub traffic — check the allowlist and signed tenant headers before rolling back; that is a configuration fix, not a code rollback
- Pauses cannot be persisted at all (a pause-persistence failure in the Agent Runtime log) after the relay is confirmed healthy
- Resume claims fail across instances with no consumed checkpoint and no stale claim, blocking all approvals
- Activity-indicator regressions at scale (perpetual spinner, vanished bubble) that cannot be attributed to a single stale row

### Steps

1. **Stop new Agent Runtime first, then Communication Hub, then Control Center.** Reverse of the deploy order: the newest build writes the resume index and checkpoint payloads, so stop Agent Runtime first (no new pause writes), then Communication Hub (relay and dispatch), then Control Center (last writer of the schema). Restart through the platform management script. Completion: all services healthy at the previous image versions, with no resume relay or checkpoint write traffic.
2. **Code rollback, schema kept (preferred).** Leave both migrations applied; previous code ignores the activity, resume, and checkpoint tables and the active-resume reference. Before switching traffic back, handle in-flight paused turns — turns paused under the new build are **not resumable by the previous code**, which has no durable checkpoint path and does not consult the resume index. Either **drain** (answer or abandon every pending confirmation and wait for the terminal state, bounded by `CONVERSATION_TURN_RESUME_TTL_SECONDS`, default 24 hours), or **let the TTL expire** and accept that answers during the rollback window return the legacy timeout behaviour; re-issue the requests afterwards. Nothing is applied on a dead turn, so re-issuing is safe. Do **not** delete resume rows to "clean up" — a live record must be resolved by the reaper/Terminal Resolver, never by hand. Completion: pause and approve work on the previous build and the recorded revision is unchanged.
3. **Schema rollback (destructive, only if the schema must be removed).** **Warning — data loss:** the durable-resume downgrade drops the resume index and checkpoint payload tables and removes the activity reference; every paused turn becomes unresumable and applied-marker history is unrecoverable. Confirm AR and CH are stopped, export the resume index for audit (row counts, states, outcomes, terminal reasons, applied markers per session), accept the loss explicitly, redeploy the previous Control Center build, then downgrade the durable-resume revision. Only if the activity table must also go, downgrade again to drop the activity table and its state enum — the indicator's persisted state is then re-derived from in-memory state by the previous build, which is expected. Verify the pre-change revision is active, the tables and types are gone, and pause/approve works through the previous build's legacy in-process path.

### Guardrails

- Never downgrade while any new-build service is running.
- Never hand-delete resume index rows, applied markers, or claim fields during a rollback; expiry and the Terminal Resolver are the supported release paths.
- A checkpoint payload purge is not a rollback action — purge deletes payloads only and must leave the index row intact.
- Keep the pre-deployment PostgreSQL backup: restoring it reverts **all** data, including conversation history, not just pause state.
- Do not grant database access to Agent Runtime or Communication Hub to "work around" a rollback problem.
