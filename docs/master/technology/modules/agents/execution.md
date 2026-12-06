# Module: agents — Execution Pipeline

> Part of the [agents hub](tech-spec.md) · [technology documentation](../../README.md).

## Overview

This page covers what happens after an agent type is defined: session enqueue and dispatch, the LangChain deep-agent runtime loop, tool wrapping and MCP session context, A2A delegation, guardrails and the model-usage hierarchy, human intervention, structured (typed) outputs, the Agent Result Envelope, and the runtime monitor.

Execution happens only in Agent Runtime; Control Center owns the queue, the configuration, the guardrails, the logs and the results. Tool calls always route through Communication Hub.

Two cross-cutting invariants apply on every execution path (LLM loop, fully-scripted run, delegated step, conversational turn and failure):

- **Delegation depth is configuration-authoritative.** Each job persists its own delegation chain depth; the session agent type's **Max Delegation Depth** is the sole limit, for task and conversational agents alike. There is no fixed platform cap and no one-level task-agent rule. Every hop is checked against the configured maximum before dispatch.
- **One result envelope.** Every producer normalises its raw outcome through the shared, pure contract module into an Agent Result Envelope (status, declared result type, payload, validation status, contract metadata, error and producer metadata). Consumers render from the envelope rather than inferring a shape; failures also produce an envelope.

---

## Key Components

### Queue and sessions

| Component | Description |
|-----------|-------------|
| `AgentSessionService` | Enqueues sessions (`INSERT` with `status = queued`; delegation inherits the parent's triggering user), manages `queued → running → waiting_for_human → completed / failed / terminated`, persists results, tracks `conversation_history`, joins agent type and triggered-by names on reads, and computes the optimization gate (see [plans-optimization.md](plans-optimization.md)) |
| `SessionDispatcher` | Background worker; claims queued sessions with `SELECT … FOR UPDATE SKIP LOCKED`; dispatches to AR; manages concurrency |
| `AgentJobLaunchDialog` (UI) | Dynamic input form per `input_type`; execution-only (no optimization opt-in) |

### Runtime

| Component | Description |
|-----------|-------------|
| `AgentRuntimeExecutor` | Orchestrates execution: validates identity → role assignment, captures prompt logs before the first LLM call, builds the tool set, loads MCP session context, resolves guardrail limits and the run's starting chain depth from configuration, enforces the configured delegation maximum at every hop, emits delegation status events, builds and normalises the Agent Result Envelope, persists results |
| `TaskAgentLoop` / `ConversationalAgentLoop` | LangChain deep-agent loops (single structured/text result; multi-turn with `conversation_history`); context seeded with the configured maximum depth and the job's recorded depth |
| `LangChainToolWrapper` / `build_langchain_tools_for_ar_path` | Wraps each tool so calls route through Communication Hub, preserving mTLS and segregation; records canonical tool names and delegation targets; the delegation tool performs a pre-dispatch depth-hop guard and returns the delegated child's envelope with its declared result type |
| `LangChainSystemTools` | `save_data`, `get_data`, `get_output`, `human_intervene` and (optimization/assistant contexts) the optimization tool set; all routed to CC |
| `ExecutionLoggingCallback` | Emits structured execution-log entries (LLM start/end, tool start/end, chain events) incl. replayable tool arguments/responses with caps |
| `ControlCenterDataClient` (AR) | Fetches context/model/session state, persists status, envelope facts, outputs, logs and tool-call records |
| `CommHubToolClient` | AR → CH tool/A2A egress (signed tenant headers, identity injected per call) |

### Guardrails and model usage

| Component | Description |
|-----------|-------------|
| `GuardrailCallback` | Async callback evaluated before every LLM call (per-period limits, vendor/model disabled state); raises `GuardrailStop`; emits threshold events |
| `GuardrailStop` / `GuardrailStopReason` | Bounded stop (incl. `repeated_tool_call` for command/optimization turns) |
| Guardrail hierarchy | Vendor (`ModelConfig.is_disabled`) → per-model `ModelAvailability` (`manual` / `vendor_cascaded`) → per-period `ModelGuardrailConfiguration` (`terminate` / `observe_only`, unit `k`/`tokens`) |
| `ModelUsageGuardrailService` / `ModelAvailabilityService` | Per-guardrail CRUD and posture rollups; availability cascade and pre-execution check |
| `AgentRuntimeExecutor._preflight_availability` | Policy-block outcome when the resolved model/vendor is disabled |

### Delegation and intervention

| Component | Description |
|-----------|-------------|
| A2A delegation | Delegated runs link through `AgentJob.parent_job_id` (+ `AgentRunRelationship`); target agent types must be in the caller's delegation set. Depth is configuration-authoritative: the child inherits `parent.delegation_depth + 1` for task-agent delegations, while a conversational requester (no backing `AgentJob`) starts at depth zero. Each agent type's Max Delegation Depth bounds its own hops; there is no fixed platform cap and no one-level rule |
| Delegation depth enforcement | Two independent checks share the same configured maximum: the task-loop delegation guard blocks a hop when the next depth would exceed it, and the AR delegation tool wrapper blocks before dispatch when the current chain depth (the deeper of tree and delegation depth) plus one exceeds it. A block records `delegation_depth_blocked` (target, current, next, max), returns a blocked tool result, and neither dispatches nor advances depth |
| Delegation status events | `delegation_started`, `delegation_waiting`, `delegation_resumed`, `delegation_depth_blocked`, `delegation_timeout`, `delegation_failed`; the delegated result carries the child's declared result type |
| `human_intervene` tool | Pauses for approval/choice/text; task agents use LangGraph interrupt; conversational turns use the durable pause/resume machinery documented in [conversations](../conversations/tech-spec.md) |
| `InterveneRequestStore` | CRUD + metrics; pending lists by job/conversation; response submission creates the `intervene_response` turn; pause path stamps the tenant resume TTL |

### Structured outputs and the result envelope

| Component | Description |
|-----------|-------------|
| `AgentDataType` / `AgentOutput` | Reusable contract unit (canonical definition + guided projection) and typed execution result (`valid` / `validation_error`, raw fallback) |
| `ResultEnvelope` / `io_contract` | The single normalisation entry point and envelope model: status, declared result type (`typed` / `text`; legacy values normalised), payload, validation status, contract metadata, error, producer metadata. Pure module shared read-only with Control Center |
| `SchemaValidationService` | Validates payloads against the resolved data type for both input (pre-dispatch) and output (post-run) |
| `OutputService` | Typed persistence, filtered queries, CSV export; links `AgentJob.output_id` and records the declared result type |
| `save_data` / `get_data` / `get_output` / `query_result` | Agent-facing data and output tools |
| Contract snapshot | Resolved once at dispatch from the agent type's input/output data types (one level of child expansion) and immutable for the run; the output prompt/structured-output schema are derived from it |

### Runtime monitor

| Component | Description |
|-----------|-------------|
| `RuntimeTopologyController` | Merges live `AgentJob`, `ConversationSession` (synthetic active/sleep) and `AgentInstance` nodes; resolves provenance, tool-call routes, pending interventions and delegation edges; supports a recent-terminal window |
| `TerminationOrchestrator` | Permission-gated terminate + cascade through CC → CH → AR; records request and per-node outcomes |
| `AgentRuntimeMapCanvas` | Full-page interactive map: delegation-tree containers, hub firewall bar, orthogonal tool routes, contrast-focus isolation, stream-first feed with polling fallback |

---

## API Endpoints

### Sessions

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/api/v1/agents/sessions` | Enqueue a normal run (202 + session id) |
| `GET` | `/api/v1/agents/sessions` | List sessions (`status`, `since`, `agent_type_id`) |
| `GET` | `/api/v1/agents/sessions/{id}` | Status and timing |
| `GET` | `/api/v1/agents/sessions/{id}/result` | Result envelope (409 until completed) |
| `GET` | `/api/v1/agents/sessions/{id}/delegation/status` | Delegation status; maximum-depth field reports the session agent type's configured maximum |
| `GET` | `/api/v1/agents/sessions/{id}/execution-logs` | Captured system instruction + user prompt |
| `GET` | `/api/v1/agents/sessions/{id}/logs` | Ordered execution-log entries |
| `GET` | `/api/v1/agents/sessions/{id}/logs/stream` | Live NDJSON log stream with terminal marker |

### Intervene

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/intervene/requests` | List (status, type, agent session, pagination) |
| `GET` | `/api/v1/intervene/requests/{id}` | Detail with response |
| `POST` | `/api/v1/intervene/requests/{id}/respond` | Submit an answer |
| `POST` | `/api/v1/intervene/requests/{id}/cancel` | Cancel |
| `GET` | `/api/v1/intervene/metrics` | Pending count, average response time, resolution rate |

### Runtime, termination and model usage

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/agents/runtime/topology` | Topology projection (`recent_minutes` window) |
| `GET` | `/api/v1/agents/runtime/topology/stream` | SSE stream (`?token=`) recomputed ~2 s, hash-deduped, heartbeats |
| `POST` | `/api/v1/agents/runtime/termination` | Permission-gated terminate request |
| `GET` | `/api/v1/agents/runtime/termination/{id}/outcomes` | Cascade outcomes |
| `GET` | `/api/v1/agents/runtime/policy-events` | Policy/guardrail/termination events |
| `GET` | `/api/v1/agents/model-usage/posture` | Posture rollups |
| `GET` / `POST` | `/api/v1/agents/model-usage/limits` | List / create per-period guardrails |
| `GET` / `PUT` / `DELETE` | `/api/v1/agents/model-usage/limits/{id}` | Single guardrail CRUD |
| `POST` | `/api/v1/agents/model-availability/vendors/{id}/disabled` | Vendor toggle + cascade |
| `PUT` | `/api/v1/agents/model-availability/models/{vendor_id}/{model_name}` | Per-model availability |
| `GET` | `/api/v1/agents/model-availability` | Vendor → model → enabled state |
| `POST` | `/api/v1/agents/model-availability/preflight` | Pre-execution availability check |
| `GET` | `/api/v1/dashboard/token-health` | Identity/session token health (see [control-center security](../control-center/security-layer.md)) |

---

## Data Access Patterns

- **CC owns the queue and all persistence.** AR receives context/config identifiers over mTLS internal routes and reports statuses, envelope facts, outputs and logs back; AR never writes the database.
- **Tool calls always traverse CH.** AR holds no tokens; CH resolves/injects identity per call from CC's authorisation.
- **Execution logs are append-only and replayable.** LLM tool calls record structured arguments and responses (10,000 / 50,000-char caps, truncation flags); sandbox tool calls record the full response. This is the replay source for optimization (see [sandboxed-scripting](../sandboxed-scripting/tech-spec.md)).
- **Execution-log queries stay single-session.** The parent log holds its own execution plus direct delegation lifecycle events; a child's onward delegation is reached by drilling into the child log. There is no recursive or descendant aggregation.
- **Delegation depth is persisted per job and read by CC** for the delegation-status API and the internal session payload. AR resolves its starting depth from the job's recorded value (legacy input key as fallback) and never derives it from the request payload at read time.
- **Typed output is validated then persisted** in one completion flow; a validation error keeps the raw output. A completed or failed run always yields one envelope.
- **Prompt capture precedes the first LLM call** so the full system instruction and user prompt exist for audit even if the run fails.
- **Termination is a distinct state** (`terminated`), never conflated with `failed`; late updates from the terminated run are rejected.

---

## Code Reference Map

### Models and schemas

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `AgentJob` / `AgentJobStatus` | model / enum | Async session (`queued`, `running`, `waiting_for_human`, `completed`, `failed`, `terminated`), `conversation_history`, `output_id`, `parent_job_id`, recorded `delegation_depth`, `result_type`, `result_validation_status` | `backend/app/db/models/agents.py` |
| `AgentResultValidationStatus` | enum | Persisted contract verdict vocabulary (`not_applicable`, `valid`, `validation_error`) | `backend/app/db/models/agents.py` |
| `AgentPromptLog` | model | Prompt capture before the first LLM call (table `execution_logs`) | `backend/app/db/models/agents.py` |
| `ExecutionLogEntry` / `ExecutionEventCategory` | model / enum | Structured execution-log entries and categories (guardrail/model/vendor events) | `backend/app/db/models/session_logs.py` |
| `RuntimeToolCall` / `RuntimeToolCallSessionKind` / `RuntimeToolCallRouteType` / `RuntimeToolCallStatus` | model / enums | Tool-call audit (polymorphic session id, route type, ledger pointer) | `backend/app/db/models/tool_calls.py` |
| `AgentData` | model | Intermediate named saves (`data_name`, `data_value`, `data_type`) | `backend/app/db/models/agent_data.py` |
| `AgentDataType` / `AgentOutput` / `AgentOutputValidationStatus` | models / enum | Data type registry and typed outputs | `backend/app/db/models/agent_data_type.py`, `backend/app/db/models/agent_output.py` |
| `InterveneRequest` / `InterveneRequestStatus` / `InterventionType` / `InterveneResponse` | models / enums | Job- and conversation-scoped interventions | `backend/app/db/models/intervene.py` |
| `AgentRunRelationship` | model | Parent-child runtime relationship for topology | `backend/app/db/models/agent_run_relationship.py` |
| `TerminationRequest` / `TerminationCascadeOutcome` | models | Termination request and per-node cascade result | `backend/app/db/models/termination_request.py`, `termination_cascade_outcome.py` |
| `ModelUsagePosture` / `ModelGuardrailEvaluation` / `GuardrailThresholdEvent` | models | Posture snapshots, per-run evaluations, threshold alerts | `backend/app/db/models/model_usage_posture.py`, `model_guardrail_evaluation.py`, `guardrail_threshold_event.py` |
| `SopRecursionValidationCheck` / `SopRecursionValidationFinding` | models | Recursion-risk validation audit | `backend/app/db/models/sop_recursion_validation_check.py`, `sop_recursion_validation_finding.py` |
| `AgentJobCreate` / `AgentJobStatusRead` / `AgentJobRead` | schemas | Session create/status/full read contracts; reads carry the declared result type and result validation status (transient for legacy rows) | `backend/app/schemas/agents.py` |
| `DelegationStatusResponse` | schema | Delegation status payload; maximum-depth field carries the configured value, shape unchanged | `backend/app/api/v1/agents.py` |
| `ExecutionLogRead` / `ExecutionLogEntryRead` | schemas | Prompt-log and entry contracts | `backend/app/schemas/agents.py` |
| `InterveneRequestCreate` / `InterveneRequestRead` / `InterveneResponseSubmit` / `InterveneResponseRead` / `InterveneMetrics` | schemas | Intervention contracts | `backend/app/schemas/intervene.py` |

### Services and runtime

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `AgentSessionService` | class | Session lifecycle, result persistence, gate computation; enqueue derives the child's recorded delegation depth from the parent job and `get_session` eager-loads the agent type for delegation status | `backend/app/services/agents/session_service.py` |
| `AgentSessionService.enqueue` | method | Creates a job and persists `delegation_depth = parent.delegation_depth + 1` (0 when no parent job is linked) | `backend/app/services/agents/session_service.py` |
| `AgentSessionService.get_session` | method | Loads a job with its agent type eagerly for the delegation-status handler | `backend/app/services/agents/session_service.py` |
| `SessionDispatcher` | class | Queue claim and dispatch | `backend/app/services/agents/session_dispatcher.py` |
| `AgentRuntimeExecutor` | class | Execution orchestration (LangChain loop, tools, delegation, envelope production, results) | `backend/app/services/agents/runtime_executor.py` |
| `AgentRuntimeExecutor.run` / `_run_task_loop_ar` / `_run_task_loop` | methods | Entry point and loops; every path returns a raw outcome to the shared normaliser and drives typed persistence | `backend/app/services/agents/runtime_executor.py` |
| `_resolve_starting_delegation_depth` | function | Resolves a run's starting chain depth: recorded job depth first, legacy input-data key fallback | `backend/app/services/agents/runtime_executor.py` |
| `_build_guardrail_state` / `_build_agent_type_guardrail_state` | methods | Resolve guardrail limits and starting depth from configuration/profile; no input-type override or constant | `backend/app/services/agents/runtime_executor.py` |
| `_check_runtime_limits_or_raise` | method | Hard limit enforcement; compares the configured maximum with the deepest known chain depth | `backend/app/services/agents/runtime_executor.py` |
| `_act` | method | Tool dispatch phase, including the delegation depth guard and blocked result | `backend/app/services/agents/runtime_executor.py` |
| `_extract_agent_delegation_target` | function | Identifies delegation targets from canonical and legacy tool-name prefixes | `backend/app/services/agents/runtime_executor.py` |
| `_make_delegation_tool` / `_guardrail_depth` | functions | AR delegation tool builder and the pre-dispatch depth-hop guard (records `delegation_depth_blocked`, returns a blocked result before any A2A dispatch) | `backend/app/services/agents/langchain_tool_wrapper.py` |
| `RuntimeGuardrailState` / `PLATFORM_DEFAULT_MAX_DELEGATION_DEPTH` | dataclass / constant | Carries iteration, depth, step, timeout and token limits/counters; platform default (3) applies only when a configured depth is absent and is never a cap | `backend/app/services/agents/guardrails.py` |
| `_conversation_turn_envelope` / `_log_conversation_turn_envelope` | functions | Build a conversational envelope (declared type text, no contract, producer path conversational) and record it in logs/diagnostics only | `backend/app/services/agents/runtime_executor.py` |
| `_run_conversation_turn` / `execute_conversation_turn` | methods | Conversational execution; envelope recorded internally, chat surface/durability unchanged | `backend/app/services/agents/runtime_executor.py` |
| `_extract_structured_output` / `_raw_output_for_failed_validation` | functions | Structured-output extraction and raw fallback feeding the normaliser | `backend/app/services/agents/runtime_executor.py` |
| `_format_user_prompt` | method | Prompt composition; output instruction derived from the resolved contract | `backend/app/services/agents/runtime_executor.py` |
| `_preflight_model_availability` | method | Model/vendor policy pre-check | `backend/app/services/agents/runtime_executor.py` |
| `_get_agent_identity_jwt` / `_load_role_mcp_session_map` | functions | Passthrough identity resolution and MCP session map | `backend/app/services/agents/runtime_executor.py` |
| `_record_tool_call_safely` / `_build_tool_call_recorder` | methods | Best-effort tool-call recording hooks | `backend/app/services/agents/runtime_executor.py` |
| `build_conversation_guardrail_usage` | function | Conversation-kind guardrail usage payload | `backend/app/services/agents/runtime_executor.py` |
| `TaskAgentLoop` / `ConversationalAgentLoop` | classes | LangChain deep-agent loops | `backend/app/services/agents/agent_loop.py` |
| `LangChainToolWrapper` / `build_langchain_tools_from_definitions` / `build_langchain_tools_for_ar_path` | class / functions | Tool wrapping and AR tool-set assembly | `backend/app/services/agents/langchain_tool_wrapper.py` |
| `LangChainSaveDataTool` / `LangChainGetDataTool` / `LangChainGetOutputTool` / `LangChainHumanInterveneTool` | classes | LangChain system tools routed through CH | `backend/app/services/agents/langchain_system_tools.py` |
| `ExecutionLoggingCallback` | class | Structured log emission incl. replayable tool evidence | `backend/app/services/agents/execution_logging_callback.py` |
| `GuardrailCallback` / `GuardrailStop` | class / exception | Pre-call guardrail evaluation and bounded stop; `_check_delegation_depth` compares the configured maximum with the deepest known chain depth | `backend/app/services/agents/guardrail_callback.py`, `backend/app/services/agents/guardrails.py` |
| `InterveneRequestStore` | service | Intervention persistence, pending lists, response submission, resume TTL stamping | `backend/app/services/agents/intervene_service.py` |
| `AgentDataService` | class | Named data save/query (at least one filter required) | `backend/app/services/agent_data/service.py` |
| `OutputService` | class | Typed output persistence/query/export; `query_output_history` | `backend/app/services/outputs/service.py` |
| `DataTypeService` / `DataTypeNotFoundError` / `DataTypeConflictError` / `DataTypeDuplicateError` | service / exceptions | Data type CRUD with reference protection | `backend/app/services/data_types/service.py` |
| `SchemaValidationService` | class | Payload validation against the data type | `backend/app/services/validation/schema_validation_service.py` |
| `RuntimeTopologyController` / `_resolve_mcp_slug` | service / function | Topology projection and slug resolution | `backend/app/services/control_center/runtime_topology_controller.py` |
| `TerminationOrchestrator` / `RecursionValidationService` / `ModelAvailabilityService` / `ModelUsageGuardrailService` | services | Termination cascade, recursion validation, availability and guardrail management | `backend/app/services/control_center/` |

### API and internal routes

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `AgentJobRouter` | router | `/agents/sessions` surface | `backend/app/api/v1/agents.py` |
| `get_delegation_status` | endpoint | `GET /agents/sessions/{id}/delegation/status`; reports the session agent type's configured maximum depth (platform default only when the agent type is unavailable) | `backend/app/api/v1/agents.py` |
| `get_session_execution_logs` / `stream_session_execution_logs` / `get_session_prompt_logs` | endpoints | Log pull, live stream, prompt logs; single-session queries only | `backend/app/api/v1/agents.py` |
| `SessionResponse` / `get_session` (internal) | schema / endpoint | Internal session payload; carries the persisted `delegation_depth` and envelope facts for A2A/runtime consumers | `backend/app/api/v1/internal/session_data.py` |
| `prepare_a2a_request` | endpoint | Resolves the parent job link (only when the requester is an existing `AgentJob`) and validates delegated input against the child's input contract before preparing the run | `backend/app/api/v1/internal/session_data.py` |
| `get_runtime_topology` / `stream_runtime_topology` | endpoints | Topology projection and SSE stream | `backend/app/api/v1/agents.py` |
| `request_runtime_termination` / `get_runtime_termination_outcomes` / `list_runtime_policy_events` | endpoints | Termination and policy events | `backend/app/api/v1/agents.py` |
| `get_model_usage_posture` / `list_model_usage_limits` / `create_model_usage_limit` / `get_model_usage_limit` / `update_model_usage_limit` / `delete_model_usage_limit` | endpoints | Per-period guardrail CRUD and posture | `backend/app/api/v1/agents.py` |
| `set_vendor_disabled` / `set_model_availability` / `list_model_availability` / `preflight_availability` | endpoints | Availability hierarchy and preflight | `backend/app/api/v1/agents.py` |
| `InterveneRouter` | router | `/intervene/*` surface | `backend/app/api/v1/intervene.py` |
| `human_intervene_tool` | endpoint | Creates the intervention (conversation-scoped requests carry a nullable job id) | `backend/app/api/v1/internal/system_tools.py` |
| `save_data_tool` / `get_data_tool` / `get_output_tool` / `query_result_tool` | endpoints | Agent data/output tools | `backend/app/api/v1/internal/system_tools.py` |
| `InternalOutputsRouter` | router | Output validation/persistence/query | `backend/app/api/v1/internal/outputs.py` |
| `DataTypeRouter` / `OutputRouter` | routers | Public data type and output APIs | `backend/app/api/v1/data_types.py`, `backend/app/api/v1/agent_outputs.py` |
| `record_tool_calls` | endpoint | Tool-call batch ingestion | `backend/app/api/v1/internal/session_data.py` |
| `forward_terminate_session` | endpoint | CH terminate forwarder (30 s read timeout, 3 attempts) | `backend/app/communication_hub/api/internal/agent_terminate.py` |
| `terminate_session` | endpoint | AR terminate + delegation cascade | `backend/app/agent_runtime/api/terminate.py` |
| `_AGENT_RUNTIME_RELAY_PATH_PREFIXES` | constant | Control-plane relay prefixes that include the terminate path | `backend/app/communication_hub/middleware/control_plane.py` |

### Frontend

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `AgentJobPage` | component | Session page (status polling / chat / result / logs) | `frontend/src/pages/agents/AgentJobPage.tsx` |
| `AgentInstanceDashboardPage` / `AgentExecutionsDialog` / `AgentExecutionDetailsDialog` | components | Execution list and detail dialogs | `frontend/src/pages/agents/AgentInstanceDashboardPage.tsx`, `frontend/src/components/agents/AgentExecutionsDialog.tsx`, `AgentExecutionDetailsDialog.tsx` |
| `RuntimeControlDashboardPage` / `AgentRuntimeMapCanvas` / `AgentDetailBubble` / `TriggerDetailBubble` / `runtimeNodeMeta` / `NodeTerminationDialog` | components / module | Runtime monitor map, bubbles, termination | `frontend/src/pages/agents/RuntimeControlDashboardPage.tsx`, `frontend/src/components/agents/AgentRuntimeMapCanvas.tsx`, `AgentDetailBubble.tsx`, `TriggerDetailBubble.tsx`, `runtimeNodeMeta.ts`, `NodeTerminationDialog.tsx` |
| `RuntimeTopologyPanel` | component | Legacy flat runtime tree (retained, not rendered) | `frontend/src/components/agents/RuntimeTopologyPanel.tsx` |
| `useRuntimeTopology` / `isNodeVisibleByDefault` / `useNodeTermination` / `getPendingInterventionForNode` | hooks / functions | Stream-first feed, visibility, termination, pending intervention | `frontend/src/hooks/useRuntimeTopology.ts`, `useNodeTermination.ts`, `frontend/src/api/interveneApi.ts` |
| `useModelUsagePosture` / `useModelUsageLimits` / `useAvailableModels` / `useCreateModelUsageLimit` / `useUpdateModelUsageLimit` / `useDeleteModelUsageLimit` / `useModelAvailability` / `useSetVendorDisabled` / `useSetModelDisabled` / `usePreflightAvailability` | hooks | Guardrail/availability server state | `frontend/src/hooks/useModelUsagePosture.ts`, `useAvailableModels.ts`, `useModelUsageGuardrailMutations.ts`, `useModelAvailability.ts`, `usePreflightAvailability.ts` |
| `useEndConversationSession` | hook | End a sleep conversation session | `frontend/src/hooks/useConversationSessions.ts` |
| `LogViewer` / `LogSummaryPanel` / `WorkingStepsPanel` / `RawLogToggle` / `presentLog` | components / service | Execution log presentation; the delegation card's direct-child peek uses the pure `delegationPeek` helpers so a child's onward delegation never appears in the parent's peek | `frontend/src/components/executions/`, `frontend/src/services/LogPresenter.ts` |
| `isDirectChildPeekEntry` / `filterDirectChildPeekEntries` / `isDelegationToolEntry` / `isDelegationToolName` / `DIRECT_CHILD_PEEK_EVENT_TYPES` / `DELEGATION_LIFECYCLE_EVENT_TYPES` | functions / constants | Pure direct-child peek filter: allow-listed event types minus delegation lifecycle events and delegation tool call/response entries; drill-in view is unaffected | `frontend/src/services/delegationPeek.ts` |
| `OutputTypeResultTab` / `extractResultText` / `normalizeRawOutput` | component / functions | Envelope-driven result rendering with declared result type and raw fallback | `frontend/src/components/executions/OutputTypeResultTab.tsx` |
| `useExecutionLogs` / `useSessionExecutionLogStream` | hooks | Log pull and live stream | `frontend/src/hooks/useExecutionLogs.ts`, `useSessionExecutionLogStream.ts` |
| `IntervenePage` / `InterveneRequestList` / `InterveneResponseDialog` / `useInterveneRequests` / `interveneApi` | page / components / hook / module | Dashboard intervention surfaces | `frontend/src/pages/agents/IntervenePage.tsx`, `frontend/src/components/agents/InterveneRequestList.tsx`, `InterveneResponseDialog.tsx`, `frontend/src/hooks/useInterveneRequests.ts`, `frontend/src/api/interveneApi.ts` |
| `RuntimeTopologyNode` / `RuntimeTopologyEdge` / `RuntimeTopologyProjection` / `ToolCallRoute` / `AvailableModel` / `ModelAvailability` / `ModelUsagePosture` | types | Runtime/model-usage frontend contracts | `frontend/src/types/index.ts` |

### Tests

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `test_agent_runtime_executor` | test module | Executor unit tests (incl. passthrough identity, guardrail state and agent-type-config depth resolution) | `backend/tests/unit/test_agent_runtime_executor.py` |
| `test_delegation_depth_guard` / `test_guardrail_callback` | test modules | Depth state resolution, blocked-hop behaviour and callback semantics | `backend/tests/unit/test_delegation_depth_guard.py`, `backend/tests/unit/test_guardrail_callback.py` |
| `test_delegation_depth_status_api` / `test_agent_type_rest_create_guardrails` | test modules | Internal session depth, configured-maximum status, direct-child intervention scope; REST create persists submitted guardrails and update accepts large depths/rejects negative | `backend/tests/unit/test_delegation_depth_status_api.py`, `backend/tests/integration/test_agent_type_rest_create_guardrails.py` |
| `test_runtime_output_envelope` / `test_failed_run_envelope` / `test_conversation_turn_envelope` | test modules | One envelope shape per result type and producer path, typed persistence, failures and conversational turns internal-only | `backend/tests/agent_runtime/test_runtime_output_envelope.py`, `test_failed_run_envelope.py`, `test_conversation_turn_envelope.py` |
| `test_delegation_envelope_contract` / `test_session_envelope_persistence` / `test_result_envelope_read_paths` | test modules | Delegated envelopes, session envelope persistence, and envelope-backed read paths | `backend/tests/agent_runtime/test_delegation_envelope_contract.py`, `backend/tests/api/v1/internal/test_session_envelope_persistence.py`, `test_result_envelope_read_paths.py` |
| `test_intervene_service` / `test_intervene_api` | test suites | Intervention CRUD, transitions, metrics, API lifecycle | `backend/tests/services/test_intervene_service.py`, `backend/tests/api/v1/test_intervene.py` |
| `test_agent_data_service` / `test_agent_save_data_tools` / `test_system_tool_endpoints` | tests | Data save/query services, LangChain tools, internal endpoints | `backend/tests/unit/test_agent_data_service.py`, `backend/tests/unit/test_agent_save_data_tools.py`, `backend/tests/integration/test_system_tool_endpoints.py` |
| `test_data_types_api.py` / `test_output_validation.py` / `test_agent_outputs_api.py` / `test_query_result_tool.py` | tests | Data type CRUD, validation, typed outputs, query tool | `backend/tests/` |
| `test_runtime_topology_controller` / `test_termination_orchestrator` / `test_agent_runtime_client_terminate` / `test_session_status_update_guards` | tests | Topology, cascade, CH-routed terminate, late-update guards | `backend/tests/unit/services/test_runtime_topology_controller.py`, `backend/tests/services/test_termination_orchestrator.py`, `test_agent_runtime_client_terminate.py`, `backend/tests/api/v1/internal/test_session_status_update_guards.py` |
| `test_agent_runtime_controls_api` / `test_model_usage_guardrails_api` / `test_model_availability_api` | tests | Recursion/termination API, guardrail CRUD, availability endpoints | `backend/tests/api/v1/` |
| `RuntimeControlDashboardPage.test` / `AgentRuntimeMapCanvas.test` / `AgentDetailBubble.test` / `TriggerDetailBubble.test` / `RuntimeTopologyPanel.test` / `LogPresenter.test` / `LogSummaryPanel.test` | frontend tests | Monitor, canvas, bubbles, log presentation | `frontend/src/__tests__/` |
| `runtime-control-dashboard.spec.ts` / `agent-save-data-get-tools.spec.ts` / `agent-outputs-query.spec.ts` | E2E tests | Monitor/terminate, data tools, output queries | `e2e/tests/` |
| `delegation-depth-scoping.spec.ts` / `delegation-depth-scoping.real-backend.spec.ts` | E2E tests | Depth above the former 32 ceiling from both configuration inputs, parent log/peek scoping with drill-in, configured-vs-former-default status, and REST persistence of large/negative depth | `e2e/tests/delegation-depth-scoping.spec.ts`, `delegation-depth-scoping.real-backend.spec.ts` |
