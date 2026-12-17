"""Internal data API for Agent Runtime — serves agent configuration data.

All endpoints require a service certificate (via ``require_service_certificate``).
Agent-instance certificates are blocked by Phase 4 enforcement.

Agent Runtime calls these endpoints to fetch all data it needs to execute
agent sessions without any direct database access.

Routes (all under /internal/data):
  GET /agent-types/{agent_type_id}/plan      — active plan record
  GET /agent-types/{agent_type_id}/context   — full execution context (fat endpoint)
  GET /model-configs/{model_config_id}       — model config with decrypted credentials
"""
from __future__ import annotations

import json
import logging
import uuid
from copy import deepcopy
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.db.models.agents import AgentType
from app.db.models.mcp_hub import McpSessionAuthType
from app.core.log_redaction import redact_text
from app.db.session import DbSession
from app.services.agents.io_contract import (
    build_contract_snapshot,
    build_output_json_schema,
)
from app.services.agents.tool_naming import build_tool_name, parse_tool_name, is_system_tool
from app.services.agents.system_tool_registry import SystemToolRegistry

logger = logging.getLogger(__name__)

InternalAgentDataRouter = APIRouter(
    prefix="/internal/data",
    tags=["internal"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)


# ── Response schemas ──────────────────────────────────────────────────────────


class AgentPlanResponse(BaseModel):
    """Active plan record for an agent type."""

    agent_type_id: uuid.UUID
    plan_id: uuid.UUID
    plan_steps: list[dict] | None
    topology: dict | None
    generation_status: str
    generated_at: datetime | None
    # Execution semantics: plan marked by the plan-generation LLM as fully
    # scriptable (single end-to-end script, zero LLM at serving time).
    fully_scripted: bool | None = None


class SopSummary(BaseModel):
    id: uuid.UUID
    name: str


class SkillSummary(BaseModel):
    id: uuid.UUID
    name: str


class OptimizationContextBlock(BaseModel):
    """Mode marker returned for an optimization-mode conversation turn.

    Present ONLY when ``conv_session_id`` resolves to a session whose
    ``channel == "optimization"`` and whose subject is the requested agent
    type. Absent (not merely null) for every business / assistant /
    integration / ``__command`` context so those payloads stay unchanged.
    """

    mode: str = "optimization"
    subject_agent_type_id: uuid.UUID
    subject_name: str | None = None
    replay_only: bool = True


class AgentContextResponse(BaseModel):
    """Full execution context pre-computed by Control Center.

    Contains everything Agent Runtime needs to execute a session without
    additional database calls.  Identity tokens are never included.

    ``model_id`` / ``model_config_id`` carry the agent's RUNTIME model for
    normal runs and the workspace AUTHORING model for ``__command`` runs
    (the optimization execution authors/verifies plans on the authoring
    model).  Only identifiers cross this boundary — Agent Runtime fetches the
    credentials per call via ``GET /model-configs/{model_config_id}``.

    ``contract`` carries the resolved contract snapshot
    (``ContractSnapshot.as_dict`` from the pure ``io_contract`` module):
    declared result type, resolved input/output schema with one level of
    child expansion and list markers, data-type identity/slug/name, schema
    version, per-boundary scriptability verdicts, and the schema prompt
    block. It contains no identity tokens, credentials, or provider secrets.

    The separate ``output_type`` / ``output_data_type_id`` / ``output_schema``
    / ``output_data_type_name`` / ``output_json_schema`` /
    ``output_schema_prompt`` fields are **deprecated aliases** kept populated
    for one release so existing readers keep working; Agent Runtime reads the
    snapshot alone (unified-agent-io-contract task 3.1).
    """

    agent_type_id: uuid.UUID
    system_instruction: str | None
    model_id: str | None  # runtime model, or the authoring model for __command runs
    model_config_id: uuid.UUID | None  # resolved from model_id string
    role_id: uuid.UUID | None
    role_name: str | None
    identity_name: str | None  # name only — never includes tokens
    input_type: str
    # ── Deprecated aliases (kept populated for one release; see contract) ──
    output_type: str
    output_schema: dict | None
    output_data_type_id: str | None  # UUID string; non-null for typed output agent types
    output_data_type_name: str | None  # Resolved name of the assigned data type
    output_schema_prompt: str | None  # Pre-formatted schema block for system instruction injection
    output_json_schema: dict | None  # JSON Schema for provider-native structured output (response_format)
    # ── Resolved contract snapshot (the authoritative block) ──────────────
    contract: dict[str, Any] | None = None
    primary_sop_id: uuid.UUID | None  # Deprecated — first bound SOP id, kept for backward compat
    is_active: bool
    identity_role_valid: bool  # False → execution should be refused

    # Pre-computed execution data
    allowed_tools: list[str]
    sop_content: str | None  # formatted SOP text for system instruction
    mcp_session_context: str | None  # formatted MCP context for system instruction
    tool_definitions: list[dict]  # OpenAI-format schemas for allowed tools
    tool_name_map: dict[str, str]  # sanitized_name → original MCP tool name
    role_mcp_sessions: dict[str, dict[str, str]]  # server_id → {session_id, auth_type}
    allowed_agent_types: list[str]  # delegated agent slugs permitted by SOP steps

    # AgentType binding IDs used to scope tool permissions
    bound_sop_ids: list[uuid.UUID]
    bound_skill_ids: list[uuid.UUID]

    # Summaries for execution logging
    sops: list[SopSummary]
    skills: list[SkillSummary]

    # Guardrail policy snapshot (pre-computed from AgentType fields)
    guardrail_policy: dict[str, Any]

    #: Present only for an optimization-mode conversation turn (see
    #: ``OptimizationContextBlock``). Omitted from the payload otherwise.
    optimization: OptimizationContextBlock | None = None


class ModelConfigResponse(BaseModel):
    """Model configuration with decrypted API credentials.

    ``api_key`` is decrypted at request time.  Use immediately; do not cache.
    """

    id: uuid.UUID
    display_name: str
    provider_type: str
    api_base_url: str | None
    api_key: str | None  # decrypted at call time
    enabled_models: list[str]


class McpSessionResponse(BaseModel):
    """MCP session data for Communication Hub tool routing.
    
    Contains MCP server base URL and authentication headers for calling MCP tools.
    """
    
    session_id: uuid.UUID
    server_id: uuid.UUID
    server_base_url: str
    auth_headers: dict[str, str] = Field(default_factory=dict)
    auth_type: str


def _build_agent_delegation_tool_definition(
    target_agent_type_slug: str,
    target_description: str | None,
    target_input_type: str,
    target_input_schema: dict[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    """Build dynamic delegation tool schema for a specific target agent type."""
    canonical_name = build_tool_name("agent", target_agent_type_slug)
    sanitized_name = canonical_name.replace("____", "__")

    description_parts = [f"Delegate work to agent type '{target_agent_type_slug}'."]
    if target_description:
        description_parts.append(target_description.strip())
    description_parts.append(f"Target input type: {target_input_type}.")

    session_link_property = {
        "session_link_id": {
            "type": "string",
            "description": "Optional existing A2A session link for continuation",
        }
    }

    if target_input_type == "typed":
        if (
            isinstance(target_input_schema, dict)
            and target_input_schema.get("type") == "object"
        ):
            parameters = deepcopy(target_input_schema)
            properties = parameters.setdefault("properties", {})
            if isinstance(properties, dict):
                properties.update(session_link_property)
            else:
                parameters["properties"] = session_link_property
        elif isinstance(target_input_schema, dict) and target_input_schema:
            parameters = {
                "type": "object",
                "properties": {
                    "request_payload": target_input_schema,
                    **session_link_property,
                },
                "required": ["request_payload"],
            }
        else:
            parameters = {
                "type": "object",
                "properties": {
                    "request_payload": {
                        "type": "object",
                        "description": "Payload expected by the delegated typed agent",
                    },
                    **session_link_property,
                },
                "required": ["request_payload"],
            }
    elif target_input_type == "conversation":
        parameters = {
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "Conversation message to send to the delegated agent",
                },
                **session_link_property,
            },
            "required": ["message"],
        }
    else:
        parameters = {
            "type": "object",
            "properties": {**session_link_property},
        }

    return (
        canonical_name,
        {
            "type": "function",
            "function": {
                "name": sanitized_name,
                "description": " ".join(description_parts),
                "parameters": parameters,
            },
        },
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────


@InternalAgentDataRouter.get(
    "/agent-types/{agent_type_id}/plan",
    response_model=AgentPlanResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Return the active plan for an agent type",
)
async def get_agent_plan(
    agent_type_id: uuid.UUID,
    db: DbSession,
) -> AgentPlanResponse:
    """Return the successful plan for the given agent type.

    Raises 404 if no successful plan exists.
    """
    from sqlalchemy import select, inspect

    from app.db.models.agents import AgentPlan, AgentPlanStatus

    # agent_plans is a parent-scoped (tenant-agnostic) table: the AgentType
    # join binds plan resolution to the signed tenant context — a foreign
    # agent_type_id cannot resolve its plan in tenant context (FK-guaranteed
    # inner join; row set unchanged in single-tenant mode).
    result = await db.execute(
        select(AgentPlan)
        .join(AgentType, AgentType.id == AgentPlan.agent_type_id)
        .where(
            AgentPlan.agent_type_id == agent_type_id,
            AgentPlan.generation_status == AgentPlanStatus.success,
        )
    )
    plan = result.scalar_one_or_none()
    if plan is None:
        raise HTTPException(
            status_code=404,
            detail=f"No successful plan found for agent_type {agent_type_id}",
        )

    # Staleness gate: PUSH-STAMPED ``config_changed_at`` is set by every
    # impacting configuration write, so this is an O(1) comparison — the
    # execution proceeds WITHOUT plan injection rather than following an
    # outdated composition.
    from app.services.agents.config_change_service import AgentConfigChangeService

    agent_type_row = await db.get(AgentType, agent_type_id)
    config_changed_at = (
        getattr(agent_type_row, "config_changed_at", None)
        if agent_type_row is not None
        else None
    )
    if AgentConfigChangeService.plan_is_stale(plan, config_changed_at):
        raise HTTPException(
            status_code=404,
            detail=(
                f"The implementation plan for agent_type {agent_type_id} is "
                "stale: the agent configuration changed after it was "
                "generated. Regenerate the plan to use it again."
            ),
        )

    return AgentPlanResponse(
        agent_type_id=plan.agent_type_id,
        plan_id=plan.id,
        plan_steps=plan.plan_steps,
        topology=plan.topology,
        generation_status=plan.generation_status.value,
        generated_at=plan.generated_at,
        fully_scripted=getattr(plan, "fully_scripted", None),
    )


def _output_contract_aliases(snapshot: Any) -> tuple[dict | None, str | None]:
    """Return the deprecated ``(output_json_schema, output_schema_prompt)`` aliases.

    Both derive from the resolved contract snapshot (the contract module is
    the single origin of schema truth). The provider structured-output schema
    and the prompt block apply only to the **enforced typed** contract — a
    legacy free-text schema stays read-only guidance and is never sent as
    provider structured output.
    """
    output_contract = getattr(snapshot, "output_contract", None)
    if output_contract is None:
        return None, None
    if not (
        getattr(output_contract, "enforced", False)
        and getattr(output_contract, "schema", None)
    ):
        return None, None
    json_schema = build_output_json_schema(
        output_contract.schema,
        output_contract.data_type_name,
    )
    return json_schema, getattr(snapshot, "schema_prompt", None)


async def _resolve_child_data_types(
    db: Any,
    parent_ids: list[uuid.UUID],
) -> dict[str, Any]:
    """Resolve the one-level child data types referenced by the given parents.

    Reads the child-reference projection (same tenant, one level — enforced by
    the data-type service on write) and returns ``{child_id: row}`` for the
    snapshot's child expansion. Lookup failures never break the context: an
    empty map simply keeps the unexpanded reference extension in the schema.
    """
    from sqlalchemy import select

    from app.db.models.agent_data_type import (
        AgentDataType,
        AgentDataTypeChildReference,
    )

    if not parent_ids:
        return {}
    try:
        rows = await db.execute(
            select(AgentDataTypeChildReference.child_data_type_id).where(
                AgentDataTypeChildReference.parent_data_type_id.in_(parent_ids)
            )
        )
        child_ids = [row[0] for row in rows.fetchall()]
        if not child_ids:
            return {}
        child_rows = await db.execute(
            select(AgentDataType).where(AgentDataType.id.in_(child_ids))
        )
        return {str(child.id): child for child in child_rows.scalars().all()}
    except Exception as exc:  # defensive: contract block must never break context
        logger.warning("Child data-type resolution failed for context: %s", exc)
        return {}


@InternalAgentDataRouter.get(
    "/agent-types/{agent_type_id}/context",
    response_model=AgentContextResponse,
    response_model_exclude_unset=True,
    dependencies=[Depends(require_service_certificate)],
    summary="Return full execution context for an agent type",
)
async def get_agent_context(
    agent_type_id: uuid.UUID,
    db: DbSession,
    session_id: uuid.UUID | None = None,
    conv_session_id: uuid.UUID | None = None,
) -> AgentContextResponse:
    """Return the full execution context for an agent type.

    Pre-computes allowed tools, SOP content, MCP session context, tool
    definitions, and role MCP session map so Agent Runtime needs no direct
    database access during execution.

    ``conv_session_id`` resolves the conversation's MODE: when it names a
    session whose ``channel == "optimization"`` and whose ``agent_type_id`` is
    this agent type, the returned context is the optimization-mode context
    (mission instruction instead of the business instruction/SOP/skills, the
    optimizer model identifiers, the optimization tool set, no typed output
    schema, and an ``optimization`` block). A missing / foreign / business
    conversation id keeps today's context unchanged.

    Identity tokens are never returned.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.db.models.agents import (
        AgentIdentity,
        AgentInputType,
        AgentRole,
        AgentRoleIdentity,
        AgentRoleMcpSession,
        AgentRoleSOP,
        AgentRoleSkill,
        AgentType,
        AgentTypeSopBinding,
        AgentTypeSkillBinding,
        ModelConfig,
    )
    from app.db.models.mcp_hub import McpSession, McpTool
    from app.db.models.skills import Skill, SkillToolBinding, Sop, SopStep, SopStepType

    agent_type = await db.get(
        AgentType, agent_type_id,
        options=[
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.input_data_type),
        ],
    )
    if agent_type is None:
        raise HTTPException(
            status_code=404, detail=f"AgentType {agent_type_id} not found"
        )

    # ── Conversation mode (optimization vs business) ─────────────────────────
    # Resolve the conversation ONCE. Only a session whose channel is
    # ``optimization`` and whose subject is this agent type switches the turn
    # to optimization mode; every other caller (normal run, assistant,
    # integration, ``__command``, business conversation) keeps today's context.
    is_optimization = False
    subject_name: str | None = agent_type.name
    if conv_session_id is not None:
        from app.services.agents.optimization_mode import resolve_optimization_mode

        conv_mode = await resolve_optimization_mode(db, conv_session_id)
        if conv_mode is not None and conv_mode.agent_type_id != agent_type_id:
            logger.warning(
                "Conversation %s is about agent type %s but context was requested "
                "for %s — keeping the business context",
                conv_session_id,
                conv_mode.agent_type_id,
                agent_type_id,
            )
        elif conv_mode is not None and conv_mode.is_optimization:
            is_optimization = True

    # ── Identity and role info ────────────────────────────────────────────────
    identity_name: str | None = None
    role_name: str | None = None
    identity_role_valid: bool = True

    if agent_type.identity_id:
        identity = await db.get(AgentIdentity, agent_type.identity_id)
        identity_name = identity.name if identity else None

    if agent_type.role_id:
        role = await db.get(AgentRole, agent_type.role_id)
        role_name = role.name if role else None

    if agent_type.identity_id and agent_type.role_id:
        check = await db.execute(
            select(AgentRoleIdentity).where(
                AgentRoleIdentity.role_id == agent_type.role_id,
                AgentRoleIdentity.identity_id == agent_type.identity_id,
            )
        )
        identity_role_valid = check.scalar_one_or_none() is not None

    # ── Resolve allowed tools ─────────────────────────────────────────────────
    allowed_tools: set[str] = set()
    resolved_tool_names_raw: set[str] = set()
    decision_tools_resolved: list[Any] = []  # DecisionTool rows from virtual bindings
    decision_unready_names: set[str] = set()  # enabled-but-unready (stub defs)
    skill_ids: set[uuid.UUID] = set()
    sops_summary: list[SopSummary] = []
    skills_summary: list[SkillSummary] = []
    allowed_agent_types: set[str] = set()
    delegated_agent_type_metadata: dict[str, dict[str, Any]] = {}
    bound_sop_ids_list: list[uuid.UUID] = []
    bound_skill_ids_list: list[uuid.UUID] = []

    if agent_type.role_id:
        role_id = agent_type.role_id

        # Query AgentType SOP/Skill bindings for permission scoping
        sop_bind_rows = await db.execute(
            select(AgentTypeSopBinding.sop_id)
            .where(AgentTypeSopBinding.agent_type_id == agent_type_id)
        )
        bound_sop_set: set[uuid.UUID] = {row[0] for row in sop_bind_rows.fetchall()}

        skill_bind_rows = await db.execute(
            select(AgentTypeSkillBinding.skill_id)
            .where(AgentTypeSkillBinding.agent_type_id == agent_type_id)
        )
        bound_skill_set: set[uuid.UUID] = {row[0] for row in skill_bind_rows.fetchall()}

        bound_sop_ids_list = sorted(bound_sop_set)
        bound_skill_ids_list = sorted(bound_skill_set)
        has_bindings = bool(bound_sop_set or bound_skill_set)

        # Skills: directly bound skills only when bindings exist, otherwise all role skills
        if has_bindings:
            skill_ids_to_load = bound_skill_set
        else:
            skill_ids_to_load = None
        if skill_ids_to_load is not None and not skill_ids_to_load:
            pass  # empty binding set → skip direct skill loading
        else:
            skills_query = select(AgentRoleSkill.skill_id, Skill.name).join(
                Skill, AgentRoleSkill.skill_id == Skill.id
            ).where(AgentRoleSkill.role_id == role_id)
            if skill_ids_to_load is not None:
                skills_query = skills_query.where(AgentRoleSkill.skill_id.in_(skill_ids_to_load))
            direct_rows = await db.execute(skills_query)
            for s_id, s_name in direct_rows.fetchall():
                skill_ids.add(s_id)
                skills_summary.append(SkillSummary(id=s_id, name=s_name))

        # SOPs: only bound SOPs when bindings exist, otherwise all role SOPs
        if has_bindings:
            sop_ids_to_load = bound_sop_set
        else:
            sop_ids_to_load = None
        if sop_ids_to_load is not None and not sop_ids_to_load:
            pass  # empty binding set → skip SOP loading
        else:
            sops_query = select(AgentRoleSOP.sop_id, Sop.name).join(
                Sop, AgentRoleSOP.sop_id == Sop.id
            ).where(AgentRoleSOP.role_id == role_id)
            if sop_ids_to_load is not None:
                sops_query = sops_query.where(AgentRoleSOP.sop_id.in_(sop_ids_to_load))
            sop_rows_raw = await db.execute(sops_query)
            sop_ids: list[uuid.UUID] = []
            for s_id, s_name in sop_rows_raw.fetchall():
                sop_ids.append(s_id)
                sops_summary.append(SopSummary(id=s_id, name=s_name))

            # Skills referenced by SOP steps (always from bound SOPs when bindings exist)
            if sop_ids:
                step_rows = await db.execute(
                    select(SopStep.skill_id, Skill.name)
                    .join(Skill, SopStep.skill_id == Skill.id)
                    .where(
                        SopStep.sop_id.in_(sop_ids),
                        SopStep.step_type == SopStepType.skill_invocation,
                        SopStep.skill_id.isnot(None),
                    )
                )
                for s_id, s_name in step_rows.fetchall():
                    if s_id not in skill_ids:
                        skill_ids.add(s_id)
                        skills_summary.append(SkillSummary(id=s_id, name=s_name))

        if has_bindings:
            from app.services.agents.permission_manager import AgentPermissionManager as _PM  # noqa: N811

            _pm = _PM()
            # Agent-type-scoped resolution: visibility from the agent type's
            # own bindings, permission gated by the role grants.
            allowed_tools = await _pm.calculate_agent_allowed_tools(agent_type.id, db)
            # Phase 9 (skill-scoped lazy tool loading): skill-bound MCP tools
            # are NOT preloaded. They are reached through ``load_skill`` (full
            # instructions + schemas) and invoked through ``use_skill_tool``
            # (structural re-validation per call). Management/category tools
            # (``cc____``/``system____``) and decision tools keep their
            # progressive-disclosure surface; the dispatcher tools are added
            # below.
            lazy_hidden = {
                tool_name
                for tool_name in allowed_tools
                if _is_lazy_skill_bound_tool(tool_name)
            }
            if lazy_hidden:
                allowed_tools = allowed_tools - lazy_hidden
                logger.info(
                    "Agent type %s: %d skill-bound MCP tool(s) deferred to "
                    "load_skill/use_skill_tool: %s",
                    agent_type.id,
                    len(lazy_hidden),
                    sorted(lazy_hidden),
                )
            allowed_agent_types_set = await _pm.calculate_agent_allowed_agent_types(
                agent_type.id, db
            )
            allowed_agent_types = allowed_agent_types_set

            delegation_sop_ids_for_meta = list(bound_sop_set) if bound_sop_set else []
            if delegation_sop_ids_for_meta:
                delegation_rows = await db.execute(
                    select(
                        AgentType.name,
                        AgentType.description,
                        AgentType.input_type,
                        AgentType.input_schema,
                    )
                    .select_from(SopStep)
                    .join(AgentType, AgentType.id == SopStep.target_agent_type_id)
                    .where(
                        SopStep.sop_id.in_(delegation_sop_ids_for_meta),
                        SopStep.step_type == SopStepType.agent_delegation,
                        SopStep.target_agent_type_id.isnot(None),
                        AgentType.is_active.is_(True),
                    )
                )
                for (
                    at_name,
                    at_description,
                    at_input_type,
                    at_input_schema,
                ) in delegation_rows.fetchall():
                    if at_name and at_name != agent_type.name:
                        delegated_agent_type_metadata[at_name] = {
                            "description": at_description,
                            "input_type": (
                                at_input_type.value
                                if isinstance(at_input_type, AgentInputType)
                                else str(at_input_type)
                            ),
                            "input_schema": at_input_schema,
                        }

            for tool_name in allowed_tools:
                try:
                    server, bare = parse_tool_name(tool_name)
                    if server in ("utility", "cc", "agent"):
                        continue
                except ValueError:
                    pass
                resolved_tool_names_raw.add(tool_name)
        else:
            delegation_rows = await db.execute(
                select(
                    AgentType.name,
                    AgentType.description,
                    AgentType.input_type,
                    AgentType.input_schema,
                )
                .select_from(SopStep)
                .join(AgentType, AgentType.id == SopStep.target_agent_type_id)
                .where(
                    SopStep.sop_id.in_(sop_ids),
                    SopStep.step_type == SopStepType.agent_delegation,
                    SopStep.target_agent_type_id.isnot(None),
                    AgentType.is_active.is_(True),
                )
            )
            for (
                agent_type_name,
                agent_type_description,
                agent_input_type,
                agent_input_schema,
            ) in delegation_rows.fetchall():
                if agent_type_name and agent_type_name != agent_type.name:
                    allowed_agent_types.add(agent_type_name)
                    delegated_agent_type_metadata[agent_type_name] = {
                        "description": agent_type_description,
                        "input_type": (
                            agent_input_type.value
                            if isinstance(agent_input_type, AgentInputType)
                            else str(agent_input_type)
                        ),
                        "input_schema": agent_input_schema,
                    }

            if skill_ids:
                tool_rows = await db.execute(
                    select(McpTool.name)
                    .join(SkillToolBinding, SkillToolBinding.tool_id == McpTool.id)
                    .where(
                        SkillToolBinding.skill_id.in_(skill_ids),
                        McpTool.is_active.is_(True),
                    )
                )
                for (tool_name,) in tool_rows.fetchall():
                    resolved_tool_names_raw.add(tool_name)
                    allowed_tools.add(_canonicalize_tool_identifier(tool_name))

        # ── Decision tools (virtual bindings — no mcp_tools row) ─────────────
        # SkillToolBinding rows for decision tools store a deterministic
        # uuid5 virtual id that never matches mcp_tools (the INNER JOIN
        # above drops them).  Resolve those leftovers strictly within the
        # calling tenant and surface them as ``decision____<name>``.
        if skill_ids:
            from app.db.models.decision_tools import DecisionTool  # noqa: F401
            from app.db.tenant_scoping import scope_for_session
            from app.services.system_one.decision_tool_service import (
                is_decision_tool_ready,
                resolve_virtual_tool_id,
            )

            binding_id_rows = await db.execute(
                select(SkillToolBinding.tool_id).where(
                    SkillToolBinding.skill_id.in_(skill_ids)
                )
            )
            binding_tool_ids = [row[0] for row in binding_id_rows.fetchall()]
            if binding_tool_ids:
                matched_rows = await db.execute(
                    select(McpTool.id).where(McpTool.id.in_(binding_tool_ids))
                )
                matched_ids = {row[0] for row in matched_rows.fetchall()}
                unmatched_ids = [
                    tid for tid in binding_tool_ids if tid not in matched_ids
                ]
                _tenant_id = scope_for_session(db)
                for virtual_id in unmatched_ids:
                    tool = await resolve_virtual_tool_id(db, virtual_id, _tenant_id)
                    if tool is None:
                        continue
                    if not is_decision_tool_ready(tool):
                        # Enabled-but-unready: register a STUB so the LLM
                        # knows the tool exists but is unavailable (it must
                        # REPORT that instead of emitting raw tool-call
                        # syntax). The dispatch path returns an in-band
                        # not-ready error if it is ever called.
                        logger.warning(
                            "decision tool '%s' is enabled but not ready: "
                            "missing input/output data type — registered "
                            "as an unavailable stub in the toolset",
                            tool.name,
                        )
                        decision_unready_names.add(tool.name)
                    decision_tools_resolved.append(tool)
                    allowed_tools.add(build_tool_name("decision", tool.name))

    else:
        # ── Role-less agent types (e.g. the conversational Control Center ────
        # Assistant): there is no role graph, so permissions come from the
        # agent type's DIRECT skill bindings (AgentTypeSkillBinding →
        # SkillToolBinding → McpTool), strictly within the calling tenant.
        # Without this branch the delegation context for conversational
        # agents carried NO tools and the model hallucinated management
        # results (FIX-20261031-035145).
        direct_skill_rows = await db.execute(
            select(AgentTypeSkillBinding.skill_id, Skill.name)
            .join(Skill, AgentTypeSkillBinding.skill_id == Skill.id)
            .where(AgentTypeSkillBinding.agent_type_id == agent_type_id)
        )
        for s_id, s_name in direct_skill_rows.fetchall():
            skill_ids.add(s_id)
            skills_summary.append(SkillSummary(id=s_id, name=s_name))
        bound_skill_ids_list = sorted(skill_ids)

        if skill_ids:
            tool_rows = await db.execute(
                select(McpTool.name)
                .join(SkillToolBinding, SkillToolBinding.tool_id == McpTool.id)
                .where(
                    SkillToolBinding.skill_id.in_(skill_ids),
                    McpTool.is_active.is_(True),
                )
            )
            for (tool_name,) in tool_rows.fetchall():
                canonical = _canonicalize_tool_identifier(tool_name)
                # Phase 9: skill-bound MCP tools are lazy — loaded/used through
                # ``load_skill`` / ``use_skill_tool``, never preloaded.
                if _is_lazy_skill_bound_tool(canonical):
                    continue
                resolved_tool_names_raw.add(tool_name)
                allowed_tools.add(canonical)

        # ── Progressive tool disclosure (O(1) context) ───────────────────
        # The conversational assistant context carries ONLY the constant
        # meta tools (invoke_management_tool + companions), never the ~36
        # management execution schemas — massive token cost per turn.  The
        # execution tools stay registered/bound (the wrapper dispatches to
        # them via the CC management-tools dispatch, which re-enforces
        # permission parity per invocation).
        management_names = SystemToolRegistry.get_management_tool_names()

        def _bare_of(canonical_or_raw: str) -> str:
            try:
                _server, _bare = parse_tool_name(canonical_or_raw)
                return _bare
            except ValueError:
                return canonical_or_raw

        resolved_tool_names_raw = {
            name for name in resolved_tool_names_raw if _bare_of(name) not in management_names
        }
        allowed_tools = {
            name for name in allowed_tools if _bare_of(name) not in management_names
        }

        # ── Decision tools (virtual bindings — no mcp_tools row) ─────────────
        if skill_ids:
            from app.db.models.decision_tools import DecisionTool  # noqa: F401
            from app.db.tenant_scoping import scope_for_session
            from app.services.system_one.decision_tool_service import (
                is_decision_tool_ready,
                resolve_virtual_tool_id,
            )

            binding_id_rows = await db.execute(
                select(SkillToolBinding.tool_id).where(
                    SkillToolBinding.skill_id.in_(skill_ids)
                )
            )
            binding_tool_ids = [row[0] for row in binding_id_rows.fetchall()]
            if binding_tool_ids:
                matched_rows = await db.execute(
                    select(McpTool.id).where(McpTool.id.in_(binding_tool_ids))
                )
                matched_ids = {row[0] for row in matched_rows.fetchall()}
                unmatched_ids = [
                    tid for tid in binding_tool_ids if tid not in matched_ids
                ]
                _tenant_id = scope_for_session(db)
                for virtual_id in unmatched_ids:
                    tool = await resolve_virtual_tool_id(db, virtual_id, _tenant_id)
                    if tool is None:
                        continue
                    if not is_decision_tool_ready(tool):
                        logger.warning(
                            "decision tool '%s' is enabled but not ready: "
                            "missing input/output data type — registered "
                            "as an unavailable stub in the toolset",
                            tool.name,
                        )
                        decision_unready_names.add(tool.name)
                    decision_tools_resolved.append(tool)
                    allowed_tools.add(build_tool_name("decision", tool.name))

    # ── Built-in inherent skills (FIX-20261101-120618) ───────────────────
    # EVERY agent — role'd or role-less — knows its own context and can
    # optimise its own work.  Injection is DYNAMIC (context-build time):
    # definitions derive from SystemToolRegistry, no AgentTypeSkillBinding
    # rows are created, and no confirmation/HITL applies (these are system
    # tools, not management wrapper calls).
    from app.services.agents.builtin_skills import (
        get_inherent_canonical_tool_names,
        get_inherent_canonical_tool_names_for,
        get_inherent_skill_summaries_for,
    )

    if is_optimization:
        # ── Optimization mode tool set ────────────────────────────────────
        # An optimization conversation runs with the authoring + self-context
        # tools (plus ``request_live_test``) ONLY. The subject's business MCP /
        # decision tools are excluded from the turn tool set: they are
        # reachable only by the approved, single-use live-test runner (under
        # the same identity), never by the LLM turn. This is strictly narrower
        # than a business run.
        resolved_tool_names_raw = set()
        allowed_tools = set()
        decision_tools_resolved = []
        decision_unready_names = set()
        allowed_agent_types = set()
        delegated_agent_type_metadata = {}
        sops_summary = []
        skills_summary = []

    # ── Optimization gating (dedicated optimize runs only) ────────────────
    # The workflow-optimization inherent skill (instruction summary + its
    # AUTHORING tools) loads ONLY when the execution is a dedicated optimize
    # run — ``POST /agents/sessions/optimize`` stores the ``__command`` marker
    # ("optimize-and-verify") on the session's input_data — OR when the
    # conversation itself is an optimization conversation (the channel decides
    # the mode, regardless of the agent type's ``input_type``).  Every other
    # run (normal runs, business conversations) executes WITHOUT the
    # workflow-optimization skill.  ``execute_script`` and the self-context
    # tools remain always available (inherent iteration-saver, by design).
    # The same loaded job also drives the command-run model override below
    # (authoring model instead of the agent runtime model).
    optimization_requested = False
    command_run = False
    if session_id is not None:
        from app.db.models.agents import AgentJob
        from app.services.agents.command_prompts import OPTIMIZE_AND_VERIFY_SLUG

        job = await db.get(AgentJob, session_id)
        job_command = (job.input_data or {}).get("__command") if job else None
        command_run = bool(job_command)
        optimization_requested = job_command == OPTIMIZE_AND_VERIFY_SLUG
    if is_optimization:
        optimization_requested = True

    allowed_tools.update(
        get_inherent_canonical_tool_names_for(optimization_requested)
    )
    if is_optimization:
        # The live-test request tool is available ONLY in an optimization
        # conversation — it is deliberately not part of the inherent set, so a
        # normal run / assistant / integration / ``__command`` context never
        # gains it. Registry-validated alongside the inherent set.
        from app.services.agents.builtin_skills import (
            get_optimization_mode_tool_names,
        )

        for bare_tool in get_optimization_mode_tool_names():
            allowed_tools.add(build_tool_name("utility", bare_tool))

    # ── Skill dispatcher tools (Phase 9 — lazy tool loading) ─────────────
    # ``load_skill`` / ``use_skill_tool`` are ALWAYS in the toolset (both
    # branches, normal and optimization runs alike): they are the stable
    # generic surface through which lazy-loaded skills and their bound
    # tools are reached.
    from app.services.agents.system_tool_registry import SKILL_DISPATCHER_TOOL_NAMES

    for dispatcher_bare in SKILL_DISPATCHER_TOOL_NAMES:
        allowed_tools.add(build_tool_name("utility", dispatcher_bare))

    # ── Progressive management-tool disclosure (O(1) context, both branches) ─
    # Management EXECUTION tools (``cc____``, bound to the cc-<module>
    # skills) are NEVER preloaded into the toolset: they load with their
    # module skill via ``load_skill`` and are invoked through
    # ``use_skill_tool``.  The constant meta tools (invoke_management_tool +
    # companions + human_intervene) stay always-injected for every agent
    # type — the stable progressive-disclosure surface.
    _management_names = SystemToolRegistry.get_management_tool_names()

    def _bare_of(canonical_or_raw: str) -> str:
        try:
            _server, _bare = parse_tool_name(canonical_or_raw)
            return _bare
        except ValueError:
            return canonical_or_raw

    resolved_tool_names_raw = {
        name for name in resolved_tool_names_raw if _bare_of(name) not in _management_names
    }
    allowed_tools = {
        name for name in allowed_tools if _bare_of(name) not in _management_names
    }
    for meta_name in sorted(SystemToolRegistry.get_meta_tool_names()):
        meta_tool = SystemToolRegistry.get(meta_name)
        if meta_tool is not None:
            allowed_tools.add(meta_tool.canonical_name)
        else:
            allowed_tools.add(build_tool_name("utility", meta_name))

    # ── Skill-bound tools: lazy (Phase 9) ──────────────────────────────────
    # Skill-bound MCP tools are removed from the preload above; they are
    # reached through ``load_skill`` (instructions + schemas) and invoked via
    # ``use_skill_tool`` with structural re-validation per call.
    # Management-category tools keep full advertisement (per-call user
    # authorization rides the management meta-tool, not a dispatcher).
    # Inherent skills auto-load on optimization/command runs; on normal runs
    # their (system) tools remain bound bare — direct invocation is the
    # intended path and is exempt from the dispatcher round-trip.
    existing_summary_names = {s.name for s in skills_summary}
    for inherent_id, inherent_name in get_inherent_skill_summaries_for(
        optimization_requested
    ):
        if inherent_name not in existing_summary_names:
            skills_summary.append(
                SkillSummary(id=inherent_id, name=inherent_name)
            )

    # ── Tool definitions (OpenAI format) ─────────────────────────────────────
    tool_definitions: list[dict[str, Any]] = []
    tool_name_map: dict[str, str] = {}

    mcp_tool_names = sorted(resolved_tool_names_raw)
    if mcp_tool_names:
        mcp_rows = await db.execute(
            select(McpTool).where(
                McpTool.name.in_(mcp_tool_names),
                McpTool.is_active.is_(True),
            )
        )
        for tool in mcp_rows.scalars().all():
            # Skip system tools — they are added via _SYSTEM_TOOL_SCHEMAS below
            if is_system_tool(tool.name):
                continue
            canonical_tool_name = _canonicalize_tool_identifier(tool.name)
            sanitized = canonical_tool_name.replace("____", "__")
            tool_name_map[sanitized] = canonical_tool_name
            tool_definitions.append(
                {
                    "type": "function",
                    "function": {
                        "name": sanitized,
                        "description": tool.description or f"Tool: {tool.name}",
                        "parameters": tool.input_schema or {"type": "object", "properties": {}},
                    },
                }
            )

    # Add decision tool schemas built from the System One definition
    # (decision tools have no mcp_tools row).
    from app.services.system_one.decision_tool_service import (
        UNAVAILABLE_TOOL_NOTE,
        build_input_schema,
        generate_tool_description,
    )

    for tool in sorted(decision_tools_resolved, key=lambda t: t.name):
        canonical_tool_name = build_tool_name("decision", tool.name)
        sanitized = canonical_tool_name.replace("____", "__")
        tool_name_map[sanitized] = canonical_tool_name
        description = generate_tool_description(tool)
        if tool.name in decision_unready_names:
            # Stub tool: permissive schema (input type unknown) + the
            # unavailable note so the model prefers NOT to call it and
            # reports the unavailability to the user instead.
            description = f"{description}\n\n{UNAVAILABLE_TOOL_NOTE}"
        tool_definitions.append(
            {
                "type": "function",
                "function": {
                    "name": sanitized,
                    "description": description,
                    "parameters": await build_input_schema(db, tool)
                    or {"type": "object", "properties": {}},
                },
            }
        )

    # Add system tool schemas only when they are explicitly present in allowed_tools.
    for tool_name in sorted(allowed_tools):
        try:
            server, bare_tool = parse_tool_name(tool_name)
        except ValueError:
            continue
        if server not in ("utility", "cc"):
            continue
        if bare_tool in SystemToolRegistry.get_names():
            schema = SystemToolRegistry.get_schema(bare_tool)
            if schema is not None:
                # FIX-20261101-000319: emit the CATEGORY-AWARE canonical name
                # (sanitised for OpenAI: ____ → __) and populate the
                # tool_name_map so the runtime restores canonical names on
                # dispatch — cc____ meta tools are first-class, not bare.
                registered = SystemToolRegistry.get(bare_tool)
                canonical_tool_name = registered.canonical_name
                sanitized = canonical_tool_name.replace("____", "__")
                schema = {
                    "type": "function",
                    "function": {
                        "name": sanitized,
                        "description": schema["function"]["description"],
                        "parameters": schema["function"]["parameters"],
                    },
                }
                tool_name_map[sanitized] = canonical_tool_name
                tool_definitions.append(schema)

    if allowed_agent_types:
        for target_slug in sorted(allowed_agent_types):
            target_meta = delegated_agent_type_metadata.get(target_slug, {})
            canonical_tool_name, definition = _build_agent_delegation_tool_definition(
                target_agent_type_slug=target_slug,
                target_description=target_meta.get("description"),
                target_input_type=str(target_meta.get("input_type") or "typed"),
                target_input_schema=target_meta.get("input_schema"),
            )
            allowed_tools.add(canonical_tool_name)
            sanitized = canonical_tool_name.replace("____", "__")
            tool_name_map[sanitized] = canonical_tool_name
            tool_definitions.append(definition)

    # ── Skill-scoped lazy tool disclosure ───────────────────────────────────
    # Tools bound (via skill_tool_bindings) to the agent's bound skills — plus
    # inherent-skill tools — are advertised BARE: name only, no description,
    # no parameter schema. Their usage contract loads with the skill via the
    # ``load_skill`` dispatcher tool, so the model never pays for schemas it
    # has not been taught to use, and never sees tools outside its loaded
    # skills' scope. Tools with no skill binding (role-granted orphans) stay
    # fully advertised for backward compatibility.
    from app.db.models.skills import SkillToolBinding
    from app.db.models.agents import AgentTypeSkillBinding
    from app.services.agents.builtin_skills import get_inherent_tool_names

    # Row-attribute access (NOT .scalars().all()): the audit instrumentation
    # wraps db.execute results in a non-iterable object, so follow the same
    # row-iteration pattern the working queries in this module use.
    # .all() via attribute delegation: the tenant-scoping audit proxy wraps
    # db.execute results and does not support direct iteration (for row in
    # result) — materialise to a list first.
    bound_skill_ids = [
        row.skill_id
        for row in (
            await db.execute(
                select(AgentTypeSkillBinding.skill_id).where(
                    AgentTypeSkillBinding.agent_type_id == agent_type.id
                )
            )
        ).all()
    ]

    skill_bound_names: set[str] = set()
    if bound_skill_ids:
        tool_rows = (
            await db.execute(
                select(SkillToolBinding.tool_id, McpTool.name)
                .join(McpTool, McpTool.id == SkillToolBinding.tool_id)
                .where(SkillToolBinding.skill_id.in_(bound_skill_ids))
            )
        ).all()
        for row in tool_rows:
            if row.name:
                skill_bound_names.add(row.name)
                skill_bound_names.add(row.name.replace("____", "__"))

    for bare_tool in get_inherent_tool_names():
        skill_bound_names.add(f"utility____{bare_tool}")
        skill_bound_names.add(f"utility__{bare_tool}")

    if skill_bound_names:
        for i, td in enumerate(tool_definitions):
            fn = td.get("function") or {}
            def_name = fn.get("name") or td.get("name") or ""
            if def_name in skill_bound_names:
                tool_definitions[i] = {
                    **td,
                    "function": {
                        **fn,
                        "description": "",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }

    # ── Binding content (pre-formatted for system instruction) ──────────────
    # Optimization mode REPLACES the business instruction/SOP/skills with the
    # mission, so the business SOP + MCP context are not built at all.
    sop_content: str | None = None
    if not is_optimization:
        sop_content = await _build_binding_content(agent_type, db)

    # ── MCP session context (pre-formatted for system instruction) ───────────
    mcp_session_context: str | None = None
    if agent_type.role_id and not is_optimization:
        mcp_session_context = await _build_mcp_session_context(agent_type.role_id, db)

    # ── Role MCP session map (for tool dispatch) ─────────────────────────────
    role_mcp_sessions: dict[str, dict[str, str]] = {}
    if agent_type.role_id:
        session_rows = await db.execute(
            select(McpSession.id, McpSession.server_id, McpSession.auth_type)
            .join(AgentRoleMcpSession, AgentRoleMcpSession.mcp_session_id == McpSession.id)
            .where(
                AgentRoleMcpSession.role_id == agent_type.role_id,
                McpSession.is_active.is_(True),
            )
        )
        for row in session_rows.all():
            role_mcp_sessions[str(row.server_id)] = {
                "session_id": str(row.id),
                "auth_type": row.auth_type.value,
            }

    # ── Resolve model_id / model_config_id ───────────────────────────────────
    # Normal runs: the agent's RUNTIME model (AgentType.model_id) + the config
    # that enables it. Command runs (``__command``, e.g. optimize-and-verify):
    # the workspace AUTHORING model — the same tenant-level model that authored
    # the implementation/optimized plan — with no fallback to the agent model.
    # Optimization conversations: the workspace OPTIMIZER model (explicit
    # ``optimizer_model_id`` else the authoring model) — NEVER the agent's
    # runtime model. A missing/unusable model fails closed (412) so the turn
    # surfaces the structured reason instead of running on the wrong model.
    model_id: str | None = agent_type.model_id
    model_config_id: uuid.UUID | None = None
    if is_optimization:
        from app.services.agents.optimizer_model_settings import (
            OptimizerModelNotConfigured,
            require_optimizer_model,
        )

        try:
            optimizer = await require_optimizer_model(db)
        except OptimizerModelNotConfigured as exc:
            raise HTTPException(
                status_code=412,
                detail={
                    "error": "optimizer_model_unavailable",
                    "reason_code": exc.reason_code,
                    "reason": exc.message,
                },
            ) from exc
        model_id = optimizer.model_id
        model_config_id = optimizer.model_config.id
    elif command_run:
        from app.services.agents.workflow_generation_settings import (
            AuthoringModelNotConfigured,
            require_authoring_model,
        )

        try:
            authoring = await require_authoring_model(db)
        except AuthoringModelNotConfigured as exc:
            raise HTTPException(
                status_code=412,
                detail={
                    "error": "authoring_model_unavailable",
                    "reason_code": exc.reason_code,
                    "reason": exc.message,
                },
            ) from exc
        model_id = authoring.model_id
        model_config_id = authoring.model_config.id
    elif model_id:
        mc_rows = await db.execute(select(ModelConfig))
        for mc in mc_rows.scalars().all():
            if model_id in (mc.enabled_models or []):
                model_config_id = mc.id
                break

    # Derive primary_sop_id from first SOP binding for backward compatibility
    derived_primary_sop_id: uuid.UUID | None = None
    if sop_content:
        # Try to extract from bindings
        try:
            from sqlalchemy import select as _select
            from app.db.models.agents import AgentTypeSopBinding

            first_sop_result = await db.execute(
                _select(AgentTypeSopBinding.sop_id)
                .where(AgentTypeSopBinding.agent_type_id == agent_type.id)
                .order_by(AgentTypeSopBinding.order)
                .limit(1)
            )
            first_sop_row = first_sop_result.one_or_none()
            if first_sop_row:
                derived_primary_sop_id = first_sop_row[0]
        except Exception:
            pass

    # ── Optimization mode: mission replaces the business instruction ────────
    system_instruction = agent_type.system_instruction
    optimization_block: OptimizationContextBlock | None = None
    if is_optimization:
        from app.services.agents.optimization_mode import (
            OPTIMIZATION_MODE,
            compose_optimization_mission,
        )

        system_instruction = await compose_optimization_mission(
            db, agent_type_id=agent_type.id
        )
        # Phase 9 (lazy tool loading): optimization conversations AUTO-LOAD
        # the inherent skills — their full instructions ride the mission so
        # load_skill is unnecessary in optimization mode (the tool schemas
        # are already preloaded for these turns via skills_auto_loaded).
        from app.services.agents.builtin_skills import (
            SELF_CONTEXT_SKILL_NAME,
            WORKFLOW_OPTIMIZATION_SKILL_NAME,
            get_inherent_skill_instructions,
        )

        _skill_blocks = [
            f"## Loaded skill: {_name}\n\n{get_inherent_skill_instructions(_name)}"
            for _name in (WORKFLOW_OPTIMIZATION_SKILL_NAME, SELF_CONTEXT_SKILL_NAME)
            if get_inherent_skill_instructions(_name)
        ]
        if _skill_blocks:
            system_instruction = "\n\n".join(
                [system_instruction, *_skill_blocks]
            )
        optimization_block = OptimizationContextBlock(
            mode=OPTIMIZATION_MODE,
            subject_agent_type_id=agent_type.id,
            subject_name=subject_name,
            replay_only=True,
        )

    # ── Resolved contract snapshot (task 3.1) ────────────────────────────────
    # Optimization-mode turns carry no data-type contract (markdown, mission
    # only) — the block is omitted there and the aliases stay as before.
    contract_snapshot = None
    contract_block: dict[str, Any] | None = None
    output_json_schema: dict | None = None
    output_schema_prompt: str | None = None
    if not is_optimization:
        child_data_types = await _resolve_child_data_types(
            db,
            [
                pk
                for pk in (
                    agent_type.output_data_type_id,
                    agent_type.input_data_type_id,
                )
                if pk
            ],
        )
        contract_snapshot = build_contract_snapshot(
            stored_result_type=agent_type.output_type,
            input_type=agent_type.input_type,
            input_data_type=(
                agent_type.input_data_type
                if agent_type.input_data_type_id
                else None
            ),
            output_data_type=(
                agent_type.output_data_type
                if agent_type.output_data_type_id
                else None
            ),
            input_schema=agent_type.input_schema,
            output_schema=agent_type.output_schema,
            child_data_types=child_data_types,
        )
        contract_block = contract_snapshot.as_dict()
        # Deprecated aliases derive from the snapshot (contract module is the
        # single schema origin). Structured output / prompt apply only to the
        # enforced typed contract.
        output_json_schema, output_schema_prompt = _output_contract_aliases(
            contract_snapshot
        )

    return AgentContextResponse(
        agent_type_id=agent_type.id,
        system_instruction=system_instruction,
        model_id=model_id,
        model_config_id=model_config_id,
        role_id=agent_type.role_id,
        role_name=role_name,
        identity_name=identity_name,
        # Optimization turns are shaped as conversational turns: no typed input
        # validation and no structured-output contract — the mission is the only
        # instruction and replies are free text for the operator.
        input_type="conversation" if is_optimization else agent_type.input_type.value,
        output_type="auto" if is_optimization else agent_type.output_type.value,
        output_schema=None if is_optimization else agent_type.output_schema,
        output_data_type_id=(
            None
            if is_optimization
            else (
                str(agent_type.output_data_type_id)
                if agent_type.output_data_type_id
                else None
            )
        ),
        output_data_type_name=(
            None
            if is_optimization
            else (
                agent_type.output_data_type.name
                if agent_type.output_data_type_id
                and hasattr(agent_type, "output_data_type")
                and agent_type.output_data_type
                else None
            )
        ),
        output_schema_prompt=None if is_optimization else output_schema_prompt,
        output_json_schema=None if is_optimization else output_json_schema,
        **({"contract": contract_block} if contract_block is not None else {}),
        primary_sop_id=derived_primary_sop_id,
        is_active=agent_type.is_active,
        identity_role_valid=identity_role_valid,
        allowed_tools=sorted(allowed_tools),
        sop_content=sop_content,
        mcp_session_context=mcp_session_context,
        tool_definitions=tool_definitions,
        tool_name_map=tool_name_map,
        role_mcp_sessions=role_mcp_sessions,
        allowed_agent_types=sorted(allowed_agent_types),
        bound_sop_ids=bound_sop_ids_list,
        bound_skill_ids=bound_skill_ids_list,
        sops=sops_summary,
        skills=skills_summary,
        guardrail_policy={
            "policy_snapshot_id": str(agent_type.id),
            "max_iterations": agent_type.guardrail_max_iterations,
            "max_delegation_depth": agent_type.guardrail_max_delegation_depth,
            "max_delegated_steps": agent_type.guardrail_max_delegated_steps,
            "execution_timeout_seconds": agent_type.guardrail_execution_timeout_seconds,
            "token_budget": agent_type.guardrail_token_budget,
            "token_enforcement_mode": agent_type.guardrail_token_enforcement_mode.value,
            "token_fallback_mode": agent_type.guardrail_token_fallback_mode.value,
            "conversational_token_visibility_mode": agent_type.guardrail_conversational_token_visibility_mode.value,
            "conversational_continuation_policy": agent_type.guardrail_conversational_continuation_policy.value,
        },
        **({"optimization": optimization_block} if is_optimization else {}),
    )


def _is_lazy_skill_bound_tool(tool_identifier: str) -> bool:
    """True for an MCP tool hidden from preload by skill-scoped lazy loading.

    ``utility`` (inherent + dispatcher tools, always preloaded by name),
    ``agent`` (delegation targets) and ``decision`` (virtual, schema built
    from its questions) are exempt.  ``cc`` management META tools keep their
    always-injected progressive-disclosure surface; ``cc`` EXECUTION tools
    load with their ``cc-<module>`` skill via ``load_skill`` /
    ``use_skill_tool`` and are never preloaded.  Every other namespace is a
    skill-bound MCP tool — also lazy.
    """
    try:
        server, bare = parse_tool_name(tool_identifier)
    except ValueError:
        return False
    if server in ("utility", "agent", "decision"):
        return False
    if server == "cc":
        return bare not in SystemToolRegistry.get_meta_tool_names()
    return True


def _canonicalize_tool_identifier(tool_identifier: str) -> str:
    """Normalize legacy and display formats to canonical ``server____tool`` form."""
    if tool_identifier.startswith("utility____"):
        return tool_identifier

    if is_system_tool(tool_identifier):
        try:
            server, tool = parse_tool_name(tool_identifier)
            return build_tool_name(server, tool)
        except ValueError:
            return build_tool_name("utility", tool_identifier)

    try:
        server, tool = parse_tool_name(tool_identifier)
        return build_tool_name(server, tool)
    except ValueError:
        if "/" in tool_identifier:
            server, tool = tool_identifier.split("/", 1)
            return build_tool_name(server, tool)
        return tool_identifier


@InternalAgentDataRouter.get(
    "/model-configs/{model_config_id}",
    response_model=ModelConfigResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Return model configuration with decrypted credentials",
)
async def get_model_config(
    model_config_id: uuid.UUID,
    db: DbSession,
) -> ModelConfigResponse:
    """Return model configuration with decrypted API credentials.

    Credentials are decrypted at request time. Callers must use the key
    immediately and must not cache or log it.
    """
    from app.core.credential_vault import get_vault
    from app.core.secret_registry import build_secret_context
    from app.db.models.agents import ModelConfig

    config = await db.get(ModelConfig, model_config_id)
    if config is None:
        raise HTTPException(
            status_code=404, detail=f"ModelConfig {model_config_id} not found"
        )

    api_key: str | None = None
    if config.encrypted_api_key:
        try:
            vault = get_vault()
            decrypted = await vault.decrypt_scoped(
                config.encrypted_api_key,
                build_secret_context(
                    "model_configs",
                    "encrypted_api_key",
                    config.id,
                    config.tenant_id,
                ),
                db,
            )
            parsed = json.loads(decrypted)
            api_key = parsed.get("api_key")
        except Exception as exc:
            logger.error(
                "Failed to decrypt api_key for ModelConfig %s: %s", model_config_id, exc
            )
            raise HTTPException(
                status_code=500, detail="Failed to decrypt model credentials"
            )

    return ModelConfigResponse(
        id=config.id,
        display_name=config.display_name,
        provider_type=config.provider_type.value,
        api_base_url=config.api_base_url,
        api_key=api_key,
        enabled_models=config.enabled_models or [],
    )


# ── Pre-execution availability preflight (Phase 3.10) ─────────────────────────


class PreflightAvailabilityInternalRequest(BaseModel):
    """Internal request body for the pre-execution availability check.

    The Agent Runtime data client populates this from the resolved
    ``ModelConfig.id`` (when known) and the provider-scoped model name.
    """

    model_id: str
    vendor_model_config_id: uuid.UUID | None = None


class PreflightAvailabilityInternalResponse(BaseModel):
    """Internal response body for the pre-execution availability check."""

    allowed: bool
    reason: str | None = None
    disabled_reason: str | None = None
    blocked_by: str | None = None


@InternalAgentDataRouter.post(
    "/preflight/availability",
    response_model=PreflightAvailabilityInternalResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Pre-execution availability check for Agent Runtime",
)
async def preflight_availability(
    body: PreflightAvailabilityInternalRequest,
    db: DbSession,
) -> PreflightAvailabilityInternalResponse:
    """Return an allow/deny verdict for the supplied model.

    Called by Agent Runtime before dispatching any agent execution; on
    deny the runtime records the reason in an execution log event and
    blocks dispatch with ``AgentJob.termination_category`` of
    ``model_disabled`` or ``vendor_disabled``.
    """
    from app.services.control_center.model_availability_service import (
        ModelAvailabilityService,
    )

    service = ModelAvailabilityService()
    outcome = await service.check_availability(
        db,
        model_name=body.model_id,
        vendor_config_id=body.vendor_model_config_id,
    )
    return PreflightAvailabilityInternalResponse(
        allowed=outcome.allowed,
        reason=outcome.reason,
        disabled_reason=(
            outcome.disabled_reason.value if outcome.disabled_reason else None
        ),
        blocked_by=outcome.blocked_by,
    )


async def _get_agent_identity_jwt(
    agent_type: "AgentType", db: DbSession
) -> str | None:
    """Retrieve the decrypted access token for the agent identity bound to an AgentType.
    
    Automatically refreshes the token if it is expired or expiring within 5 minutes.
    Returns None if the identity has no token, refresh fails, or decryption fails.
    """
    from datetime import datetime, timezone
    from app.db.models.agents import AgentIdentity
    from app.core.credential_vault import get_vault
    from app.services.token_refresh import (
        check_token_expiration,
        refresh_oauth_token,
        TokenRefreshError,
    )
    
    if not agent_type.identity_id:
        logger.debug("AgentType %s has no identity_id", agent_type.id)
        return None

    identity = await db.get(AgentIdentity, agent_type.identity_id)
    if not identity:
        logger.debug("AgentIdentity %s not found", agent_type.identity_id)
        return None

    # Check if token needs refresh BEFORE decrypting
    try:
        if await check_token_expiration(identity.id, db):
            logger.info(
                "Agent identity %s token expired or expiring soon, refreshing...",
                identity.id,
            )
            try:
                await refresh_oauth_token(identity.id, db)
                await db.commit()
                await db.refresh(identity)
            except TokenRefreshError as exc:
                logger.error(
                    "Token refresh failed for agent identity %s: %s",
                    identity.id,
                    exc,
                )
                return None
    except Exception as exc:
        logger.warning("Failed to check token expiration: %s", exc)
        # Continue anyway - try to use existing token

    if not identity.access_token:
        logger.debug("Identity %s has no access_token", identity.id)
        return None

    try:
        vault = get_vault()
        from app.core.secret_registry import build_secret_context

        decrypted = await vault.decrypt_scoped(
            identity.access_token,
            build_secret_context(
                "agent_identities",
                "access_token",
                identity.id,
                identity.tenant_id,
            ),
            db,
        )
        return decrypted
    except Exception as exc:
        logger.warning("Failed to decrypt agent identity token: %s", redact_text(str(exc)))
        return None


@InternalAgentDataRouter.get(
    "/mcp-sessions/{server_slug}",
    response_model=McpSessionResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Return MCP session data for Communication Hub tool routing",
)
async def get_mcp_session_for_tool_routing(
    server_slug: str,
    agent_type_id: uuid.UUID,
    session_id: uuid.UUID,
    db: DbSession,
) -> McpSessionResponse:
    """Return MCP session details for Communication Hub to route tool calls.
    
    MCP sessions are associated with Agent Roles, not users. The flow is:
    AgentJob → AgentType → AgentRole → AgentRoleMcpSession → McpSession
    
    Args:
        server_slug: MCP server slug (e.g., "supabase", "hello-world")
        agent_type_id: Agent type ID to find the role
        session_id: Agent job session ID for validation
        db: Database session
        
    Returns:
        MCP session data with server URL and auth headers for the agent role
        
    Raises:
        HTTPException: 404 if server, agent type, role, or MCP session not found
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    
    from app.db.models.agents import AgentJob, AgentType, AgentRoleMcpSession
    from app.db.models.mcp_hub import McpServer, McpSession
    from app.services.mcp.oauth_secret import decrypt_session_credentials
    
    # 1. Validate that the session exists (for logging/debugging)
    agent_job = await db.get(AgentJob, session_id)
    if agent_job is None:
        raise HTTPException(
            status_code=404, 
            detail=f"Agent session {session_id} not found"
        )
    
    # 2. Get the agent type to find its role
    agent_type = await db.get(AgentType, agent_type_id)
    if agent_type is None:
        raise HTTPException(
            status_code=404,
            detail=f"AgentType {agent_type_id} not found"
        )
    
    if agent_type.role_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"AgentType '{agent_type.name}' has no associated role"
        )
    
    if agent_type.role_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"AgentType '{agent_type.name}' has no associated role"
        )
    
    role_id = agent_type.role_id
    
    # 3. Find MCP server by slug
    result = await db.execute(
        select(McpServer)
        .where(McpServer.slug == server_slug)
    )
    server = result.scalar_one_or_none()
    
    if server is None:
        raise HTTPException(
            status_code=404,
            detail=f"MCP server '{server_slug}' not found"
        )
    
    # 4. Find the MCP session assigned to this role for this server
    result = await db.execute(
        select(AgentRoleMcpSession)
        .where(AgentRoleMcpSession.role_id == role_id)
        .where(AgentRoleMcpSession.server_id == server.id)
        .options(selectinload(AgentRoleMcpSession.mcp_session))
    )
    role_mcp_session = result.scalar_one_or_none()
    
    if role_mcp_session is None:
        raise HTTPException(
            status_code=404,
            detail=f"No MCP session assigned to role {role_id} for server '{server_slug}'"
        )
    
    mcp_session = role_mcp_session.mcp_session
    
    mcp_session = role_mcp_session.mcp_session
    
    # 5. Build response with server URL and auth headers
    server_base_url = server.base_url or f"http://localhost:3000/{server_slug}"
    auth_headers: dict[str, str] = {}
    
    # Handle passthrough sessions: use agent identity JWT
    if mcp_session.auth_type == McpSessionAuthType.passthrough:
        logger.info(
            "Passthrough session detected for server '%s', attempting to get agent identity JWT...",
            server_slug,
        )
        # Get agent identity JWT for passthrough sessions
        agent_jwt = await _get_agent_identity_jwt(agent_type, db)
        if agent_jwt:
            auth_headers["Authorization"] = f"Bearer {agent_jwt}"
            token_preview = f"{agent_jwt[:30]}...{agent_jwt[-10:]}" if len(agent_jwt) > 50 else f"{agent_jwt[:40]}..."
            logger.info(
                "Passthrough session for server '%s': using agent identity JWT (preview: %s)",
                server_slug,
                token_preview,
            )
        else:
            logger.warning(
                "Passthrough session for server '%s' but no agent identity JWT available (identity_id=%s)",
                server_slug,
                agent_type.identity_id,
            )
    # Decrypt credentials if present (for non-passthrough sessions)
    elif mcp_session.encrypted_credentials:
        try:
            decrypted_creds = await decrypt_session_credentials(
                mcp_session.id,
                mcp_session.encrypted_credentials,
                server.tenant_id,
                db,
            )
            creds_dict = json.loads(decrypted_creds)
            
            # Build auth headers based on auth_type
            if mcp_session.auth_type.value == "api_key":
                # Assume API key in Authorization header
                api_key = creds_dict.get("api_key", "")
                if api_key:
                    auth_headers["Authorization"] = f"Bearer {api_key}"
            elif mcp_session.auth_type.value == "basic_auth":
                import base64
                username = creds_dict.get("username", "")
                password = creds_dict.get("password", "")
                credentials = base64.b64encode(f"{username}:{password}".encode()).decode()
                auth_headers["Authorization"] = f"Basic {credentials}"
            elif mcp_session.auth_type.value == "oauth2":
                # OAuth2: use access_token from stored credentials
                access_token = creds_dict.get("access_token", "")
                logger.info(
                    "OAuth2 credentials for server '%s': has_access_token=%s",
                    server_slug,
                    bool(access_token),
                )
                if access_token:
                    auth_headers["Authorization"] = f"Bearer {access_token}"
                else:
                    logger.warning(
                        "OAuth2 session for server '%s' has no access_token in credentials",
                        server_slug,
                    )
            # passthrough auth type: no credentials needed, auth_headers remains empty
            
        except Exception as exc:
            logger.error(
                "Failed to decrypt credentials for MCP session %s: %s",
                mcp_session.id,
                exc
            )
            # Continue without credentials - some sessions may not need them
    
    # Log what we're returning for debugging
    auth_header_preview = ""
    if "Authorization" in auth_headers:
        auth_value = auth_headers["Authorization"]
        # Mask sensitive token data
        if len(auth_value) > 50:
            auth_header_preview = f"{auth_value[:30]}...{auth_value[-10:]}"
        else:
            auth_header_preview = f"{auth_value[:20]}..."
    
    logger.info(
        "MCP session data for server '%s': session_id=%s auth_type=%s has_auth_header=%s auth_preview=%s",
        server_slug,
        mcp_session.id,
        mcp_session.auth_type.value,
        "Authorization" in auth_headers,
        auth_header_preview if auth_headers else "N/A",
    )
    
    return McpSessionResponse(
        session_id=mcp_session.id,
        server_id=server.id,
        server_base_url=server_base_url,
        auth_headers=auth_headers,
        auth_type=mcp_session.auth_type.value,
    )


# ── Internal helpers ──────────────────────────────────────────────────────────


class _RoleSopShim:
    """Minimal binding-shaped wrapper for a role-granted SOP (order-stable)."""

    def __init__(self, sop: Any, order: int) -> None:
        self.sop = sop
        self.order = order


async def _build_binding_content(agent_type: Any, db: Any) -> str | None:
    """Load bound SOPs and skills for an agent type and format as ordered instruction text.

    Merges SOP and skill bindings sorted by ``order``, then formats each as
    context for the system instruction. Returns None when no bindings exist.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.db.models.agents import (
        AgentRoleSkill,
        AgentRoleSOP,
        AgentTypeSopBinding,
        AgentTypeSkillBinding,
    )
    from app.db.models.skills import Sop, Skill

    try:
        # Load SOP bindings with their SOP relationships
        sop_result = await db.execute(
            select(AgentTypeSopBinding)
            .where(AgentTypeSopBinding.agent_type_id == agent_type.id)
            .options(selectinload(AgentTypeSopBinding.sop))
            .order_by(AgentTypeSopBinding.order)
        )
        sop_bindings = list(sop_result.scalars().all())
        seen_sop_ids = {b.sop_id for b in sop_bindings if b.sop}

        # Role-granted SOPs are also injected (the assistant's routing SOP is
        # role-granted, not directly bound — role→SOP is the standard path).
        if agent_type.role_id:
            role_sop_result = await db.execute(
                select(Sop)
                .join(AgentRoleSOP, AgentRoleSOP.sop_id == Sop.id)
                .where(AgentRoleSOP.role_id == agent_type.role_id)
                .options(selectinload(Sop.steps))
            )
            for offset, role_sop in enumerate(role_sop_result.scalars().all()):
                if role_sop.id in seen_sop_ids:
                    continue
                seen_sop_ids.add(role_sop.id)
                sop_bindings.append(
                    _RoleSopShim(role_sop, 5_000 + offset)
                )

        # Load Skill bindings with their Skill relationships
        skill_result = await db.execute(
            select(AgentTypeSkillBinding)
            .where(AgentTypeSkillBinding.agent_type_id == agent_type.id)
            .options(selectinload(AgentTypeSkillBinding.skill))
            .order_by(AgentTypeSkillBinding.order)
        )
        skill_bindings = list(skill_result.scalars().all())

        # NOTE: no early return when there are no DB bindings — the inherent
        # skills catalog below must still be emitted (every agent can
        # load_skill its inherent skills).

        # Build ordered entries with type prefix for sorting
        entries: list[tuple[int, str, str]] = []  # (order, type_prefix, formatted_text)

        for binding in sop_bindings:
            sop = binding.sop
            if not sop:
                continue
            lines: list[str] = [f"Follow this SOP to complete the task: {sop.name}"]
            if sop.description:
                lines.append(f"Description: {sop.description}")
            if sop.instructions:
                lines.append(f"Instructions: {sop.instructions}")
            # Load steps
            sop_with_steps = await db.execute(
                select(Sop)
                .where(Sop.id == sop.id)
                .options(selectinload(Sop.steps))
            )
            sop_full = sop_with_steps.scalar_one_or_none()
            if sop_full and sop_full.steps:
                lines.append("Steps:")
                for step in sorted(sop_full.steps, key=lambda s: s.order):
                    step_text = f"  {step.order + 1}."
                    if step.name:
                        step_text += f" {step.name}"
                    if step.description:
                        step_text += f": {step.description}"
                    lines.append(step_text)
            entries.append((binding.order, "sop", "\n".join(lines)))

        catalog: list[tuple[str, str]] = []  # (skill_name, description)
        for binding in skill_bindings:
            skill = binding.skill
            if not skill:
                continue
            catalog.append((skill.name, skill.description or ""))
            # Phase 9 (lazy tool loading): skill sections are SUMMARIES only.
            # Full instructions and bound tool schemas load on demand via the
            # load_skill tool — they are no longer injected here.
            summary = f"[Skill: {skill.name}"
            if skill.description:
                summary += f" — {skill.description}"
            summary += (
                f'. Call load_skill with skill "{skill.name}" to load its '
                "instructions and tools, then use use_skill_tool to invoke "
                "them.]"
            )
            entries.append((binding.order, "skill", summary))

        # Role-granted skills and role-SOP step skills join the catalog too —
        # they are loadable via load_skill (role → SOP → skill visibility),
        # mirroring the skills_summary the context build resolves.
        if agent_type.role_id:
            from app.db.models.skills import SopStep, SopStepType

            role_skill_rows = await db.execute(
                select(Skill.name, Skill.description)
                .join(AgentRoleSkill, AgentRoleSkill.skill_id == Skill.id)
                .where(AgentRoleSkill.role_id == agent_type.role_id)
            )
            for s_name, s_desc in role_skill_rows.fetchall():
                catalog.append((s_name, s_desc or ""))
            step_skill_rows = await db.execute(
                select(Skill.name, Skill.description)
                .join(SopStep, SopStep.skill_id == Skill.id)
                .join(AgentRoleSOP, AgentRoleSOP.sop_id == SopStep.sop_id)
                .where(
                    AgentRoleSOP.role_id == agent_type.role_id,
                    SopStep.step_type == SopStepType.skill_invocation,
                    SopStep.skill_id.isnot(None),
                )
            )
            for s_name, s_desc in step_skill_rows.fetchall():
                catalog.append((s_name, s_desc or ""))

        # Skills catalog: every bound skill + the inherent skills (available
        # to every agent), one summary line each. SOP content stays FULL —
        # procedures are injected, capabilities (skills) are lazy.
        from app.services.agents.builtin_skills import INHERENT_SKILL_DEFINITIONS

        # Dedupe (direct bindings, role grants and SOP steps can overlap).
        catalog = list(dict.fromkeys(catalog))

        existing_catalog_names = {name for name, _ in catalog}
        for definition in INHERENT_SKILL_DEFINITIONS:
            if definition.name not in existing_catalog_names:
                catalog.append((definition.name, definition.description or ""))
        if catalog:
            catalog_lines: list[str] = [
                "## Skills available via the load_skill tool",
                "",
                "Your skills are NOT preloaded. To use a skill's instructions "
                "and its tools, call load_skill with its name — the response "
                "includes the full usage contract AND the schemas of the "
                "tools bound to that skill. Invoke those tools through "
                "use_skill_tool (pass the skill name, the exact tool name and "
                "its arguments). IMPORTANT: a skill-bound tool is not in your "
                "toolset before its skill is loaded — never call it directly. "
                "Tools of the inherent skills that are already bound in your "
                "toolset are called directly by name.",
                "",
            ]
            for name, description in catalog:
                line = f"- {name}"
                if description:
                    line += f" — {description}"
                catalog_lines.append(line)
            entries.append((10_000, "skill_catalog", "\n".join(catalog_lines)))

        # Sort by order, then by type for deterministic ordering
        entries.sort(key=lambda e: (e[0], e[1]))

        # Merge into single content block
        content_parts: list[str] = []
        for order, typ, text in entries:
            content_parts.append(f"[Step {order}] ({typ.upper()})\n{text}")

        if not content_parts:
            return None
        return "\n\n---\n\n".join(content_parts)

    except Exception as exc:
        logger.warning(
            "Failed to build binding content for agent_type=%s: %s",
            agent_type.id,
            exc,
        )
        return None


async def _build_mcp_session_context(role_id: uuid.UUID, db: Any) -> str | None:
    """Load MCP sessions for a role and format as context text."""
    from sqlalchemy import select

    from app.db.models.agents import AgentRoleMcpSession
    from app.db.models.mcp_hub import McpServer, McpSession

    try:
        result = await db.execute(
            select(McpSession, McpServer)
            .join(AgentRoleMcpSession, AgentRoleMcpSession.mcp_session_id == McpSession.id)
            .join(McpServer, McpServer.id == McpSession.server_id)
            .where(AgentRoleMcpSession.role_id == role_id)
            .where(McpSession.is_active.is_(True))
            .order_by(McpServer.name, McpSession.name)
        )
        pairs = list(result.all())
        if not pairs:
            return None

        lines: list[str] = [
            "## Available MCP Resources",
            "",
            "You have access to the following MCP connectors with pre-configured sessions:",
            "",
        ]
        for session, server in pairs:
            lines.append(f"### {server.name} ({server.slug})")
            if session.description:
                lines.append(f"Description: {session.description}")
            if session.credential_config:
                cfg = session.credential_config
                if isinstance(cfg, dict) and cfg.get("parameters"):
                    lines.append("Pre-configured parameters:")
                    for k, v in cfg["parameters"].items():
                        lines.append(f"  - {k}: {v}")
            if session.identity_binding:
                binding = session.identity_binding
                if isinstance(binding, dict):
                    if binding.get("project_id"):
                        lines.append(f"Project ID: {binding['project_id']}")
                    if binding.get("region"):
                        lines.append(f"Region: {binding['region']}")
                    if binding.get("environment"):
                        lines.append(f"Environment: {binding['environment']}")
            lines.append(f"Authentication: {session.auth_type.value}")
            lines.append(f"Status: Active")
            lines.append("")

        lines.append(
            "**Note:** You have valid authentication for these connectors. "
            "Use the associated tools directly - credentials are handled automatically."
        )
        return "\n".join(lines)
    except Exception as exc:
        logger.warning("Failed to build MCP session context for role %s: %s", role_id, exc)
        return None
