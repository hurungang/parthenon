# Module: skills — Tech Spec

## Overview

The skills module defines the execution primitives that agents use to interact with external tools. A Skill is a named, permission-assignable unit that wraps one or more MCP tool calls with an optional `instructions` text; a Standard Operating Procedure (SOP) is a higher-level composition of multiple Skills with explicit sequencing logic and its own `instructions` text. The module provides REST endpoints for managing Skill and SOP records (including role membership management), AI-assisted workflow generation and preview for both Skill and SOP authoring, a Skill Executor for MCP tool invocation, and a SOP Orchestrator for ordered multi-step execution. SOP steps use `target_agent_type_id` for agent-delegation steps and `step_config` for per-step configuration; step types are `skill_invocation` and `agent_delegation`.

A **skill dispatcher** exposes `load_skill` / `use_skill_tool` as stable system tools (always present) and routes them through Control Center internal dispatch endpoints. The dispatcher validates the binding, appends the skill's tool schema, applies the structural permission check and executes through the existing skill/tool paths, so skill-bound tool schemas can be excluded from the per-turn preload without losing access.

---

## Key Components

### Backend

| Component | Description |
|-----------|-------------|
| `SkillRouter` | FastAPI router for Skill CRUD and workflow authoring endpoints; eager-loads `tool_bindings` to return `tool_ids` in all responses; includes role membership endpoints (`GET`/`PUT` `/skills/{id}/roles`) |
| `SopRouter` | FastAPI router for SOP CRUD, step management, and workflow authoring endpoints; accepts and returns `instructions` field; step replacement uses `target_agent_type_id` and `step_config`; includes role membership endpoints (`GET`/`PUT` `/sops/{id}/roles`) |
| `SkillExecutor` | Service class that resolves the MCP tool bindings for a named skill, verifies permissions, and invokes tool calls via `McpProxyEngine`; supports single and chained tool sequences |
| `SopOrchestrator` | Service class that iterates over ordered SOP steps, dispatching skill steps to `SkillExecutor` and agent-delegation steps to the Agent Engine; coordinates result passing between steps |
| `Skill` | SQLAlchemy model for a named, permission-assignable MCP tool wrapper; has `tool_bindings` relationship to `SkillToolBinding` |
| `SkillToolBinding` | SQLAlchemy join model between `Skill` and `McpTool` with sort ordering; used by `selectinload` to derive `tool_ids` in API responses |
| `Sop` | SQLAlchemy model for a Standard Operating Procedure; includes `instructions` Text column |
| `SopStep` | SQLAlchemy model for an ordered SOP step; uses `target_agent_type_id` (renamed from `delegate_agent_type_id`) and `step_config` JSON; step type is `SopStepType` enum |
| `SopStepType` | Python enum: `skill_invocation` (renamed from `skill`) and `agent_delegation` |

### Frontend

| Component | Description |
|-----------|-------------|
| `SkillListPage` | Skill list; one tool column showing the binding COUNT ("N tools", tooltip lists the names) with an explicit "No tools bound" chip at zero; hosts `SkillEditor` as an in-page slide-in panel |
| `SkillEditor` | In-page skill editor and the SINGLE tool-binding surface: Basic Info fields (name, description, instructions), one grouped tool list (display + edit) keyed by owning server, a "Referenced (read-only)" group for permission-gated dependencies, and the Assign to Roles sidebar |
| `SopListPage` | SOP list with step count; hosts `SopEditor` as an in-page slide-in panel |
| `SopEditor` | In-page SOP editor: Basic Info + `instructions` field, ordered step cards with drag-and-drop reorder, step type selector, and SOP Details sidebar |

---

## API Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/skills` | List all skills; response items include `tool_ids` array |
| `POST` | `/api/v1/skills` | Create a skill; accepts `instructions` field |
| `GET` | `/api/v1/skills/{skill_id}` | Get skill detail; includes `tool_ids` array |
| `PUT` | `/api/v1/skills/{skill_id}` | Update a skill; accepts `instructions` field |
| `DELETE` | `/api/v1/skills/{skill_id}` | Delete a skill |
| `GET` | `/api/v1/skills/{skill_id}/roles` | List role IDs that include this skill (via `agent_role_skills`) |
| `PUT` | `/api/v1/skills/{skill_id}/roles` | Atomically replace skill's role membership; body: `{"role_ids": [uuid, ...]}` |
| `POST` | `/api/v1/skills/generate-workflow` | Generate Skill workflow text from description and selected tools |
| `POST` | `/api/v1/skills/preview-workflow` | Return formatted Skill workflow preview plus selected model metadata |
| `GET` | `/api/v1/sops` | List all SOPs |
| `POST` | `/api/v1/sops` | Create a SOP; accepts `instructions` field |
| `GET` | `/api/v1/sops/{sop_id}` | Get SOP detail; includes `instructions` and steps |
| `PUT` | `/api/v1/sops/{sop_id}` | Update a SOP; accepts `instructions` field |
| `DELETE` | `/api/v1/sops/{sop_id}` | Delete a SOP |
| `GET` | `/api/v1/sops/{sop_id}/steps` | List steps for a SOP |
| `PUT` | `/api/v1/sops/{sop_id}/steps` | Replace full ordered step list; uses `target_agent_type_id`, `step_config` |
| `GET` | `/api/v1/sops/{sop_id}/roles` | List role IDs that include this SOP (via `agent_role_sops`) |
| `PUT` | `/api/v1/sops/{sop_id}/roles` | Atomically replace SOP's role membership; body: `{"role_ids": [uuid, ...]}` |
| `POST` | `/api/v1/sops/generate-workflow` | Generate SOP workflow text from description and ordered steps |
| `POST` | `/api/v1/sops/preview-workflow` | Return formatted SOP workflow preview plus selected model metadata |

---

## Code Reference Map

| Symbol | Type | Description | File |
|--------|------|-------------|------|
| `SkillsDispatchRouter` | router | `POST /internal/skills/load` and `POST /internal/skills/invoke-tool` — binding validation, schema appendix, structural permission, execution via existing paths | `backend/app/api/v1/internal/skills_dispatch.py` |
| `load_skill` / `use_skill_tool` / `SKILL_DISPATCHER_TOOL_NAMES` | system tools / constant | Stable dispatcher tools always in the toolset; Communication Hub routes them via the registry endpoint map | `backend/app/services/agents/system_tool_registry.py` |
| `get_inherent_skill_definition` / `get_inherent_skill_tool_schemas` / `get_inherent_skill_instructions` | functions | Inherent-skill lookups for the dispatcher and auto-load injection | `backend/app/services/agents/builtin_skills.py` |
| Skill-bound schema exclusion (`get_agent_context`) | logic | Removes skill-bound tool schemas from preload (dispatcher + meta + management tools + orphans stay); auto-loads inherent skills on optimization runs | `backend/app/api/v1/internal/agent_data.py` |
| `_command_skill_instructions` | function | Injects full inherent-skill instructions into command-run missions | `backend/app/services/agents/runtime_executor.py` |
| `SkillRouter` | router | Skill CRUD + role membership endpoints; eager-loads `tool_bindings`; guarded by `require_permission(RT_SKILL, action)` | `backend/app/api/v1/skills.py` |
| `skills` | module | Skill and SOP API module surface where SOP-derived A2A permission fields are persisted and exposed | `backend/app/api/v1/skills.py` |
| `SopRouter` | router | SOP CRUD + step management + role membership endpoints; guarded by `require_permission(RT_SKILL, action)` | `backend/app/api/v1/sops.py` |
| `list_skills` | endpoint function | Returns all skills with eager-loaded `tool_ids` via `selectinload(Skill.tool_bindings)` | `backend/app/api/v1/skills.py` |
| `get_skill` | endpoint function | Returns one skill with eager-loaded `tool_ids` | `backend/app/api/v1/skills.py` |
| `get_skill_roles` | endpoint function | Returns role IDs that include a given skill via `agent_role_skills` join table | `backend/app/api/v1/skills.py` |
| `set_skill_roles` | endpoint function | Atomically replaces skill's role membership (delete + insert) | `backend/app/api/v1/skills.py` |
| `assemble_tool_section` | function | Composes Skill tool context text from tool records for persisted and preview payloads | `backend/app/api/v1/skills.py` |
| `_build_skill_read` | function | Produces Skill list or read responses including workflow-related tool context fields | `backend/app/api/v1/skills.py` |
| `_build_skill_detail_read` | function | Produces Skill detail response including editable workflow text and tool context | `backend/app/api/v1/skills.py` |
| `generate_skill_workflow` | endpoint function | Generates Skill workflow text from unsaved description and selected tool context | `backend/app/api/v1/skills.py` |
| `preview_skill_workflow` | endpoint function | Returns single-file Skill workflow preview with selected model metadata | `backend/app/api/v1/skills.py` |
| `replace_sop_steps` | endpoint function | Replaces full step list atomically; uses `target_agent_type_id`, `step_config` | `backend/app/api/v1/sops.py` |
| `get_sop_roles` | endpoint function | Returns role IDs that include a given SOP via `agent_role_sops` join table | `backend/app/api/v1/sops.py` |
| `set_sop_roles` | endpoint function | Atomically replaces SOP's role membership (delete + insert) | `backend/app/api/v1/sops.py` |
| `generate_sop_workflow` | endpoint function | Generates SOP workflow text from unsaved description and ordered steps | `backend/app/api/v1/sops.py` |
| `preview_sop_workflow` | endpoint function | Returns single-file SOP workflow preview with selected model metadata | `backend/app/api/v1/sops.py` |
| `SkillCreate` | Pydantic schema | Skill creation payload; includes `instructions` field | `backend/app/schemas/skills.py` |
| `SkillUpdate` | Pydantic schema | Skill partial update payload; includes `instructions` field | `backend/app/schemas/skills.py` |
| `SkillRead` | Pydantic schema | Skill response schema; includes `tool_ids: list[uuid.UUID]` derived from `tool_bindings`, plus `tool_bindings: list[SkillToolBindingRead]` (name, original_name, server_slug, server_name, tool_id) so a binding is describable without browsing the catalogue | `backend/app/schemas/skills.py` |
| `SkillToolBindingRead` | Pydantic schema | One binding projection: `tool_id`, `name` (canonical), `original_name`, `server_slug`, `server_name`; permission-gated tools are still described here so the editor can pin them read-only | `backend/app/schemas/skills.py` |
| `SkillRead.populate_tool_ids` | validator | Builds a DETACHED snapshot (SimpleNamespace) for the derived fields — never assigns dicts onto the ORM's instrumented `tool_bindings` collection | `backend/app/schemas/skills.py` |
| `_SKILL_LOAD_OPTIONS` | constant | Eager-load set for skill reads: `selectinload(Skill.tool_bindings)` plus the tool's owning server, so list/detail responses avoid N+1 | `backend/app/api/v1/skills.py` |
| `SkillDetailRead` | Pydantic schema | Skill detail response schema with workflow text and tool-context fields | `backend/app/schemas/skills.py` |
| `SkillWorkflowGenerateRequest` | Pydantic schema | Skill workflow generation request contract | `backend/app/schemas/skills.py` |
| `SkillWorkflowPreviewResponse` | Pydantic schema | Skill workflow preview response including model identifier and formatted output | `backend/app/schemas/skills.py` |
| `SopCreate` | Pydantic schema | SOP creation payload; includes `instructions` field | `backend/app/schemas/skills.py` |
| `SopUpdate` | Pydantic schema | SOP partial update payload; includes `instructions` field | `backend/app/schemas/skills.py` |
| `SopRead` | Pydantic schema | SOP response schema; includes `instructions` field | `backend/app/schemas/skills.py` |
| `SopDetailRead` | Pydantic schema | SOP response with `instructions` and full `steps` list | `backend/app/schemas/skills.py` |
| `SopWorkflowGenerateRequest` | Pydantic schema | SOP workflow generation request contract | `backend/app/schemas/skills.py` |
| `SopWorkflowPreviewResponse` | Pydantic schema | SOP workflow preview response including model identifier and formatted output | `backend/app/schemas/skills.py` |
| `SopStepCreate` | Pydantic schema | Step creation payload; uses `target_agent_type_id`, `step_config`; default `step_type` is `skill_invocation` | `backend/app/schemas/skills.py` |
| `SopStepRead` | Pydantic schema | Step response schema; uses `target_agent_type_id`, `step_config` | `backend/app/schemas/skills.py` |
| `SkillExecutor` | class | Resolves MCP tool bindings for a skill and invokes them via McpProxyEngine | `backend/app/services/skills/executor.py` |
| `SopOrchestrator` | class | Executes ordered SOP steps; dispatches to SkillExecutor or delegates to Agent Engine per step type | `backend/app/services/skills/sop_orchestrator.py` |
| `Skill` | model | SQLAlchemy model for a named, permission-assignable MCP tool wrapper; has `tool_bindings` relationship to `SkillToolBinding` | `backend/app/db/models/skills.py` |
| `SkillToolBinding` | model | SQLAlchemy join model between `Skill` and `McpTool` with sort ordering | `backend/app/db/models/skills.py` |
| `Sop` | model | SQLAlchemy model for a Standard Operating Procedure; includes `instructions` Text column | `backend/app/db/models/skills.py` |
| `SopStep` | model | SQLAlchemy model for an ordered SOP step; uses `target_agent_type_id`, `step_config` JSON, and `SopStepType` enum | `backend/app/db/models/skills.py` |
| `SopStepType` | enum | Python enum: `skill_invocation` and `agent_delegation` | `backend/app/db/models/skills.py` |
| `Sop` (TS) | TypeScript interface | Frontend SOP type; includes `instructions` field | `frontend/src/types/index.ts` |
| `SopStep` (TS) | TypeScript interface | Frontend SOP step type; uses `target_agent_type_id`, `step_config` | `frontend/src/types/index.ts` |
| `SopStepType` (TS) | TypeScript union type | `'skill_invocation' \| 'agent_delegation'` | `frontend/src/types/index.ts` |
| `Skill` (TS) | TypeScript interface | Frontend skill type; extended with `tool_ids: string[]` | `frontend/src/types/index.ts` |
| `useSkillRoles` | hook | React Query hook fetching role IDs for a skill (`GET /skills/{skillId}/roles`) | `frontend/src/hooks/useSkills.ts` |
| `useSopRoles` | hook | React Query hook fetching role IDs for a SOP (`GET /sops/{sopId}/roles`) | `frontend/src/hooks/useSops.ts` |
| `SkillListPage` | component | Skill list; tool-count column with hover tooltip of bound names and a "No tools bound" chip at zero; hosts `SkillEditor` in-page panel | `frontend/src/pages/skills/SkillListPage.tsx` |
| `SkillEditor` | component | In-page skill editor; `selectedToolIds` is the single binding source of truth (detail payload applied once, never overwrites a user edit), one grouped list doubles as display and editor, "Referenced (read-only)" group pins permission-gated dependencies and always includes them on save; tool rows show the name with a shared `HelpPopover` for the description (icon stops click/mousedown propagation so it never toggles the checkbox); role assignment sidebar retained | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `HelpPopover` | component | Shared `?` help control (icon button + popover) used by the tool picker and the configuration surfaces | `frontend/src/components/common/HelpPopover.tsx` |
| `SkillEditor.toolHelp` | test | Tool picker renders name-only rows with a help icon, no inline description, and no checkbox toggle | `frontend/src/__tests__/SkillEditor.toolHelp.test.tsx` |
| `buildSkillToolEntries` / `groupToolEntries` | functions | Resolve binding ids from the browsable catalogue (degrading to the `tool_bindings` payload) and group them by owning server slug, sorted | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `extractGeneratedToolSection` | function | Extracts generated tool context section from a persisted instructions payload | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `buildGeneratedToolSectionFromSelection` | function | Builds generated tool context section from current selected tools in editor state | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `SkillEditor.handleGenerateWorkflow` | function | Calls Skill workflow generation API using unsaved form state | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `SkillEditor.handlePreviewWorkflow` | function | Calls Skill workflow preview API and renders model-tagged preview content | `frontend/src/components/agents/SkillEditor.tsx` (shared; relocated from the page folder) |
| `SopListPage` | component | SOP list with step count; hosts `SopEditor` in-page panel | `frontend/src/pages/skills/SopListPage.tsx` |
| `SopEditor` | component | In-page SOP editor: name, description, instructions field, step cards with drag reorder, and `agent_delegation` step authoring used for derived A2A permission mappings | `frontend/src/components/agents/SopEditor.tsx` (shared; relocated from the page folder) |
| `SopEditor.handleGenerateWorkflow` | function | Calls SOP workflow generation API using unsaved description and ordered steps | `frontend/src/components/agents/SopEditor.tsx` (shared; relocated from the page folder) |
| `SopEditor.handlePreviewWorkflow` | function | Calls SOP workflow preview API and renders model-tagged preview content | `frontend/src/components/agents/SopEditor.tsx` (shared; relocated from the page folder) |
| `apiClient` | module | Shared REST client used by Skill and SOP editor workflow generation and preview actions | `frontend/src/api/apiClient.ts` |
| `PermissionDeniedAlert` | component | Standard dialog-visible error rendering used by workflow generation and preview flows | `frontend/src/components/permissions/PermissionDeniedAlert.tsx` |
| `test_skills_workflow_generation_preview` | test module | Backend API tests for Skill workflow generation and preview behavior | `backend/tests/api/v1/test_skills_workflow_generation_preview.py` |
| `test_sops_workflow_generation_preview` | test module | Backend API tests for SOP workflow generation and preview behavior | `backend/tests/api/v1/test_sops_workflow_generation_preview.py` |
| `SkillEditor.workflow-generation-preview` | test module | Frontend tests for Skill workflow generation, preview, and dialog-visible errors | `frontend/src/__tests__/SkillEditor.workflow-generation-preview.test.tsx` |
| `SopEditor.workflow-generation-preview` | test module | Frontend tests for SOP workflow generation, preview, and dialog-visible errors | `frontend/src/__tests__/SopEditor.workflow-generation-preview.test.tsx` |
| `SkillEditor.generatedToolReference` | test module | Frontend tests for generated tool reference extraction and composition helpers | `frontend/src/__tests__/SkillEditor.generatedToolReference.test.ts` |
