# Module: agents — Tech Spec

> Part of the [technology documentation](../../README.md).

## Overview

The agents module is the central execution layer for AI agents: agent type definitions, the role-governed permission model, first-class OIDC and built-in agent identities, model configuration and binding, the asynchronous session queue and LangChain deep-agent executor, structured outputs, the seeded Control Center Assistant, and the plan/optimization lifecycle. Detail lives on the four sibling pages below.

**Permission vs visibility.** A role controls permission; an agent type controls visibility — the callable set is the role's permissions intersected with what the agent type's own bindings expose.

**Execution.** A session (`AgentJob`) is enqueued, dispatched and executed by the LangChain deep-agent loop; every path normalises into one Agent Result Envelope, and delegation depth is configuration-authoritative on the agent type. Identities are OIDC principals (plus provider-free built-in identities), and plan authoring uses the tenant's authoring model — never the agent's runtime model.

**Admin surface.** The Agent Management Panel (`/agents/panel`) is the single editing surface for agent composition.

**Dependency**: `langchain` and `langchain-community`.

---

## Where the detail lives

| Page | Covers |
|------|--------|
| [core.md](core.md) | Roles, identities, agent types, bindings, permission/visibility, models, CRUD pages, panel & topology |
| [execution.md](execution.md) | Queue & dispatcher, runtime executor, guardrails, structured output, delegation, runtime monitor |
| [assistant.md](assistant.md) | Control Center Assistant: `cc____` toolset, payload validator, knowledge, inherent skills, confirm-before-write |
| [plans-optimization.md](plans-optimization.md) | Authoring model, plan generation, Optimize gate, verification, optimized-plan lifecycle, live-test approval |

Related modules: [conversations](../conversations/tech-spec.md) (session/turn substrate), [sandboxed-scripting](../sandboxed-scripting/tech-spec.md) (sandbox, registry, replay), [control-center](../control-center/tech-spec.md) (internal data plane), [identity](../identity/tech-spec.md) (RBAC primitives), [data-types](../data-types/tech-spec.md) (registry UI/API).

---

## Component summary

| Area | Responsibility | Page |
|------|----------------|------|
| Roles & identities | Role grants and identity lifecycle | [core.md](core.md) |
| Agent types | Properties, contracts, guardrails, model id | [core.md](core.md) |
| Permission & visibility | Role permission ∩ type visibility | [core.md](core.md) |
| Models | Provider catalogue and model selections | [core.md](core.md) |
| Sessions | Enqueue, dispatch, results, execution logs | [execution.md](execution.md) |
| Runtime | Loops, tool wrappers, delegation, envelopes | [execution.md](execution.md) |
| Structured output | Data-type validation and typed outputs | [execution.md](execution.md) |
| Assistant | Seeder, management tools, knowledge, HITL | [assistant.md](assistant.md) |
| Plans & optimization | Plan authoring through live-test approval | [plans-optimization.md](plans-optimization.md) |

---

## API route map

| Group | Routes | Page |
|-------|--------|------|
| Roles | `/agents/roles`, `/agents/roles/{id}/{mcp-tools,mcp-sessions,identities,available-mcp-sessions}` | core |
| Identities | `/agents/identities`, `.../roles`, `.../refresh-token`, `.../reauth-url`, `/agents/oauth/callback` | core |
| Types | `/agents/types`, `/agents/types/{id}`, `.../instances`, `/agents/instances/{id}` | core |
| Models | `/agents/model-configs` (+ `/models`), `.../workflow-generation`, `.../assistant-model`, `.../optimizer-model` | core / assistant / plans |
| Sessions | `POST/GET /agents/sessions`, `.../{id}/{result,delegation/status,execution-logs,logs,logs/stream}`, `POST /agents/sessions/optimize` | execution / plans |
| Plans | `/agents/types/{id}/regenerate-plan`, `.../optimization-gate`, `.../optimized-plan`, `.../optimize-plan/feedback`, `.../optimized-plan/retire` | plans |
| Runtime | `/agents/runtime/topology`, `.../topology/stream`, `.../termination`, model-usage/availability endpoints | execution |
| Intervene | `/intervene/requests`, `.../{id}/{respond,cancel}`, `/intervene/metrics` | execution |

All public routes are JWT-authenticated, tenant-scoped, and guarded by `agent::*` resource permissions.

---

## Code Reference Map — cross-cutting

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `parse_tool_name` / `build_tool_name` | functions | Canonical `server____tool` parse/build (reserved `system`, `decision`, `cc`) | `backend/app/services/agents/tool_naming.py` |
| `is_system_tool` / `is_cc_tool` / `RESERVED_SERVER_NAMES` | functions / constants | Namespace predicates and reserved slugs | `backend/app/services/agents/tool_naming.py` |
| `SYSTEM_TOOL_NAMES` / `SYSTEM_TOOL_DISPLAY_NAMES` | constants | Canonical bare system tool names and canonical display names | `backend/app/services/system_tools.py` |
| `SystemTool` | class | Descriptor: name, description, OpenAI schema, category, server slug, canonical name, CC endpoint path, `mcp_hub_id`, parity pair | `backend/app/services/agents/system_tool_registry.py` |
| `SystemToolRegistry` | class | Single source of truth for schemas, endpoint map, parity map, seeded UUIDs, inherent/management sets | `backend/app/services/agents/system_tool_registry.py` |
| `SystemToolRegistry.get_all_schemas` / `get_cc_endpoint_map` / `get_parity_map` | methods | Consumer-facing catalog, routing map and permission parity map | `backend/app/services/agents/system_tool_registry.py` |
| `_next_management_uuid` | function | Sequential UUID allocator for management tools (deployed ids never change) | `backend/app/services/agents/system_tool_registry.py` |
| `app.state.session_tasks` / `app.state.conversation_tasks` | in-flight registries | AR task registries used by termination | `backend/app/agent_runtime/api/execute.py`, `backend/app/agent_runtime/api/conversation.py` |
| `agent_plans` migration | migration | Creates `agent_plans` (unique per agent type, CASCADE) | `backend/alembic/versions/fcbe5b250e08_add_agent_plans.py` |
| `optimized_plan_status_enum` migration | migration | Adds `requires_fix` (additive, no-op downgrade) | `backend/alembic/versions/a7b8c9d0e1f2_optimized_plan_requires_fix_status.py` |
| `conversation_scoped_intervene` migration | migration | Nullable `agent_session_id` + `conversation_session_id` on intervene requests | `backend/alembic/versions/a1c3e5d70427_conversation_scoped_intervene_requests.py` |
| `optimization_live_tests` migration | migration | Ledger table + enum + nullable `runtime_tool_calls.optimization_live_test_request_id` | `backend/alembic/versions/3d7c2a5940bc_optimization_live_test_requests.py` |
| `optimization_live_tests.script_version_id` migration | migration | Nullable FK to `script_versions` (`SET NULL`) | `backend/alembic/versions/7b1e4c2d9f03_optimization_live_test_script_version.py` |
| `AgentPermissionManager` | class | Role permission and agent-type visibility resolution with per-agent-type caches | `backend/app/services/agents/permission_manager.py` |
| `io_contract` | module | Pure contract layer shared by Control Center and Agent Runtime: declared result type, legacy normalisation, contract snapshot (one-level child expansion), envelope build/normalise/validate, scriptability, invariants. No datastore access | `backend/app/services/agents/io_contract.py` |
| `ResultEnvelope` / `EnvelopeStatus` / `EnvelopeValidationStatus` / `EnvelopeErrorCategory` / `EnvelopeProducerPath` | models / enums | The universal result shape and its vocabularies | `backend/app/schemas/result_envelope.py` |
| `test_permission_manager` | test | Permission/visibility, A2A target and cache-invalidation tests | `backend/tests/unit/test_permission_manager.py` |
