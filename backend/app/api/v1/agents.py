"""Agent management API routers: AgentRole, AgentIdentity, AgentJob, AgentType, AgentInstance, ModelConfig."""
import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import authorize_identity, get_current_claims, require_permission
from app.core.resource_types import RT_AGENT
from app.middleware.auth import validate_raw_token
from app.db.models.agents import (
    AgentPlan,
    AgentIdentity,
    AgentIdentityKind,
    AgentInstance,
    AgentInputType,
    AgentJob,
    AgentJobStatus,
    AgentOutputType,
    AgentType,
    AgentTypeSkillBinding,
    AgentTypeSopBinding,
)
from app.db.models.agent_data_type import AgentDataType
from app.db.models.sop_recursion_validation_check import SopRecursionCheckContext
from app.db.session import DbSession
from app.schemas.agent_type_bindings import (
    BindingConflictFailureDetail,
    BindingError,
    BindingResourceType,
    BindingRule,
    BindingValidationFailureDetail,
)
from app.schemas.agents import (
    AgentIdentityCreate,
    AgentIdentityOAuthAuthorizeResponse,
    AgentIdentityRead,
    AgentIdentityUpdate,
    AgentInstanceRead,
    AgentJobCreate,
    AgentJobRead,
    AgentJobStatusRead,
    AgentOptimizeRequest,
    AgentRoleAssignment,
    AgentRoleCreate,
    AgentRoleIdentityAssignment,
    AgentRoleRead,
    AgentRoleUpdate,
    AgentTypeCreate,
    AgentTypeRead,
    AgentTypeUpdate,
    ExecutionLogEntryRead,
    ExecutionLogRead,
    ModelAvailabilityUpdate,
    ModelAvailabilityVendorRead,
    ModelConfigCreate,
    ModelConfigRead,
    ModelConfigUpdate,
    ModelUsageGuardrailLimitCreate,
    ModelUsageGuardrailLimitRead,
    ModelUsageGuardrailLimitUpdate,
    ModelUsagePostureRead,
    OptimizationGateRead,
    PreflightAvailabilityRequest,
    PreflightAvailabilityResponse,
    RuntimeTerminalJobPurgeRead,
    RuntimeTerminateRequest,
    RuntimeTopologyEdgeRead,
    RuntimeTopologyNodeRead,
    RuntimeTopologyRead,
    TerminationCascadeOutcomeRead,
    TerminationRequestRead,
    ToolCallRouteRead,
    VendorDisabledUpdate,
    WorkflowGenerationModelConfigRead,
    WorkflowGenerationModelConfigUpdate,
    WorkflowGenerationModelOption,
    AssistantModelConfigRead,
    AssistantModelConfigUpdate,
)
from app.services.agents.agent_type_service import AgentTypeService
from app.services.agents.binding_validation import (
    enforce_agent_type_binding_guard,
    populate_agent_type_credential_views,
    validate_bindings,
)
from app.services.agents.guardrails import PLATFORM_DEFAULT_MAX_DELEGATION_DEPTH
from app.services.agents.identity_service import (
    AgentIdentityConflictError,
    AgentIdentityKindError,
    AgentIdentityNotFoundError,
    AgentIdentityService,
    AgentOAuthError,
)
from app.services.agents.instance_manager import AgentInstanceManager
from app.services.agents.model_config_service import (
    ModelConfigConflictError,
    ModelConfigNotFoundError,
    ModelConfigService,
)
from app.services.agents.permission_manager import get_shared_permission_manager
from app.services.agents.plan_generation_service import PlanGenerationService
from app.services.agents.optimized_plan_service import OptimizedPlanService
from app.services.agents.role_service import (
    AgentRoleConflictError,
    AgentRoleNotFoundError,
    AgentRoleService,
)
from app.services.agents.session_service import AgentSessionService
from app.services.agents.optimizer_model_settings import (
    get_optimizer_model_id,
    get_optimizer_model_state,
    set_optimizer_model_id,
)
from app.services.agents.system_tool_registry import SystemToolRegistry
from app.services.agents.tool_naming import build_tool_name, is_system_tool
from app.services.agents.workflow_generation_settings import (
    get_workflow_generation_model_id,
    set_workflow_generation_model_id,
)
from app.schemas.optimizer import (
    OptimizerModelConfigRead,
    OptimizerModelConfigUpdate,
    OptimizerModelOptionRead,
)
from app.services.control_center.model_availability_service import (
    ModelAvailabilityService,
)
from app.services.control_center.model_usage_guardrail_service import (
    ModelGuardrailDuplicatePeriodError,
    ModelGuardrailModelNotFoundError,
    ModelUsageGuardrailService,
)
from app.services.control_center.recursion_validation_service import (
    RecursionValidationError,
    get_recursion_validation_service,
)
from app.services.control_center.runtime_topology_controller import RuntimeTopologyController
from app.services.control_center.termination_orchestrator import (
    TerminationDeniedError,
    TerminationOrchestrator,
)
from app.services.gateway.lifecycle_handler import AgentAuthError, GatewayLifecycleHandler

logger = logging.getLogger(__name__)

# Shared service singletons (stateless; safe for app-level reuse)
_role_service = AgentRoleService()
_identity_service = AgentIdentityService()
_session_service = AgentSessionService()
_permission_manager = get_shared_permission_manager()
_model_config_service = ModelConfigService()
_model_usage_guardrail_service = ModelUsageGuardrailService()
_model_availability_service = ModelAvailabilityService()
_runtime_topology_controller = RuntimeTopologyController()
_termination_orchestrator = TerminationOrchestrator()
_lifecycle_handler = GatewayLifecycleHandler()
_plan_generation_service = PlanGenerationService()
_optimized_plan_service = OptimizedPlanService()
_agent_type_service = AgentTypeService()

# Wire the permission manager into the role service so it can invalidate the cache
_role_service._permission_manager = _permission_manager

AgentRoleRouter = APIRouter(prefix="/agents/roles", tags=["Agents"])
AgentIdentityRouter = APIRouter(prefix="/agents/identities", tags=["Agents"])
AgentOAuthRouter = APIRouter(prefix="/agents", tags=["Agents"])
AgentJobRouter = APIRouter(prefix="/agents/sessions", tags=["Agents"])
AgentTypeRouter = APIRouter(prefix="/agents/types", tags=["Agents"])
AgentInstanceRouter = APIRouter(prefix="/agents/instances", tags=["Agents"])
ModelConfigRouter = APIRouter(prefix="/agents/model-configs", tags=["Agents"])
ModelUsageGuardrailRouter = APIRouter(prefix="/agents/guardrails", tags=["Agents"])
ModelAvailabilityRouter = APIRouter(prefix="/agents", tags=["Agents"])
RuntimeControlRouter = APIRouter(prefix="/agents/runtime", tags=["Agents"])


# ── Agent Role Endpoints ───────────────────────────────────────────────────────


@AgentRoleRouter.get("", response_model=list[AgentRoleRead])
async def list_agent_roles(
    db: DbSession,
    request: Request,
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[AgentRoleRead]:
    roles = await _role_service.list_roles(db, limit=limit, offset=offset)
    # Built-in components are invisible by default (cc-assistant-sop-role-
    # permission): the cc-assistant role needs control_center read to show.
    from app.api.deps import filter_builtin_rows, visible_builtin_kinds

    kinds = await visible_builtin_kinds(request, db)
    return [AgentRoleRead.model_validate(r) for r in filter_builtin_rows(roles, kinds)]


@AgentRoleRouter.post("", response_model=AgentRoleRead, status_code=status.HTTP_201_CREATED)
async def create_agent_role(
    body: AgentRoleCreate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "create")),
) -> AgentRoleRead:
    role = await _role_service.create_role(
        name=body.name,
        description=body.description,
        sop_ids=body.sop_ids,
        skill_ids=body.skill_ids,
        db=db,
    )
    return AgentRoleRead.model_validate(role)


@AgentRoleRouter.get("/{role_id}", response_model=AgentRoleRead)
async def get_agent_role(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AgentRoleRead:
    try:
        role = await _role_service.get_role(role_id, db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return AgentRoleRead.model_validate(role)


@AgentRoleRouter.put("/{role_id}", response_model=AgentRoleRead)
async def update_agent_role(
    role_id: uuid.UUID,
    body: AgentRoleUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentRoleRead:
    try:
        role = await _role_service.update_role(
            role_id=role_id,
            name=body.name,
            description=body.description,
            sop_ids=body.sop_ids,
            skill_ids=body.skill_ids,
            db=db,
        )
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return AgentRoleRead.model_validate(role)


@AgentRoleRouter.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_role(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> None:
    try:
        await _role_service.delete_role(role_id, db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except AgentRoleConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@AgentRoleRouter.get("/{role_id}/mcp-tools", response_model=list[str])
async def get_role_mcp_tools(
    role_id: uuid.UUID,
    db: DbSession,
    skill_ids: str | None = None,  # Comma-separated UUIDs for preview
    sop_ids: str | None = None,     # Comma-separated UUIDs for preview
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[str]:
    """Return the set of allowed MCP tool identifiers for a given role.
    
    Query Parameters:
        skill_ids: Optional comma-separated list of skill UUIDs to preview (for unsaved changes)
        sop_ids: Optional comma-separated list of SOP UUIDs to preview (for unsaved changes)
    
    If both skill_ids and sop_ids are provided, the endpoint returns a preview
    without reading from the database. Otherwise, it reads the saved role configuration.
    """
    try:
        override_skill_ids: set[uuid.UUID] | None = None
        override_sop_ids: set[uuid.UUID] | None = None

        # Parse query parameters for preview mode
        if skill_ids is not None and sop_ids is not None:
            override_skill_ids = {uuid.UUID(s.strip()) for s in skill_ids.split(",") if s.strip()}
            override_sop_ids = {uuid.UUID(s.strip()) for s in sop_ids.split(",") if s.strip()}

        tools = await _permission_manager.calculate_allowed_tools(role_id, db, override_skill_ids, override_sop_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid UUID format: {exc}")
    except Exception as exc:
        logger.warning("Permission manager failed for role %s: %s", role_id, exc)
        raise HTTPException(status_code=404, detail=str(exc))
    canonical_tools = [
        (
            SystemToolRegistry.canonicalize_name(tool) or tool
            if is_system_tool(tool) and "____" not in tool
            else tool
        )
        for tool in tools
    ]
    return sorted(canonical_tools)


@AgentRoleRouter.get("/{role_id}/allowed-agent-types", response_model=list[str])
async def get_role_allowed_agent_types(
    role_id: uuid.UUID,
    db: DbSession,
    sop_ids: str | None = None,  # Comma-separated UUIDs for preview
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[str]:
    """Return delegated agent type slugs allowed for a role.

    The permission set is derived from SOP steps with ``step_type=agent_delegation``.
    If ``sop_ids`` is provided, the response is a preview for unsaved SOP selections.
    """
    try:
        override_sop_ids: set[uuid.UUID] | None = None
        if sop_ids is not None:
            override_sop_ids = {uuid.UUID(s.strip()) for s in sop_ids.split(",") if s.strip()}

        allowed_agent_types = await _permission_manager.calculate_allowed_agent_types(
            role_id,
            db,
            override_sop_ids=override_sop_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid UUID format: {exc}")
    except Exception as exc:
        logger.warning("Allowed agent type resolution failed for role %s: %s", role_id, exc)
        raise HTTPException(status_code=404, detail=str(exc))

    return sorted(allowed_agent_types)


@AgentRoleRouter.post("/{role_id}/identities", status_code=status.HTTP_204_NO_CONTENT)
async def assign_identities_to_role(
    role_id: uuid.UUID,
    body: AgentRoleIdentityAssignment,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Bulk-assign identities to an agent role."""
    try:
        await _role_service.assign_identities(role_id=role_id, identity_ids=body.identity_ids, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentRoleRouter.delete("/{role_id}/identities/{identity_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_identity_from_role(
    role_id: uuid.UUID,
    identity_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Remove a specific identity assignment from a role."""
    try:
        await _role_service.remove_identity(role_id=role_id, identity_id=identity_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentRoleRouter.get("/{role_id}/identities", response_model=list[AgentIdentityRead])
async def list_role_identities(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list:
    """List all identities assigned to a role."""
    try:
        return await _role_service.list_identities(role_id=role_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ── Agent Role MCP Session Endpoints ───────────────────────────────────────────


@AgentRoleRouter.post("/{role_id}/mcp-sessions", status_code=status.HTTP_204_NO_CONTENT)
async def assign_mcp_session_to_role(
    role_id: uuid.UUID,
    body: dict,  # {mcp_session_id: str}
    db: DbSession,
    request: Request,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Assign an MCP session to an agent role.
    
    Enforces one-session-per-server constraint.
    """
    try:
        session_id = uuid.UUID(body["mcp_session_id"])
        claims = get_current_claims(request)
        user_id_str: str | None = claims.get("platform_user_id")
        assigned_by = uuid.UUID(user_id_str) if user_id_str else None
        await _role_service.assign_mcp_session(
            role_id=role_id,
            mcp_session_id=session_id,
            assigned_by=assigned_by,
            db=db,
        )
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except KeyError:
        raise HTTPException(status_code=400, detail="mcp_session_id required")


@AgentRoleRouter.delete("/{role_id}/mcp-sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_mcp_session_from_role(
    role_id: uuid.UUID,
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Remove an MCP session assignment from a role."""
    try:
        await _role_service.remove_mcp_session(role_id=role_id, mcp_session_id=session_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentRoleRouter.get("/{role_id}/mcp-sessions")
async def list_role_mcp_sessions(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[dict]:
    """List all MCP sessions assigned to a role."""
    try:
        return await _role_service.list_mcp_sessions(role_id=role_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentRoleRouter.get("/{role_id}/available-mcp-sessions")
async def list_available_mcp_sessions_for_role(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[dict]:
    """List MCP sessions available for assignment to a role.
    
    Filtered by servers whose tools are used by the role's SOPs/Skills.
    """
    try:
        return await _role_service.get_available_mcp_sessions(role_id=role_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentRoleRouter.get("/{role_id}/mcp-session-coverage")
async def get_mcp_session_coverage(
    role_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> dict:
    """Check whether all MCP servers required by a role's skills have sessions assigned.
    
    Returns { covered: bool, missing_servers: [{slug, name}] }.
    When covered is false, the agent will fail at runtime with 502 errors.
    """
    try:
        return await _role_service.validate_mcp_session_coverage(role_id=role_id, db=db)
    except AgentRoleNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ── Agent Identity Endpoints ───────────────────────────────────────────────────


@AgentIdentityRouter.get("", response_model=list[AgentIdentityRead])
async def list_agent_identities(
    request: Request,
    db: DbSession,
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[AgentIdentity]:
    return await _identity_service.list_identities(
        db,
        limit=limit,
        offset=offset,
        tenant_id=_contract_tenant_id(request),
    )


@AgentIdentityRouter.post("", response_model=AgentIdentityRead, status_code=status.HTTP_201_CREATED)
async def create_agent_identity(
    body: AgentIdentityCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "create")),
) -> AgentIdentity:
    """Create an agent identity of either kind.

    ``identity_kind == built_in`` dispatches to the provider-free path and is
    quota-gated BEFORE any write, using the same tenant resolution as the
    agent-type gate (the gate itself is inert when multi-tenancy is off). A
    provider-backed payload keeps the existing creation behaviour unchanged.
    """
    from app.core.tenant_context import get_tenant_context
    from app.services.tenancy.quota_service import get_tenant_quota_service

    tenant_context = get_tenant_context(request)
    tenant_id = tenant_context.tenant_id if tenant_context.is_set else None

    try:
        if body.identity_kind == AgentIdentityKind.built_in:
            # Quota gate: built-in identities — consulted BEFORE any write.
            # The existing 403 handler renders tier/limit/usage/next-step and
            # writes the quota_exhausted audit row.
            if tenant_context.is_set:
                await get_tenant_quota_service().ensure_builtin_agent_identities(
                    db, tenant_context.tenant_id
                )
            return await _identity_service.create_builtin_identity(
                db, tenant_id, body.name
            )

        # Provider-backed path — unchanged behaviour.
        assert body.realm_name is not None and body.realm_username is not None
        return await _identity_service.create_identity(
            name=body.name,
            realm_name=body.realm_name,
            realm_username=body.realm_username,
            status=body.status,
            db=db,
            tenant_id=tenant_id,
        )
    except AgentIdentityConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except AgentIdentityKindError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        )


@AgentIdentityRouter.get("/{identity_id}", response_model=AgentIdentityRead)
async def get_agent_identity(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AgentIdentity:
    try:
        return await _identity_service.get_identity(
            identity_id, db, tenant_id=_contract_tenant_id(request)
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentIdentityRouter.put("/{identity_id}", response_model=AgentIdentityRead)
async def update_agent_identity(
    identity_id: uuid.UUID,
    body: AgentIdentityUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentIdentity:
    try:
        return await _identity_service.update_identity(
            identity_id=identity_id,
            name=body.name,
            realm_name=body.realm_name,
            realm_username=body.realm_username,
            status=body.status,
            db=db,
            identity_kind=body.identity_kind,
            tenant_id=_contract_tenant_id(request),
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except AgentIdentityKindError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        )
    except AgentIdentityConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        )


@AgentIdentityRouter.post(
    "/{identity_id}/retire", response_model=AgentIdentityRead
)
async def retire_agent_identity(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentIdentity:
    """Move an identity to ``deprovisioned`` (idempotent).

    Role assignments and ``AgentType`` references are preserved; the built-in
    quota slot is retained (only deletion releases it).
    """
    try:
        return await _identity_service.retire_identity(
            identity_id, db, tenant_id=_contract_tenant_id(request)
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentIdentityRouter.delete("/{identity_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_identity(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> None:
    try:
        await _identity_service.delete_identity(
            identity_id, db, tenant_id=_contract_tenant_id(request)
        )
    except AgentIdentityNotFoundError as exc:
        logger.warning("Agent identity not found for deletion: %s", identity_id)
        raise HTTPException(status_code=404, detail=str(exc))
    except AgentIdentityConflictError as exc:
        logger.error(
            "Cannot delete agent identity %s: %s",
            identity_id,
            str(exc),
        )
        raise HTTPException(status_code=409, detail=str(exc))


@AgentIdentityRouter.post("/{identity_id}/roles", status_code=status.HTTP_204_NO_CONTENT)
async def assign_roles_to_identity(
    identity_id: uuid.UUID,
    body: AgentRoleAssignment,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Bulk-assign roles to an agent identity."""
    try:
        await _identity_service.assign_roles(
            identity_id=identity_id,
            role_ids=body.role_ids,
            db=db,
            tenant_id=_contract_tenant_id(request),
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentIdentityRouter.delete("/{identity_id}/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_role_from_identity(
    identity_id: uuid.UUID,
    role_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> None:
    """Remove a specific role assignment from an identity."""
    try:
        await _identity_service.remove_role(
            identity_id=identity_id,
            role_id=role_id,
            db=db,
            tenant_id=_contract_tenant_id(request),
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentIdentityRouter.get("/{identity_id}/roles", response_model=list[AgentRoleRead])
async def list_identity_roles(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list:
    """List all roles assigned to an identity."""
    try:
        return await _identity_service.list_roles(
            identity_id=identity_id,
            db=db,
            tenant_id=_contract_tenant_id(request),
        )
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@AgentIdentityRouter.post("/{identity_id}/refresh-token", response_model=AgentIdentityRead)
async def refresh_identity_token(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentIdentity:
    """Refresh the access token for an agent identity using its stored refresh token."""
    try:
        result = await _identity_service.refresh_token(
            identity_id=identity_id,
            db=db,
            tenant_id=_contract_tenant_id(request),
        )
        logger.info(
            "Successfully refreshed token for identity %s (name: %s)",
            identity_id,
            result.name,
        )
        return result
    except AgentIdentityNotFoundError as exc:
        logger.warning("Agent identity not found for token refresh: %s", identity_id)
        raise HTTPException(status_code=404, detail=str(exc))
    except AgentIdentityKindError as exc:
        logger.info("Token refresh refused (kind): %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        )
    except AgentOAuthError as exc:
        logger.error(
            "Token refresh failed for identity %s: %s",
            identity_id,
            str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc))


@AgentIdentityRouter.get("/{identity_id}/reauth-url")
async def get_reauth_url(
    identity_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> dict:
    """Get an OAuth re-authentication URL for an expired identity."""
    try:
        url = await _identity_service.get_reauth_url(
            identity_id=identity_id,
            request=request,
            db=db,
            tenant_id=_contract_tenant_id(request),
        )
        return {"authorization_url": url}
    except AgentIdentityNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except AgentIdentityKindError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        )


# ── Agent Session (Job) Endpoints ──────────────────────────────────────────────


async def _resolve_launch_preflight(
    *,
    db: AsyncSession,
    request: Request,
    agent_type_id: uuid.UUID,
) -> tuple[uuid.UUID | None, Any, uuid.UUID | None]:
    """Shared pre-flight for any execution launch (normal Run or Optimize).

    Resolves the triggering user, enforces the monthly execution quota
    (consulted BEFORE any side effect) and runs the SOP recursion pre-flight.
    The quota counter is incremented by the caller at acceptance.

    Returns ``(user_id, tenant_context, quota_tenant_id)``.
    """
    # Trigger provenance: the middleware resolves the authenticated human to
    # their canonical Identity row (request.state.identity_id) — JWTs carry no
    # platform user id, so the old claims lookup always yielded None and runs
    # were never attributed to a user.
    user_id: uuid.UUID | None = getattr(request.state, "identity_id", None)
    if user_id is None:
        claims = get_current_claims(request)
        user_id_str: str | None = claims.get("platform_user_id")
        user_id = uuid.UUID(user_id_str) if user_id_str else None

    # Quota gate (Phase 10): monthly agent executions — consulted BEFORE
    # any side effect, and the counter is incremented exactly once on
    # acceptance, BEFORE any dispatch.  Inert when the tenancy switch is
    # off.  An exhausted quota returns the structured tier/limit/usage/
    # upgrade payload (403) and the execution never reaches CH/AR.
    from app.core.tenant_context import get_tenant_context
    from app.services.tenancy.quota_service import get_tenant_quota_service

    quota_tenant_id: uuid.UUID | None = None
    tenant_context = get_tenant_context(request)
    if tenant_context.is_set:
        quota_tenant_id = tenant_context.tenant_id
        await get_tenant_quota_service().ensure_executions(db, quota_tenant_id)

    # Recursion pre-flight validation before launching
    try:
        await get_recursion_validation_service().validate_agent_type(
            agent_type_id=agent_type_id,
            context=SopRecursionCheckContext.run,
            db=db,
            checked_by_user_id=user_id,
        )
    except RecursionValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "recursion_validation_failed",
                "summary": exc.summary,
                "findings": [
                    {
                        "type": f.finding_type.value,
                        "severity": f.severity.value,
                        "path": f.path_signature,
                        "recommendation": f.recommendation,
                    }
                    for f in exc.findings
                ],
            },
        )

    return user_id, tenant_context, quota_tenant_id


@AgentJobRouter.post("", response_model=AgentJobStatusRead, status_code=status.HTTP_202_ACCEPTED)
async def launch_agent_session(
    body: AgentJobCreate,
    db: DbSession,
    request: Request,
    _: dict = Depends(require_permission(RT_AGENT, "execute")),
) -> AgentJob:
    """Validate agent identity OAuth token, enqueue a new agent session, and return 202 with session ID."""
    user_id, tenant_context, quota_tenant_id = await _resolve_launch_preflight(
        db=db, request=request, agent_type_id=body.agent_type_id
    )

    from app.services.tenancy.quota_service import get_tenant_quota_service

    try:
        # Count the execution at ACCEPTANCE (before any dispatch) so the
        # monthly counter never double-counts in-flight runs and never
        # refunds on completion/failure.
        if quota_tenant_id is not None:
            await get_tenant_quota_service().increment_executions(db, quota_tenant_id)

        # A normal Run always uses the agent's own system/skill instructions —
        # optimization is a separate, explicit action (POST /agents/sessions/optimize).
        result = await _lifecycle_handler.launch(
            agent_type_id=body.agent_type_id,
            input_data=body.input_data,
            user_id=user_id,
            db=db,
            # Multi-tenancy: propagate the resolved calling tenant so the
            # execution trigger is signed end to end (CC → CH → AR). AR
            # re-forwards the verified set on its own CC data-plane calls
            # (e.g. mark_session_running) — without it those calls 401.
            tenant_context=tenant_context if tenant_context.is_set else None,
        )
    except AgentAuthError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))

    session_id = uuid.UUID(result["session_id"])
    job = await _session_service.get_session(session_id, db)
    return job


@AgentJobRouter.post(
    "/optimize", response_model=AgentJobStatusRead, status_code=status.HTTP_202_ACCEPTED
)
async def launch_optimization_session(
    body: AgentOptimizeRequest,
    db: DbSession,
    request: Request,
    _: dict = Depends(require_permission(RT_AGENT, "execute")),
) -> AgentJob:
    """Trigger a dedicated, preconditioned optimization execution.

    Distinct from a normal Run: the session is a ``__command`` execution whose
    prompt is the ``optimize-and-verify`` mission (the agent authors and
    verifies the optimized implementation plan from the current plan + the
    latest reference execution). The user's task input is neither required nor
    used.
    """
    agent_type = await db.get(AgentType, body.agent_type_id)
    if agent_type is None:
        raise HTTPException(status_code=404, detail="Agent type not found")

    # Server-side enforcement of the COMPOUND gate (the UI reads the same
    # computed gate via GET /agents/types/{type_id}/optimization-gate). Order:
    # conversational → authoring model (unset/no longer enabled) → executions.
    # Nothing is created, counted, or dispatched when blocked.
    gate = await _session_service.get_optimization_gate(
        db, body.agent_type_id, agent_type=agent_type
    )
    if not gate.can_optimize:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail={
                "error": "optimize_gate_unmet",
                "reason_code": gate.reason_code,
                "reason": gate.reason,
            },
        )

    user_id, tenant_context, quota_tenant_id = await _resolve_launch_preflight(
        db=db, request=request, agent_type_id=body.agent_type_id
    )

    from app.services.agents.command_prompts import (
        OPTIMIZE_AND_VERIFY_SLUG,
        build_command_mission,
        get_command_prompt,
    )
    from app.services.tenancy.quota_service import get_tenant_quota_service

    try:
        if quota_tenant_id is not None:
            await get_tenant_quota_service().increment_executions(db, quota_tenant_id)

        command_prompt = await get_command_prompt(db, OPTIMIZE_AND_VERIFY_SLUG)
        mission = build_command_mission(
            command_prompt.prompt_text, agent_type_id=body.agent_type_id
        )
        launch_input = {
            "__command": OPTIMIZE_AND_VERIFY_SLUG,
            "__command_agent_type_id": str(body.agent_type_id),
            "message": (
                f"{mission}\n\n## Optimization-only run\n"
                "There is no user task for this run. This execution exists ONLY "
                "to author, repair and verify the optimized implementation plan "
                "from the current plan and the latest execution. Use the most "
                "recent execution log as the reference for HOW the workflow "
                "runs; do not perform the agent's ordinary business task."
            ),
        }
        result = await _lifecycle_handler.launch(
            agent_type_id=body.agent_type_id,
            input_data=launch_input,
            user_id=user_id,
            db=db,
            tenant_context=tenant_context if tenant_context.is_set else None,
        )
    except AgentAuthError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    session_id = uuid.UUID(result["session_id"])
    job = await _session_service.get_session(session_id, db)
    return job


@AgentJobRouter.get("", response_model=list[AgentJobStatusRead])
async def list_agent_sessions(
    db: DbSession,
    request: Request,
    status: AgentJobStatus | None = Query(None, description="Filter by session status"),
    from_date: str | None = Query(None, alias="from_date", description="ISO 8601 datetime lower bound"),
    to_date: str | None = Query(None, alias="to_date", description="ISO 8601 datetime upper bound"),
    agent_type_id: uuid.UUID | None = Query(None, description="Filter by agent type"),
    limit: int = Query(50, description="Max number of sessions to return"),
    offset: int = Query(0, description="Number of sessions to skip"),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[AgentJob]:
    """List sessions triggered by the current user with optional filters."""
    claims = get_current_claims(request)
    user_id_str: str | None = claims.get("platform_user_id")
    user_id = uuid.UUID(user_id_str) if user_id_str else None

    # Parse optional date bounds
    from_dt: datetime | None = None
    to_dt: datetime | None = None
    try:
        if from_date:
            from_dt = datetime.fromisoformat(from_date)
        if to_date:
            to_dt = datetime.fromisoformat(to_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid date format: {exc}")

    return await _session_service.list_sessions(
        user_id=user_id,
        status=status,
        limit=limit,
        offset=offset,
        from_date=from_dt,
        to_date=to_dt,
        agent_type_id=agent_type_id,
        db=db,
    )


@AgentJobRouter.get("/{session_id}", response_model=AgentJobStatusRead)
async def get_agent_session_status(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AgentJob:
    """Get current status of an agent session."""
    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")
    logger.info(
        "Returning session status for %s: status=%s output_id=%s",
        session_id, job.status, job.output_id,
    )
    return job


@AgentJobRouter.get("/{session_id}/result", response_model=AgentJobRead)
async def get_agent_session_result(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AgentJob:
    """Get full session result. Returns 409 if session is not yet completed."""
    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")
    if job.status not in (
        AgentJobStatus.completed,
        AgentJobStatus.failed,
        AgentJobStatus.terminated,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Session is not yet complete (status={job.status})",
        )
    return job


@AgentJobRouter.get("/{session_id}/history", response_model=list[dict])
async def get_agent_session_history(
    session_id: uuid.UUID,
    db: DbSession,
    request: Request,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[dict]:
    """Return the conversation history for a session.

    Returns an empty list for task-type sessions.  Returns 404 if the session
    does not exist.  Returns 403 if the session is not owned by the current user.
    """
    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    # Ownership check
    claims = get_current_claims(request)
    user_id_str: str | None = claims.get("platform_user_id")
    if user_id_str and job.triggered_by_user_id:
        if str(job.triggered_by_user_id) != user_id_str:
            raise HTTPException(status_code=403, detail="Access denied")

    return job.conversation_history or []


@AgentJobRouter.get("/{session_id}/logs", response_model=list[ExecutionLogEntryRead])
async def get_session_execution_logs(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list:
    """Retrieve execution log entries for a session in chronological order."""
    from app.db.models.session_logs import ExecutionLogEntry

    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    result = await db.execute(
        select(ExecutionLogEntry)
        .where(ExecutionLogEntry.session_id == session_id)
        .order_by(ExecutionLogEntry.timestamp)
    )
    entries = result.scalars().all()
    return [ExecutionLogEntryRead.model_validate(e) for e in entries]


@AgentJobRouter.get("/{session_id}/logs/stream")
async def stream_session_execution_logs(
    session_id: uuid.UUID,
    db: DbSession,
    poll_ms: int = Query(1000, ge=250, le=5000),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> StreamingResponse:
    """Stream append-only execution log entries for a session while it is active.

    Emits NDJSON events in timestamp order:
    - {"type":"log_entry","entry":{...}}
    - {"type":"human_intervene","request_id":"...","reason":"...","intervention_type":"...","choices":[...]}
    - {"type":"stream_completed","session_id":"...","session_status":"completed|failed"}

    When the client disconnects, the inner generator catches
    ``asyncio.CancelledError`` / ``GeneratorExit`` so the DB session
    can be returned to the pool without a ``CancelledError`` during
    connection teardown.
    """
    from app.db.models.intervene import InterveneRequest, InterveneRequestStatus
    from app.db.models.session_logs import ExecutionLogEntry

    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    async def stream_events():
        sent_ids: set[uuid.UUID] = set()
        sent_intervene: bool = False
        sent_propagate_ids: set[uuid.UUID] = set()

        try:
            while True:
                result = await db.execute(
                    select(ExecutionLogEntry)
                    .where(ExecutionLogEntry.session_id == session_id)
                    .order_by(ExecutionLogEntry.timestamp, ExecutionLogEntry.id)
                )
                entries = result.scalars().all()

                for entry in entries:
                    if entry.id in sent_ids:
                        continue
                    sent_ids.add(entry.id)
                    payload = {
                        "type": "log_entry",
                        "entry": ExecutionLogEntryRead.model_validate(entry).model_dump(mode="json"),
                    }
                    yield json.dumps(payload) + "\n"

                current_job = await _session_service.get_session(session_id, db)
                if not current_job:
                    terminal_payload = {
                        "type": "stream_completed",
                        "session_id": str(session_id),
                        "session_status": "failed",
                    }
                    yield json.dumps(terminal_payload) + "\n"
                    break

                if current_job.status in (
                    AgentJobStatus.completed,
                    AgentJobStatus.failed,
                    AgentJobStatus.terminated,
                ):
                    terminal_payload = {
                        "type": "stream_completed",
                        "session_id": str(session_id),
                        "session_status": current_job.status.value,
                    }
                    yield json.dumps(terminal_payload) + "\n"
                    break

                # Reset sent_intervene when the session leaves waiting_for_human so
                # subsequent delegations in the same session can re-trigger the event.
                if (
                    sent_intervene
                    and current_job.status != AgentJobStatus.waiting_for_human
                ):
                    sent_intervene = False

                if not sent_intervene:
                    # Emit a dedicated human_intervene event when:
                    # 1. The session has a pending InterveneRequest (direct intervention), OR
                    # 2. A human_intervene execution log entry was created (propagated from
                    #    a delegated child session via system_tools.py)
                    stmt = (
                        select(InterveneRequest)
                        .where(
                            InterveneRequest.agent_session_id == session_id,
                            InterveneRequest.status == InterveneRequestStatus.pending,
                        )
                        .limit(1)
                    )
                    intervene_result = await db.execute(stmt)
                    intervene_req = intervene_result.scalar_one_or_none()

                    if intervene_req:
                        sent_intervene = True
                        intervene_payload = {
                            "type": "human_intervene",
                            "request_id": str(intervene_req.id),
                            "session_id": str(session_id),
                            "reason": intervene_req.reason,
                            "intervention_type": intervene_req.intervention_type.value,
                            "choices": intervene_req.choices,
                        }
                        yield json.dumps(intervene_payload) + "\n"
                    else:
                        # Check for propagated human_intervene log entries
                        # that have not already been sent. The old .limit(1)
                        # always returned the oldest entry, so a second
                        # delegation's intervention was never picked up.
                        propagate_filters = [
                            ExecutionLogEntry.session_id == session_id,
                            ExecutionLogEntry.event_type == "human_intervene",
                        ]
                        if sent_propagate_ids:
                            propagate_filters.append(
                                ~ExecutionLogEntry.id.in_(list(sent_propagate_ids))
                            )
                        propagate_stmt = (
                            select(ExecutionLogEntry)
                            .where(*propagate_filters)
                            .order_by(ExecutionLogEntry.timestamp)
                            .limit(1)
                        )
                        log_result = await db.execute(propagate_stmt)
                        propagate_entry = log_result.scalar_one_or_none()
                        if propagate_entry:
                            sent_intervene = True
                            sent_propagate_ids.add(propagate_entry.id)
                            entry_data = propagate_entry.data or {}
                            intervene_payload = {
                                "type": "human_intervene",
                                "request_id": entry_data.get("request_id", ""),
                                "session_id": str(session_id),
                                "reason": propagate_entry.message,
                                "intervention_type": entry_data.get(
                                    "intervention_type", "general"
                                ),
                                "choices": None,
                            }
                            yield json.dumps(intervene_payload) + "\n"

                await asyncio.sleep(poll_ms / 1000)

        except (asyncio.CancelledError, GeneratorExit):
            # Client disconnected — exit the stream loop gracefully.
            # Starlette cancels the task when the response is closed, and
            # without this guard the CancelledError propagates to the DB
            # connection teardown, causing the pool error seen in logs.
            logger.info(
                "Stream cancelled for session %s (client disconnected)",
                session_id,
            )

    return StreamingResponse(stream_events(), media_type="application/x-ndjson")


# ── Phase 3.2: Delegation & Intervention Status Endpoints ─────────────────────


class PendingInterventionResponse(BaseModel):
    """Pending intervention request for a non-conversational agent session."""

    request_id: uuid.UUID
    intervention_type: str
    reason: str
    choices: list[str] | None = None
    sub_agent_session_id: uuid.UUID
    sub_agent_type_slug: str
    created_at: datetime
    delegation_depth: int = 0


class DelegationStatusResponse(BaseModel):
    """Current delegation status for a task agent session."""

    has_active_delegation: bool = False
    current_depth: int = 0
    #: The session agent type's CONFIGURED maximum delegation depth (never a
    #: platform-imposed constant).  Required: the handler always resolves it.
    max_depth: int
    active_sub_agent_slug: str | None = None
    recent_events: list[dict] = Field(default_factory=list)


@AgentJobRouter.get(
    "/{session_id}/interventions/pending",
    response_model=PendingInterventionResponse | None,
)
async def get_pending_intervention(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> PendingInterventionResponse | None:
    """Return the currently pending intervention request for a task agent session.

    Non-conversational (task) agent interventions are created when a delegated
    sub-agent calls ``human_intervene``. This endpoint queries child sessions
    (via ``AgentJob.parent_job_id``) for pending intervene requests so the
    execution log viewer can re-surface outstanding intervention dialogs on
    reconnect.

    Returns 404 if the session does not exist.
    Returns the pending intervention details, or ``null`` if none is pending.
    """
    from app.db.models.intervene import InterveneRequest, InterveneRequestStatus

    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    # Find child sessions that have pending intervene requests.
    # A child session is an AgentJob whose parent_job_id == our session_id.
    child_jobs_result = await db.execute(
        select(AgentJob.id).where(
            AgentJob.parent_job_id == session_id,
        )
    )
    child_job_ids = [row[0] for row in child_jobs_result.fetchall()]
    if not child_job_ids:
        return None

    # Query pending intervene requests for any child session.
    result = await db.execute(
        select(InterveneRequest)
        .options(selectinload(InterveneRequest.agent_session).selectinload(AgentJob.agent_type))
        .where(
            InterveneRequest.agent_session_id.in_(child_job_ids),
            InterveneRequest.status == InterveneRequestStatus.pending,
        )
        .order_by(InterveneRequest.created_at.desc())
        .limit(1)
    )
    intervene_req = result.scalar_one_or_none()
    if intervene_req is None:
        return None

    sub_agent_type_slug = ""
    if intervene_req.agent_session and intervene_req.agent_session.agent_type:
        sub_agent_type_slug = intervene_req.agent_session.agent_type.name  # type: ignore[union-attr]

    return PendingInterventionResponse(
        request_id=intervene_req.id,
        intervention_type=intervene_req.intervention_type.value,
        reason=intervene_req.reason,
        choices=intervene_req.choices,
        sub_agent_session_id=intervene_req.agent_session_id,
        sub_agent_type_slug=sub_agent_type_slug,
        created_at=intervene_req.created_at,
        delegation_depth=intervene_req.delegation_depth,
    )


@AgentJobRouter.get(
    "/{session_id}/delegation/status",
    response_model=DelegationStatusResponse,
)
async def get_delegation_status(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> DelegationStatusResponse:
    """Return the current delegation status for a task agent session.

    Queries recent delegation-related ``ExecutionLogEntry`` entries for the
    session and checks child ``AgentJob`` records to determine current
    delegation depth and active sub-agent.

    Used by the execution log viewer to render the delegation status timeline
    on initial load.

    Returns 404 if the session does not exist.
    """
    from app.db.models.session_logs import ExecutionLogEntry

    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    # Query recent delegation-related log entries
    delegation_event_types = [
        "delegation_started",
        "delegation_waiting",
        "delegation_resumed",
        "delegation_depth_blocked",
        "delegation_timeout",
        "delegation_failed",
    ]

    entries_result = await db.execute(
        select(ExecutionLogEntry)
        .where(
            ExecutionLogEntry.session_id == session_id,
            ExecutionLogEntry.event_type.in_(delegation_event_types),
        )
        .order_by(ExecutionLogEntry.timestamp.desc())
        .limit(20)
    )
    recent_entries = entries_result.scalars().all()

    # Determine current depth and active sub-agent from the most recent
    # delegation_started / delegation_resumed sequence.
    current_depth = 0
    active_sub_agent: str | None = None
    has_active_delegation = False

    # Check child sessions to see if any are still running
    child_result = await db.execute(
        select(AgentJob).where(
            AgentJob.parent_job_id == session_id,
            AgentJob.status == AgentJobStatus.running,
        )
    )
    running_child = child_result.scalar_one_or_none()
    if running_child:
        has_active_delegation = True
        current_depth = running_child.delegation_depth
        if running_child.agent_type:
            active_sub_agent = running_child.agent_type.name  # type: ignore[union-attr]
    else:
        # Determine depth from the most recent delegation_started entry
        for entry in reversed(recent_entries):
            if entry.event_type == "delegation_started":
                current_depth = entry.data.get("delegation_depth", 0) if entry.data else 0
                active_sub_agent = entry.data.get("delegation_target") if entry.data else None
                break

    recent_event_list: list[dict] = []
    for entry in recent_entries:
        recent_event_list.append({
            "event_type": entry.event_type,
            "message": entry.message,
            "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
            "data": entry.data,
        })

    # Report the session agent type's CONFIGURED maximum depth — never a
    # platform constant.  Falls back to the platform default guardrail value
    # (not a one-level cap) when the agent type cannot be resolved.
    configured_max_depth = PLATFORM_DEFAULT_MAX_DELEGATION_DEPTH
    session_agent_type = job.agent_type
    if session_agent_type is not None:
        session_configured_depth = session_agent_type.guardrail_max_delegation_depth
        if isinstance(session_configured_depth, int):
            configured_max_depth = session_configured_depth

    return DelegationStatusResponse(
        has_active_delegation=has_active_delegation,
        current_depth=current_depth,
        max_depth=configured_max_depth,
        active_sub_agent_slug=active_sub_agent,
        recent_events=recent_event_list,
    )


@AgentJobRouter.get("/{session_id}/execution-logs", response_model=list[ExecutionLogRead])
async def get_session_prompt_logs(
    session_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list:
    """Return the system instruction and user prompt captured before the first LLM call.

    Returns 404 if the session does not exist.
    Returns an empty list if no prompt log has been captured yet (e.g. session is still queued).
    """
    from app.db.models.agents import AgentPromptLog

    job = await _session_service.get_session(session_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Session not found")

    result = await db.execute(
        select(AgentPromptLog)
        .where(AgentPromptLog.session_id == session_id)
        .order_by(AgentPromptLog.logged_at)
    )
    entries = result.scalars().all()
    return [ExecutionLogRead.model_validate(e) for e in entries]


@AgentJobRouter.websocket("/{session_id}/chat")
async def agent_session_chat(
    session_id: uuid.UUID,
    websocket: WebSocket,
    db: DbSession,
    conv_session_id: uuid.UUID | None = None,
) -> None:
    """WebSocket endpoint for conversational agent sessions.

    Optional conv_session_id query param associates a ConversationSession with
    this connection so that auto-naming fires after the first user message.
    """
    await websocket.accept()
    try:
        # For conversation sessions there may not be a backing AgentJob yet
        job = await _session_service.get_session(session_id, db)
        if not job and conv_session_id is None:
            await websocket.close(code=4004, reason="Session not found")
            return

        await _session_service.handle_chat_websocket(
            session_id, websocket, db, conv_session_id=conv_session_id
        )
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected for session %s", session_id)
    except Exception as exc:
        logger.error("WebSocket error for session %s: %s", session_id, exc)
        await websocket.close(code=1011)


def _binding_conflict_detail(exc: IntegrityError) -> dict[str, object]:
    """Map a binding-write IntegrityError to a structured 409 detail payload.

    Best-effort parses the offending ``Key (agent_type_id, skill_id|sop_id)=(...)``
    from the asyncpg/pg8000 message so the response pinpoints the conflicting
    binding; falls back to a generic conflict message when unparseable.
    """
    import re

    text = str(exc)
    match = re.search(
        r"Key \(agent_type_id, (skill_id|sop_id)\)=\([^)]*,\s*([0-9a-fA-F-]{36})\)",
        text,
    )
    if match:
        kind, resource_id = match.group(1), match.group(2)
        resource_type = (
            BindingResourceType.SKILL if kind == "skill_id" else BindingResourceType.SOP
        )
        resource_label = "Skill" if kind == "skill_id" else "SOP"
        binding_error = BindingError(
            resource_type=resource_type,
            resource_id=uuid.UUID(resource_id),
            rule=BindingRule.CONFLICT,
            message=(
                f"{resource_label} {resource_id} is already bound to this agent type by a "
                "concurrent save — review the current bindings and retry."
            ),
        )
        return BindingConflictFailureDetail(
            error="binding_conflict",
            messages=[binding_error.message],
            errors=[binding_error],
        ).model_dump(mode="json")

    binding_error = BindingError(
        resource_type=BindingResourceType.ROLE,
        resource_id=None,
        rule=BindingRule.CONFLICT,
        message=(
            "Binding conflict while saving — the agent type's bindings were modified "
            "concurrently. Review the current bindings and retry."
        ),
    )
    return BindingConflictFailureDetail(
        error="binding_conflict",
        messages=[binding_error.message],
        errors=[binding_error],
    ).model_dump(mode="json")


# ── Agent Type Endpoints ───────────────────────────────────────────────────────


# ── Agent I/O contract helpers (shared with the management/assistant path) ────


def _contract_tenant_id(request: Request) -> uuid.UUID | None:
    """Tenant for reference resolution (None → the default/root scope)."""
    from app.core.tenant_context import get_tenant_context

    tenant_context = get_tenant_context(request)
    return tenant_context.tenant_id if tenant_context.is_set else None


async def _get_scoped_agent_type(
    db: AsyncSession,
    type_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> AgentType | None:
    """Fetch an agent type by id, scoped to the request tenant when resolved."""
    stmt = select(AgentType).where(AgentType.id == type_id)
    if tenant_id is not None:
        stmt = stmt.where(AgentType.tenant_id == tenant_id)
    return (await db.execute(stmt)).scalar_one_or_none()


async def _resolve_contract_reference(
    db: AsyncSession,
    data_type_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
) -> tuple[object | None, bool | None, bool | None]:
    """Resolve one referenced data type → (row, exists, same_tenant)."""
    if data_type_id is None:
        return None, None, None
    data_type = await db.get(AgentDataType, data_type_id)
    if data_type is None:
        return None, False, None
    return data_type, True, data_type.tenant_id == tenant_id


async def _contract_problems(
    db: AsyncSession,
    request: Request,
    *,
    input_type: object,
    result_type: object,
    input_data_type_id: uuid.UUID | None,
    output_data_type_id: uuid.UUID | None,
    input_schema: dict[str, Any] | None = None,
    output_schema: dict[str, Any] | None = None,
    input_description: str | None = None,
) -> list["ContractProblem"]:
    """Resolve references and return the shared contract invariant problems."""
    from app.services.agents.io_contract import assert_contract_invariants

    tenant_id = _contract_tenant_id(request)
    _, input_exists, input_same = await _resolve_contract_reference(
        db, input_data_type_id, tenant_id
    )
    _, output_exists, output_same = await _resolve_contract_reference(
        db, output_data_type_id, tenant_id
    )
    return assert_contract_invariants(
        input_type=input_type,
        result_type=result_type,
        input_data_type_id=input_data_type_id,
        output_data_type_id=output_data_type_id,
        input_schema=input_schema,
        output_schema=output_schema,
        input_description=input_description,
        input_data_type_exists=input_exists,
        output_data_type_exists=output_exists,
        input_data_type_same_tenant=input_same,
        output_data_type_same_tenant=output_same,
    )


async def _enforce_contract(
    db: AsyncSession,
    request: Request,
    **kwargs: Any,
) -> None:
    """Reject an unsaveable contract with field-specific 422 problems."""
    problems = await _contract_problems(db, request, **kwargs)
    if problems:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "contract_invariant_failed",
                "problems": [problem.as_dict() for problem in problems],
            },
        )


def _normalized_result_type(
    *,
    submitted: object,
    input_type: object,
) -> AgentOutputType:
    """Effective result type for a write (conversational is always text)."""
    if input_type == AgentInputType.conversation:
        return AgentOutputType.text
    if submitted is None:
        return AgentOutputType.text
    if isinstance(submitted, AgentOutputType):
        return submitted
    return AgentOutputType(str(getattr(submitted, "value", submitted)))


@AgentTypeRouter.get("", response_model=list[AgentTypeRead])
async def list_agent_types(
    request: Request,
    db: DbSession,
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[AgentTypeRead]:
    stmt = (
        select(AgentType)
        .order_by(AgentType.name)
        .options(
            selectinload(AgentType.plan),
            selectinload(AgentType.input_data_type),
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.sop_bindings).selectinload(AgentTypeSopBinding.sop),
            selectinload(AgentType.skill_bindings).selectinload(AgentTypeSkillBinding.skill),
        )
    )
    tenant_id = _contract_tenant_id(request)
    if tenant_id is not None:
        stmt = stmt.where(AgentType.tenant_id == tenant_id)
    result = await db.execute(stmt.offset(offset).limit(limit))
    agents = list(result.scalars().all())
    reads = [AgentTypeRead.model_validate(a) for a in agents]
    # One grouped query for the whole page instead of one per agent (N+1).
    latest_ready = await _latest_ready_optimized_at(
        db, [agent.id for agent in agents]
    )
    for read, agent in zip(reads, agents):
        read.plan_stale, read.optimized_plan_stale = _staleness_flags(
            agent, latest_ready.get(agent.id)
        )
    await populate_agent_type_credential_views(db, agents, reads)
    return reads


@AgentTypeRouter.post("", response_model=AgentTypeRead, status_code=status.HTTP_201_CREATED)
async def create_agent_type(
    body: AgentTypeCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "create")),
) -> AgentTypeRead:
    if not body.sop_bindings and not body.skill_bindings:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent types must specify at least one SOP or Skill binding",
        )

    # Quota gate (Phase 10): agent types — consulted BEFORE any side
    # effect.  Inert when the tenancy switch is off; an exhausted quota
    # returns the structured tier/limit/usage/upgrade payload (403).
    from app.core.tenant_context import get_tenant_context
    from app.services.tenancy.quota_service import get_tenant_quota_service

    tenant_context = get_tenant_context(request)
    if tenant_context.is_set:
        await get_tenant_quota_service().ensure_agent_types(db, tenant_context.tenant_id)

    # I/O contract invariants (shared with the management/assistant path):
    # typed requires an output data type, non-typed must not carry one, a
    # conversational agent carries neither and has no selectable result type,
    # ``auto`` is rejected for new configurations, and every referenced data
    # type must exist in the calling tenant. Rejections name the field.
    conversational = body.input_type == AgentInputType.conversation
    effective_output_type = _normalized_result_type(
        submitted=body.output_type, input_type=body.input_type
    )
    await _enforce_contract(
        db,
        request,
        input_type=body.input_type,
        result_type=body.output_type,
        input_data_type_id=body.input_data_type_id,
        output_data_type_id=body.output_data_type_id,
        input_schema=body.input_schema,
        output_schema=body.output_schema,
        input_description=body.input_description,
    )

    # Validate bindings against role permissions
    if body.sop_bindings or body.skill_bindings:
        binding_errors = await validate_bindings(
            db=db,
            role_id=body.role_id,
            sop_bindings=body.sop_bindings,
            skill_bindings=body.skill_bindings,
        )
        if binding_errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=BindingValidationFailureDetail(
                    error="binding_validation_failed",
                    messages=[e.message for e in binding_errors],
                    errors=binding_errors,
                ).model_dump(mode="json"),
            )

    # Credential-requirement boundary + retired-identity refusal (save time,
    # never mid-run). Shared with the management/assistant write path.
    await enforce_agent_type_binding_guard(
        db,
        identity_id=body.identity_id,
        role_id=body.role_id,
        skill_ids=[binding.skill_id for binding in body.skill_bindings],
    )

    try:
        agent_type = AgentType(
            tenant_id=_contract_tenant_id(request),
            name=body.name,
            description=body.description,
            identity_id=body.identity_id,
            role_id=body.role_id,
            model_id=body.model_id,
            system_instruction=body.system_instruction,
            input_type=body.input_type,
            input_schema=body.input_schema,
            input_description=body.input_description,
            output_type=effective_output_type,
            output_schema=body.output_schema,
            output_data_type_id=(
                None if conversational else body.output_data_type_id
            ),
            input_data_type_id=(
                None if conversational else body.input_data_type_id
            ),
            # Guardrail policy supplied at creation is persisted as-is.  In
            # particular Max Delegation Depth is the configured depth limit —
            # dropping it here would silently reset the operator's choice to the
            # column default.
            guardrail_max_iterations=body.guardrail_max_iterations,
            guardrail_max_delegation_depth=body.guardrail_max_delegation_depth,
            guardrail_max_delegated_steps=body.guardrail_max_delegated_steps,
            guardrail_execution_timeout_seconds=body.guardrail_execution_timeout_seconds,
            guardrail_token_budget=body.guardrail_token_budget,
            guardrail_token_enforcement_mode=body.guardrail_token_enforcement_mode,
            guardrail_token_fallback_mode=body.guardrail_token_fallback_mode,
            guardrail_conversational_token_visibility_mode=(
                body.guardrail_conversational_token_visibility_mode
            ),
            guardrail_conversational_continuation_policy=(
                body.guardrail_conversational_continuation_policy
            ),
        )
        db.add(agent_type)
        await db.flush()
        await db.refresh(agent_type)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"An agent type with name '{body.name}' already exists.",
        )

    # Save bindings
    try:
        await _agent_type_service.set_bindings(
            db=db,
            agent_type_id=agent_type.id,
            sop_bindings=body.sop_bindings,
            skill_bindings=body.skill_bindings,
        )
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_binding_conflict_detail(exc),
        ) from exc

    # Recursion/dead-loop validation (may block in strict_block mode)
    claims = get_current_claims(request)
    user_id_str: str | None = claims.get("platform_user_id")
    checked_by = uuid.UUID(user_id_str) if user_id_str else None
    try:
        await get_recursion_validation_service().validate_agent_type(
            agent_type_id=agent_type.id,
            context=SopRecursionCheckContext.create,
            db=db,
            checked_by_user_id=checked_by,
        )
    except RecursionValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "recursion_validation_failed",
                "summary": exc.summary,
                "findings": [
                    {
                        "type": f.finding_type.value,
                        "severity": f.severity.value,
                        "path": f.path_signature,
                        "recommendation": f.recommendation,
                    }
                    for f in exc.findings
                ],
            },
        )

    # Commit the bindings before returning. Plan authoring is EXPLICIT ONLY:
    # saving an agent type never schedules (or spends model time on) plan
    # generation — the current AgentPlan is left untouched and a stale plan is
    # only flagged in the UI.
    await db.commit()

    # Reload with relationships eagerly loaded so the response includes bindings
    result = await db.execute(
        select(AgentType)
        .where(AgentType.id == agent_type.id)
        .options(
            selectinload(AgentType.input_data_type),
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.sop_bindings).selectinload(AgentTypeSopBinding.sop),
            selectinload(AgentType.skill_bindings).selectinload(AgentTypeSkillBinding.skill),
        )
    )
    agent_type = result.scalar_one()
    read = AgentTypeRead.model_validate(agent_type)
    await populate_agent_type_credential_views(db, [agent_type], [read])
    return read



def _staleness_flags(
    agent_type: AgentType,
    latest_ready_optimized_at: Any,
) -> tuple[bool, bool]:
    """Cheap, pure staleness flags from PUSH-STAMPED ``config_changed_at``.

    ``latest_ready_optimized_at`` is the newest ``updated_at`` among the
    agent's ``ready`` optimized plans (``None`` when there is none). No config
    surface is traversed — the write paths stamped every impacting change.
    """
    from sqlalchemy.orm import attributes

    from app.services.agents.config_change_service import AgentConfigChangeService

    if "plan" in attributes.instance_state(agent_type).unloaded:
        return False, False  # advisory check — never triggers lazy IO
    plan = agent_type.plan
    config_changed_at = getattr(agent_type, "config_changed_at", None)
    implementation_stale = AgentConfigChangeService.plan_is_stale(
        plan, config_changed_at
    )
    optimized_stale = bool(
        latest_ready_optimized_at is not None
        and AgentConfigChangeService.changed_after(
            config_changed_at, latest_ready_optimized_at
        )
    )
    return implementation_stale, optimized_stale


async def _latest_ready_optimized_at(
    db: AsyncSession,
    agent_type_ids: list[uuid.UUID],
) -> dict[uuid.UUID, Any]:
    """One grouped query for the newest READY optimized plan per agent type."""
    from app.db.models.optimized_plan import (
        OptimizedImplementationPlan,
        OptimizedPlanStatus,
    )

    ids = [agent_id for agent_id in agent_type_ids if agent_id]
    if not ids:
        return {}
    result = await db.execute(
        select(
            OptimizedImplementationPlan.agent_type_id,
            func.max(OptimizedImplementationPlan.updated_at),
        )
        .where(
            OptimizedImplementationPlan.agent_type_id.in_(ids),
            OptimizedImplementationPlan.status == OptimizedPlanStatus.ready,
        )
        .group_by(OptimizedImplementationPlan.agent_type_id)
    )
    return {row[0]: row[1] for row in result.all() if row[1] is not None}


async def _plan_staleness(db: AsyncSession, agent_type: AgentType) -> tuple[bool, bool]:
    """Return (implementation_plan_stale, optimized_plan_stale).

    PUSH-BASED: ``agent_type.config_changed_at`` is stamped by the write paths
    when any impacting configuration surface changes (agent fields, bindings,
    bound SOP/skill content, role content/bindings, input/output data types and
    their children). Staleness is therefore a cheap timestamp comparison — no
    config-surface traversal per agent read. Outdated plans are never
    auto-regenerated; the user regenerates them manually.
    """
    latest_ready = await _latest_ready_optimized_at(db, [agent_type.id])
    return _staleness_flags(agent_type, latest_ready.get(agent_type.id))


@AgentTypeRouter.get("/{type_id}", response_model=AgentTypeRead)
async def get_agent_type(
    type_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AgentTypeRead:
    stmt = (
        select(AgentType)
        .where(AgentType.id == type_id)
        .options(
            selectinload(AgentType.plan),
            selectinload(AgentType.input_data_type),
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.sop_bindings).selectinload(AgentTypeSopBinding.sop),
            selectinload(AgentType.skill_bindings).selectinload(AgentTypeSkillBinding.skill),
        )
    )
    tenant_id = _contract_tenant_id(request)
    if tenant_id is not None:
        stmt = stmt.where(AgentType.tenant_id == tenant_id)
    result = await db.execute(stmt)
    agent_type = result.scalar_one_or_none()
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")
    read = AgentTypeRead.model_validate(agent_type)
    read.plan_stale, read.optimized_plan_stale = await _plan_staleness(db, agent_type)
    await populate_agent_type_credential_views(db, [agent_type], [read])
    return read


@AgentTypeRouter.put("/{type_id}", response_model=AgentTypeRead)
async def update_agent_type(
    type_id: uuid.UUID,
    body: AgentTypeUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentTypeRead:
    agent_type = await _get_scoped_agent_type(db, type_id, _contract_tenant_id(request))
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")

    # System-provided agent types (e.g. the Control Center Assistant) are
    # protected from user-driven mutation — never editable via the REST API.
    if getattr(agent_type, "is_system", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System agent types cannot be modified",
        )

    # Save raw Pydantic model objects before model_dump converts them to dicts
    raw_sop_bindings = body.sop_bindings
    raw_skill_bindings = body.skill_bindings

    update_data = body.model_dump(exclude_unset=True)
    # ``is_system`` is surfaced for schema parity only — it can never be
    # toggled through the REST update path (system protection is enforced
    # above; user types can never become system types).
    update_data.pop("is_system", None)

    # ── I/O contract invariants (effective configuration) ───────────────────
    # Enforced only when a contract-relevant field is touched, so a legacy row
    # (stored ``auto`` / ``typed`` without a data type) stays editable for
    # unrelated fields — no retroactive invalidation. The effective value is
    # today's stored value with the submitted fields applied on top.
    contract_fields = {
        "input_type",
        "input_data_type_id",
        "output_type",
        "output_data_type_id",
        "input_description",
    }
    if contract_fields & update_data.keys():
        effective_input_type = update_data.get("input_type", agent_type.input_type)
        is_conversational = effective_input_type == AgentInputType.conversation
        result_type_provided = "output_type" in update_data
        submitted_result = update_data.get("output_type")
        effective_input_description = update_data.get(
            "input_description", agent_type.input_description
        )

        if is_conversational:
            # No result-type selector: force text. An explicitly submitted
            # legacy value or any data-type assignment is rejected; ids
            # left over from a previous task configuration are cleared.
            await _enforce_contract(
                db,
                request,
                input_type=effective_input_type,
                result_type=submitted_result,
                input_data_type_id=update_data.get("input_data_type_id"),
                output_data_type_id=update_data.get("output_data_type_id"),
                input_schema=update_data.get("input_schema", agent_type.input_schema),
                output_schema=update_data.get("output_schema", agent_type.output_schema),
            )
            update_data["output_type"] = AgentOutputType.text
            update_data["input_data_type_id"] = None
            update_data["output_data_type_id"] = None
        else:
            effective_result = (
                submitted_result
                if result_type_provided
                else agent_type.output_type
            )
            effective_input_data_type_id = update_data.get(
                "input_data_type_id", agent_type.input_data_type_id
            )
            effective_output_data_type_id = update_data.get(
                "output_data_type_id", agent_type.output_data_type_id
            )
            await _enforce_contract(
                db,
                request,
                input_type=effective_input_type,
                result_type=effective_result,
                input_data_type_id=effective_input_data_type_id,
                output_data_type_id=effective_output_data_type_id,
                input_schema=update_data.get("input_schema", agent_type.input_schema),
                output_schema=update_data.get("output_schema", agent_type.output_schema),
                input_description=effective_input_description,
            )
            if result_type_provided:
                update_data["output_type"] = _normalized_result_type(
                    submitted=submitted_result, input_type=effective_input_type
                )

    # Determine effective role_id after applying the update
    effective_role_id = update_data.get("role_id", agent_type.role_id)

    # Determine effective sop_bindings after applying the update
    # Use the raw Pydantic model objects (not dicts) so attribute access works
    sop_bindings_provided = "sop_bindings" in update_data
    skill_bindings_provided = "skill_bindings" in update_data
    effective_sop_bindings = raw_sop_bindings if sop_bindings_provided else None
    effective_skill_bindings = raw_skill_bindings if skill_bindings_provided else None

    # Enforce at least one SOP or Skill binding for all input types
    if sop_bindings_provided or skill_bindings_provided:
        effective_sop_count = len(effective_sop_bindings) if effective_sop_bindings else 0
        effective_skill_count = len(effective_skill_bindings) if effective_skill_bindings else 0

        if not sop_bindings_provided:
            existing_sop = await db.execute(
                select(AgentTypeSopBinding).where(
                    AgentTypeSopBinding.agent_type_id == agent_type.id
                )
            )
            effective_sop_count = len(existing_sop.scalars().all())
        if not skill_bindings_provided:
            existing_skill = await db.execute(
                select(AgentTypeSkillBinding).where(
                    AgentTypeSkillBinding.agent_type_id == agent_type.id
                )
            )
            effective_skill_count = len(existing_skill.scalars().all())

        if effective_sop_count == 0 and effective_skill_count == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Agent types must specify at least one SOP or Skill binding",
            )
    else:
        existing_sop = await db.execute(
            select(AgentTypeSopBinding).where(
                AgentTypeSopBinding.agent_type_id == agent_type.id
            )
        )
        existing_skill = await db.execute(
            select(AgentTypeSkillBinding).where(
                AgentTypeSkillBinding.agent_type_id == agent_type.id
            )
        )
        if len(existing_sop.scalars().all()) == 0 and len(existing_skill.scalars().all()) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Agent types must specify at least one SOP or Skill binding",
            )

    # Validate bindings if they are being updated
    if effective_sop_bindings is not None or effective_skill_bindings is not None:
        role_for_validation = effective_role_id or agent_type.role_id
        binding_errors = await validate_bindings(
            db=db,
            role_id=role_for_validation,
            sop_bindings=effective_sop_bindings or [],
            skill_bindings=effective_skill_bindings or [],
        )
        if binding_errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=BindingValidationFailureDetail(
                    error="binding_validation_failed",
                    messages=[e.message for e in binding_errors],
                    errors=binding_errors,
                ).model_dump(mode="json"),
            )

    # Credential-requirement boundary + retired-identity refusal. Runs when any
    # binding-relevant field is touched; "selecting a retired identity" is only
    # refused when identity_id is explicitly submitted (existing references
    # keep loading and are flagged for re-pointing by the read model).
    if (
        "identity_id" in update_data
        or "role_id" in update_data
        or sop_bindings_provided
        or skill_bindings_provided
    ):
        effective_identity_id = (
            update_data["identity_id"]
            if "identity_id" in update_data
            else agent_type.identity_id
        )
        if skill_bindings_provided:
            effective_skill_ids = [
                binding.skill_id for binding in (raw_skill_bindings or [])
            ]
        else:
            existing_skill_ids = await db.execute(
                select(AgentTypeSkillBinding.skill_id).where(
                    AgentTypeSkillBinding.agent_type_id == agent_type.id
                )
            )
            effective_skill_ids = [row[0] for row in existing_skill_ids.all()]
        await enforce_agent_type_binding_guard(
            db,
            identity_id=effective_identity_id,
            role_id=effective_role_id,
            skill_ids=effective_skill_ids,
            check_retired="identity_id" in update_data,
        )

    # Separate binding fields from regular fields to handle binding updates differently
    update_data.pop("sop_bindings", None)
    update_data.pop("skill_bindings", None)

    # Snapshot the plan-validity fields BEFORE applying the update so the
    # push-stamp only fires on a REAL change (a no-op save must not mark the
    # plans outdated). Bindings are compared inside ``set_bindings``.
    impacting_fields = {
        "role_id",
        "system_instruction",
        "input_type",
        "output_type",
        "input_data_type_id",
        "output_data_type_id",
    }

    def _norm(value: Any) -> Any:
        return getattr(value, "value", value)

    prior_config_values = {
        field: _norm(getattr(agent_type, field, None)) for field in impacting_fields
    }

    for field, value in update_data.items():
        setattr(agent_type, field, value)

    await db.flush()

    config_fields_changed = any(
        field in update_data
        and _norm(update_data[field]) != prior_config_values.get(field)
        for field in impacting_fields
    )

    # Update bindings if provided — use raw Pydantic model objects (not dicts)
    if sop_bindings_provided or skill_bindings_provided:
        try:
            await _agent_type_service.set_bindings(
                db=db,
                agent_type_id=agent_type.id,
                sop_bindings=raw_sop_bindings or [],
                skill_bindings=raw_skill_bindings or [],
            )
        except IntegrityError as exc:
            # Race-safe: a concurrent save resubmitting the same bindings can
            # collide on the per-agent-type unique binding index. Surface a
            # precise 409 (per-binding detail) instead of a raw 500.
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=_binding_conflict_detail(exc),
            ) from exc

    await db.refresh(agent_type, attribute_names=["sop_bindings", "skill_bindings"])

    # Invalidate the agent-type visibility permission cache when the agent
    # type's role changed (bindings changes invalidate inside set_bindings).
    if "role_id" in update_data:
        _permission_manager.invalidate_agent_type(agent_type.id)

    # Plan staleness is PUSH-STAMPED at the write path: an impacting field
    # change stamps ``config_changed_at`` so later reads are O(1). The ready
    # optimized plan is retired immediately (kept for reference) so no serving
    # path can use the pre-change composition. Binding changes are stamped by
    # ``set_bindings`` itself (only when the membership actually changed).
    if config_fields_changed:
        try:
            from app.services.agents.config_change_service import (
                AgentConfigChangeService,
            )
            from app.services.agents.optimized_plan_service import (
                OptimizedPlanService,
            )

            await AgentConfigChangeService.mark_agents(db, [agent_type.id])
            await OptimizedPlanService().retire_optimized_plan(db, agent_type.id)
        except Exception as exc:  # noqa: BLE001 — staleness is advisory
            logger.warning(
                "Plan staleness marking failed for agent type %s: %s",
                agent_type.id,
                exc,
            )

    # Recursion/dead-loop validation (may block in strict_block mode)
    claims = get_current_claims(request)
    user_id_str: str | None = claims.get("platform_user_id")
    checked_by = uuid.UUID(user_id_str) if user_id_str else None
    try:
        await get_recursion_validation_service().validate_agent_type(
            agent_type_id=agent_type.id,
            context=SopRecursionCheckContext.update,
            db=db,
            checked_by_user_id=checked_by,
        )
    except RecursionValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "recursion_validation_failed",
                "summary": exc.summary,
                "findings": [
                    {
                        "type": f.finding_type.value,
                        "severity": f.severity.value,
                        "path": f.path_signature,
                        "recommendation": f.recommendation,
                    }
                    for f in exc.findings
                ],
            },
        )

    # Commit the bindings before returning. Plan authoring is EXPLICIT ONLY:
    # an agent-type update never schedules (or spends model time on) plan
    # generation — the current AgentPlan is left untouched and a stale plan is
    # only flagged in the UI (Regenerate plan is an explicit user action).
    await db.commit()

    # Reload with relationships eagerly loaded so the response includes bindings
    result = await db.execute(
        select(AgentType)
        .where(AgentType.id == agent_type.id)
        .options(
            selectinload(AgentType.input_data_type),
            selectinload(AgentType.output_data_type),
            selectinload(AgentType.sop_bindings).selectinload(AgentTypeSopBinding.sop),
            selectinload(AgentType.skill_bindings).selectinload(AgentTypeSkillBinding.skill),
        )
    )
    agent_type = result.scalar_one()
    read = AgentTypeRead.model_validate(agent_type)
    await populate_agent_type_credential_views(db, [agent_type], [read])
    return read


@AgentTypeRouter.post("/{type_id}/regenerate-plan", response_model=AgentTypeRead)
async def regenerate_agent_type_plan(
    type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentTypeRead:
    """Author the implementation plan with the workspace authoring model.

    This is the ONLY implementation-plan generation path (agent create/update
    never author a plan). Preconditions are checked BEFORE any side effect:

    - conversational agent → ``412 plan_generation_unavailable`` /
      ``conversational_agent`` (plans do not exist for conversational agents),
    - no workspace authoring model, or a stored one no longer in the tenant's
      enabled catalogue → ``412 plan_generation_unavailable`` with the
      resolver's ``reason_code`` (never a fallback model).

    When blocked, nothing is written and no serving script version is retired.
    """
    result = await db.execute(
        select(AgentType)
        .where(AgentType.id == type_id)
        .options(
            selectinload(AgentType.sop_bindings),
            selectinload(AgentType.skill_bindings),
        )
    )
    agent_type = result.scalar_one_or_none()
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")

    gate = await _session_service.get_optimization_gate(
        db, agent_type.id, agent_type=agent_type
    )
    if not gate.can_generate_plan:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail={
                "error": "plan_generation_unavailable",
                "reason_code": gate.reason_code,
                "reason": gate.reason,
            },
        )

    # Plan regeneration invalidates serving scripts: any currently compiled
    # script version was authored from the OLD plan. Retire it and clear the
    # serving pointer so the next execution re-runs the LLM, re-authors the
    # composition from the NEW plan, and auto-compiles a matching script.
    from app.services.agents.workflow_generation_settings import (
        AuthoringModelNotConfigured,
    )
    from app.services.script_registry import ScriptRegistryService

    await ScriptRegistryService().retire_serving_versions(
        db, agent_type.id, actor="plan_regeneration"
    )

    try:
        await _plan_generation_service.generate_plan(agent_type, db)
    except AuthoringModelNotConfigured as exc:
        # Race: the authoring model was removed between the gate read and the
        # model call — fail with the structured contract instead of a 500.
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail={
                "error": "plan_generation_unavailable",
                "reason_code": exc.reason_code,
                "reason": exc.message,
            },
        ) from exc

    result = await db.execute(
        select(AgentType)
        .where(AgentType.id == agent_type.id)
        .options(
            selectinload(AgentType.plan),
            selectinload(AgentType.sop_bindings).selectinload(AgentTypeSopBinding.sop),
            selectinload(AgentType.skill_bindings).selectinload(AgentTypeSkillBinding.skill),
        )
    )
    agent_type = result.scalar_one()
    read = AgentTypeRead.model_validate(agent_type)
    read.plan_stale, read.optimized_plan_stale = await _plan_staleness(db, agent_type)
    await populate_agent_type_credential_views(db, [agent_type], [read])
    return read


class OptimizePlanRetireResponse(BaseModel):
    retired: bool
    plans_removed: int


@AgentTypeRouter.post(
    "/{type_id}/optimized-plan/retire", response_model=OptimizePlanRetireResponse
)
async def retire_agent_type_optimized_plan(
    type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> OptimizePlanRetireResponse:
    """Retire ("clear") the optimized plan for an agent type.

    The plan rows are MARKED ``retired`` (kept for reference, never deleted);
    the next Run Agent flow finds no `ready` optimized plan and offers the
    opt-in optimization dialog again — giving the user the opportunity to
    redo the optimization. Serving script versions compiled from the retired
    plan are retired too, so no stale script can shadow the next execution
    (mirrors plan regeneration).
    """
    agent_type = await db.get(AgentType, type_id)
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")

    removed = await _optimized_plan_service.retire_optimized_plan(db, type_id)

    from app.services.script_registry import ScriptRegistryService

    await ScriptRegistryService().retire_serving_versions(
        db, type_id, actor="optimized_plan_retirement"
    )
    await db.commit()
    logger.info(
        "Optimized plan retired for agent_type=%s (%d plan row(s) marked retired)",
        type_id,
        removed,
    )
    return OptimizePlanRetireResponse(retired=True, plans_removed=removed)


@AgentTypeRouter.get(
    "/{type_id}/optimization-gate", response_model=OptimizationGateRead
)
async def get_agent_type_optimization_gate(
    type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> OptimizationGateRead:
    """Return the composed plan/optimize preconditions for an agent type.

    All values are computed (read-only, tenant-scoped). ``reason`` /
    ``reason_code`` describe the FIRST unmet precondition — conversational
    agent → authoring model (unset / no longer enabled) → no successful
    execution — and are ``None`` when ``can_optimize`` is true.
    ``can_generate_plan`` gates the explicit Plan Preview generation (authoring
    model + non-conversational); the execution count does not apply to it.
    """
    agent_result = await db.execute(
        select(AgentType)
        .where(AgentType.id == type_id)
        .options(
            selectinload(AgentType.sop_bindings),
            selectinload(AgentType.skill_bindings),
            selectinload(AgentType.input_data_type),
            selectinload(AgentType.output_data_type),
        )
    )
    agent_type = agent_result.scalar_one_or_none()
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")
    gate = await _session_service.get_optimization_gate(
        db, type_id, agent_type=agent_type
    )
    return OptimizationGateRead(
        can_optimize=gate.can_optimize,
        successful_executions=gate.successful_executions,
        reason=gate.reason,
        can_generate_plan=gate.can_generate_plan,
        workflow_model_configured=gate.workflow_model_configured,
        workflow_model_id=gate.workflow_model_id,
        is_conversational=gate.is_conversational,
        reason_code=gate.reason_code,
        optimization_conversation_available=(
            gate.optimization_conversation_available
        ),
        optimization_conversation_reason_code=(
            gate.optimization_conversation_reason_code
        ),
        optimizer_model_configured=gate.optimizer_model_configured,
        optimizer_model_id=gate.optimizer_model_id,
        optimizer_model_source=gate.optimizer_model_source,
        optimizer_model_reason_code=gate.optimizer_model_reason_code,
        optimization_in_flight=gate.optimization_in_flight,
    )


@AgentTypeRouter.get("/{type_id}/optimized-plan")
async def get_agent_type_optimized_plan(
    type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> dict[str, Any]:
    """Return the current (latest) optimized plan for an agent type."""
    optimized = await _optimized_plan_service.get_latest_optimized_plan(db, type_id)
    if optimized is None:
        raise HTTPException(status_code=404, detail="No optimized plan exists yet")
    return _optimized_plan_payload(optimized)


class OptimizePlanFeedbackRequest(BaseModel):
    feedback: str = Field(min_length=1, max_length=10_000)


@AgentTypeRouter.post("/{type_id}/optimize-plan/feedback")
async def submit_optimize_plan_feedback(
    type_id: uuid.UUID,
    payload: OptimizePlanFeedbackRequest,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> dict[str, Any]:
    """Accumulate user feedback on the current optimized plan: the LLM
    summarizes the feedback (one-shot) and the {created_at, raw_feedback,
    summary, source: "manual"} entry is stored on the plan. ALL stored comments
    are included in the authoring prompt when the optimized plan is regenerated."""
    result = await db.execute(select(AgentType).where(AgentType.id == type_id))
    agent_type = result.scalar_one_or_none()
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")

    try:
        optimized = await _optimized_plan_service.add_feedback(
            agent_type, db, payload.feedback
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await db.commit()

    return {
        "id": str(optimized.id),
        "feedback_comments": optimized.feedback_comments or [],
    }


def _optimized_plan_payload(optimized: Any) -> dict[str, Any]:
    """Serialize an OptimizedImplementationPlan (incl. the new result fields)."""
    plan_steps = optimized.plan_steps or []
    return {
        "id": str(optimized.id),
        "agent_type_id": str(optimized.agent_type_id),
        "agent_plan_id": str(optimized.agent_plan_id),
        "status": optimized.status.value,
        "fully_scripted": optimized.fully_scripted,
        "error": optimized.error,
        "steps": plan_steps,
        "steps_count": len(plan_steps),
        "scripts_authored": sum(
            1 for step in plan_steps
            if isinstance(step, dict) and step.get("python_source")
        ),
        "feedback_comments": optimized.feedback_comments or [],
        "generated_at": optimized.generated_at.isoformat()
        if optimized.generated_at
        else None,
        "updated_at": optimized.updated_at.isoformat()
        if optimized.updated_at
        else None,
    }


@AgentTypeRouter.delete("/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_type(
    type_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> None:
    agent_type = await _get_scoped_agent_type(db, type_id, _contract_tenant_id(request))
    if not agent_type:
        raise HTTPException(status_code=404, detail="Agent type not found")
    if getattr(agent_type, "is_system", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System agent types cannot be deleted",
        )
    await db.delete(agent_type)
    await db.flush()


@AgentTypeRouter.get("/{type_id}/instances", response_model=list[AgentInstanceRead])
async def list_agent_instances(
    type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[AgentInstance]:
    result = await db.execute(
        select(AgentInstance)
        .where(AgentInstance.agent_type_id == type_id)
        .order_by(AgentInstance.created_at.desc())
    )
    return list(result.scalars().all())


# ── Agent Instance Endpoints ───────────────────────────────────────────────────

@AgentInstanceRouter.delete("/{instance_id}", status_code=status.HTTP_204_NO_CONTENT)
async def terminate_agent_instance(
    instance_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "execute")),
) -> None:
    manager = AgentInstanceManager()
    try:
        await manager.close(instance_id, db)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ── Agent OAuth Endpoints ──────────────────────────────────────────────────────


@AgentOAuthRouter.get(
    "/identities/oauth/authorize",
    response_model=AgentIdentityOAuthAuthorizeResponse,
)
async def agent_oauth_authorize(
    request: Request,
    identity_id: uuid.UUID | None = None,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AgentIdentityOAuthAuthorizeResponse:
    """Return the OAuth authorization URL for signing in as an agent user.

    If identity_id is provided, embeds it in the OAuth `state` for token refresh.
    If identity_id is None, the callback will auto-create a new AgentIdentity
    after successful authentication based on the agent user's realm and username.
    """
    # Determine frontend origin from request headers (for dev/prod flexibility)
    # Origin header is reliably sent in CORS requests from the browser
    origin = request.headers.get("origin")
    if not origin:
        # Fallback: extract from referer if origin not present
        referer = request.headers.get("referer", "")
        if referer:
            # Parse origin from referer (e.g., "http://localhost:5173/agents" -> "http://localhost:5173")
            from urllib.parse import urlparse
            parsed = urlparse(referer)
            origin = f"{parsed.scheme}://{parsed.netloc}"
    if not origin or not origin.startswith("http"):
        origin = "http://localhost:5173"  # Default to Vite dev server

    # Build redirect_uri pointing at the frontend callback page (not the API endpoint)
    redirect_uri = f"{origin}/agents/identities/oauth/callback"
    logger.info("[AUTHORIZE] origin=%s, redirect_uri=%s", origin, redirect_uri)

    # Use identity_id as state if provided, else use "new" to signal creation
    state_value = str(identity_id) if identity_id else "new"
    authorization_url = await _identity_service.get_oauth_authorize_url(state_value, redirect_uri)
    return AgentIdentityOAuthAuthorizeResponse(authorization_url=authorization_url)


@AgentOAuthRouter.get("/identities/oauth/callback", response_model=AgentIdentityRead)
async def agent_oauth_callback(
    code: str,
    state: str,
    request: Request,
    db: DbSession,
) -> AgentIdentity:
    """Handle the OAuth callback from the frontend page.

    The frontend AgentOAuthCallbackPage receives the redirect from Keycloak,
    then calls this API endpoint to exchange the code for tokens.

    The redirect_uri must match what was used in the authorize step, which is
    the frontend callback page URL (not this API endpoint).

    This endpoint is public (no auth required) because the frontend callback page
    doesn't have the user's bearer token in the popup window context.

    TODO: Implement proper state validation by storing signed state tokens in Redis
    with user session context, then validating them here.

    If state is a UUID, updates that existing AgentIdentity's tokens.
    If state is "new", creates a new AgentIdentity after fetching user info.
    """
    # Reconstruct redirect_uri using the same logic as authorize step
    # Origin header is reliably sent in CORS requests from the browser
    origin = request.headers.get("origin")
    if not origin:
        # Fallback: extract from referer if origin not present
        referer = request.headers.get("referer", "")
        logger.info("[CALLBACK] referer=%s", referer)
        if referer:
            # Parse origin from referer
            from urllib.parse import urlparse
            parsed = urlparse(referer)
            origin = f"{parsed.scheme}://{parsed.netloc}"
    if not origin or not origin.startswith("http"):
        origin = "http://localhost:5173"  # Default to Vite dev server

    # Build redirect_uri the same way as authorize step
    redirect_uri = f"{origin}/agents/identities/oauth/callback"
    logger.info("[CALLBACK] origin=%s, redirect_uri=%s", origin, redirect_uri)

    if state == "new":
        # Auto-create flow: exchange code, get user info, create identity
        try:
            identity = await _identity_service.create_identity_from_oauth(
                code=code,
                redirect_uri=redirect_uri,
                db=db,
            )
        except AgentOAuthError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return identity
    else:
        # Refresh flow: update existing identity's tokens
        try:
            identity_id = uuid.UUID(state)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid state parameter — expected identity UUID or 'new'")

        try:
            identity = await _identity_service.complete_oauth_flow(
                identity_id=identity_id,
                code=code,
                redirect_uri=redirect_uri,
                db=db,
            )
        except AgentIdentityNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except AgentOAuthError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return identity


# ── ModelConfig Endpoints ──────────────────────────────────────────────────────


@ModelConfigRouter.get("", response_model=list[ModelConfigRead])
async def list_model_configs(
    db: DbSession,
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[ModelConfigRead]:
    configs = await _model_config_service.list_model_configs(db, limit=limit, offset=offset)
    return [ModelConfigRead.model_validate(c) for c in configs]


@ModelConfigRouter.post("", response_model=ModelConfigRead, status_code=status.HTTP_201_CREATED)
async def create_model_config(
    body: ModelConfigCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "create")),
) -> ModelConfigRead:
    from app.core.tenant_context import get_tenant_context

    tenant_context = get_tenant_context(request)
    config = await _model_config_service.create_model_config(
        display_name=body.display_name,
        provider_type=body.provider_type,
        api_base_url=body.api_base_url,
        api_key=body.api_key,
        enabled_models=body.enabled_models,
        db=db,
        tenant_id=tenant_context.tenant_id if tenant_context.is_set else None,
    )
    return ModelConfigRead.model_validate(config)


@ModelConfigRouter.get("/workflow-generation", response_model=WorkflowGenerationModelConfigRead)
async def get_workflow_generation_model(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> WorkflowGenerationModelConfigRead:
    configs = await _model_config_service.list_model_configs(db)
    options: list[WorkflowGenerationModelOption] = []
    for config in configs:
        # Disabled provider configurations are not selectable for authoring.
        if getattr(config, "is_disabled", False):
            continue
        for model_id in config.enabled_models or []:
            options.append(
                WorkflowGenerationModelOption(
                    model_id=model_id,
                    config_id=config.id,
                    config_display_name=config.display_name,
                    provider_type=config.provider_type,
                )
            )

    return WorkflowGenerationModelConfigRead(
        selected_model_id=await get_workflow_generation_model_id(db),
        options=options,
    )


@ModelConfigRouter.put("/workflow-generation", response_model=WorkflowGenerationModelConfigRead)
async def set_workflow_generation_model(
    body: WorkflowGenerationModelConfigUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> WorkflowGenerationModelConfigRead:
    configs = await _model_config_service.list_model_configs(db)
    allowed_model_ids: set[str] = {
        model_id
        for config in configs
        if not getattr(config, "is_disabled", False)
        for model_id in (config.enabled_models or [])
    }
    if body.model_id is not None and body.model_id not in allowed_model_ids:
        raise HTTPException(
            status_code=422,
            detail="Selected workflow generation model is not enabled in any model configuration",
        )

    await set_workflow_generation_model_id(db, body.model_id)
    return await get_workflow_generation_model(db=db, _={})


# ── Per-tenant Assistant Model Configuration ──────────────────────────────────
#
# The assistant ``AgentType`` is seeded with ``is_system=True`` and therefore
# protected from generic UI edit; these dedicated endpoints are the sanctioned
# configuration path for its model binding.  Selection is tenant-scoped: the
# options come from the *current tenant's* Model Configurations and the
# selection is persisted onto the *tenant's own* assistant ``AgentType.model_id``
# (resolved by ``ModelBindingLayer.resolve_model_config`` at conversation time).


@ModelConfigRouter.get("/assistant-model", response_model=AssistantModelConfigRead)
async def get_assistant_model_config(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> AssistantModelConfigRead:
    from sqlalchemy import select

    from app.db.models.agents import AgentType
    from app.services.agents.assistant_seeder import ASSISTANT_AGENT_TYPE_NAME

    # Both queries run on the session-scoped tenant context — they can only
    # ever see the current tenant's model configs and assistant row.
    configs = await _model_config_service.list_model_configs(db)
    options: list[WorkflowGenerationModelOption] = []
    for config in configs:
        for model_id in config.enabled_models or []:
            options.append(
                WorkflowGenerationModelOption(
                    model_id=model_id,
                    config_id=config.id,
                    config_display_name=config.display_name,
                    provider_type=config.provider_type,
                )
            )

    assistant = (
        await db.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalar_one_or_none()

    return AssistantModelConfigRead(
        selected_model_id=assistant.model_id if assistant is not None else None,
        options=options,
    )


@ModelConfigRouter.put("/assistant-model", response_model=AssistantModelConfigRead)
async def set_assistant_model_config(
    body: AssistantModelConfigUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> AssistantModelConfigRead:
    from sqlalchemy import select

    from app.core.tenant_context import get_tenant_context
    from app.db.models.agents import (
        AgentInputType,
        AgentOutputType,
        AgentType,
    )
    from app.services.agents.assistant_seeder import (
        ASSISTANT_AGENT_TYPE_NAME,
        ASSISTANT_SYSTEM_INSTRUCTION,
    )

    configs = await _model_config_service.list_model_configs(db)
    allowed_model_ids: set[str] = {
        model_id
        for config in configs
        if not getattr(config, "is_disabled", False)
        for model_id in (config.enabled_models or [])
    }
    if body.model_id is not None and body.model_id not in allowed_model_ids:
        raise HTTPException(
            status_code=422,
            detail="Selected assistant model is not enabled in any model configuration",
        )

    # Resolve within the session tenant context (same as create-model-config).
    tenant_context = get_tenant_context(request)
    tenant_id: uuid.UUID | None = (
        tenant_context.tenant_id if tenant_context.is_set else None
    )

    assistant = (
        await db.execute(
            select(AgentType).where(AgentType.name == ASSISTANT_AGENT_TYPE_NAME)
        )
    ).scalar_one_or_none()
    if assistant is None:
        # Tenant has no assistant row yet — create it with the seeder's
        # defaults (conversational, system-provided).  No model bound yet.
        assistant = AgentType(
            tenant_id=tenant_id,
            name=ASSISTANT_AGENT_TYPE_NAME,
            description=(
                "System-provided conversational assistant for Control Center "
                "Agents-menu management."
            ),
            system_instruction=ASSISTANT_SYSTEM_INSTRUCTION,
            input_type=AgentInputType.conversation,
            output_type=AgentOutputType.auto,
            is_active=True,
            is_system=True,
        )
        db.add(assistant)
        await db.flush()

    assistant.model_id = body.model_id
    await db.flush()

    return await get_assistant_model_config(db=db, _={})


# ── Per-tenant Optimizer Model Configuration ─────────────────────────────────
#
# The conversational optimizer runs on a workspace-chosen model that is kept
# SEPARATE from the agent type's runtime model. Unset inherits the workspace
# plan-authoring model at read time; a stale/disabled selection is reported
# (never auto-cleared, never substituted). Both endpoints are tenant-scoped:
# options come only from the session tenant's enabled, non-disabled catalogue
# and the write touches only the session tenant's own ``TenantSetting`` row.


def _optimizer_model_options(configs: list[Any]) -> list[OptimizerModelOptionRead]:
    """Catalogue options for the optimizer-model Select (this workspace only)."""
    options: list[OptimizerModelOptionRead] = []
    for config in configs:
        if getattr(config, "is_disabled", False):
            continue
        for model_id in config.enabled_models or []:
            options.append(
                OptimizerModelOptionRead(
                    model_id=model_id,
                    config_id=config.id,
                    config_display_name=config.display_name,
                    provider_type=config.provider_type,
                )
            )
    return options


@ModelConfigRouter.get(
    "/optimizer-model", response_model=OptimizerModelConfigRead
)
async def get_optimizer_model_config(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> OptimizerModelConfigRead:
    """Return the workspace optimizer-model selection and derived state.

    ``selected_model_id`` is the RAW stored value (a stale id stays visible so
    the UI can ask for a re-select); ``effective_model_id`` / ``source``
    describe what optimization would actually use.
    """
    configs = await _model_config_service.list_model_configs(db)
    state = await get_optimizer_model_state(db)
    return OptimizerModelConfigRead(
        selected_model_id=await get_optimizer_model_id(db),
        effective_model_id=state.effective_model_id,
        source=state.source,
        configured=state.configured,
        enabled=state.enabled,
        reason_code=state.reason_code,
        options=_optimizer_model_options(configs),
    )


@ModelConfigRouter.put(
    "/optimizer-model", response_model=OptimizerModelConfigRead
)
async def set_optimizer_model_config(
    body: OptimizerModelConfigUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> OptimizerModelConfigRead:
    """Select the workspace optimizer model (``null`` clears → inherit).

    ``422`` when the id is not enabled in this workspace's catalogue. Clearing
    restores the authoring fallback without writing a second value.
    """
    configs = await _model_config_service.list_model_configs(db)
    allowed_model_ids: set[str] = {
        option.model_id for option in _optimizer_model_options(configs)
    }
    if body.model_id is not None and body.model_id not in allowed_model_ids:
        raise HTTPException(
            status_code=422,
            detail=(
                "Selected optimizer model is not enabled in this workspace's "
                "model catalogue"
            ),
        )

    await set_optimizer_model_id(db, body.model_id)
    await db.flush()
    return await get_optimizer_model_config(db=db, _={})


@ModelConfigRouter.get("/{config_id}", response_model=ModelConfigRead)
async def get_model_config(
    config_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> ModelConfigRead:
    try:
        config = await _model_config_service.get_model_config(config_id, db)
    except ModelConfigNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return ModelConfigRead.model_validate(config)


@ModelConfigRouter.put("/{config_id}", response_model=ModelConfigRead)
async def update_model_config(
    config_id: uuid.UUID,
    body: ModelConfigUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> ModelConfigRead:
    try:
        config = await _model_config_service.update_model_config(
            config_id,
            display_name=body.display_name,
            provider_type=body.provider_type,
            api_base_url=body.api_base_url,
            api_key=body.api_key,
            enabled_models=body.enabled_models,
            db=db,
        )
    except ModelConfigNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return ModelConfigRead.model_validate(config)


@ModelConfigRouter.delete("/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model_config(
    config_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> None:
    try:
        await _model_config_service.delete_model_config(config_id, db)
    except ModelConfigNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ModelConfigConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@ModelConfigRouter.get("/{config_id}/models", response_model=list[str])
async def list_models_for_config(
    config_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[str]:
    """Return the available model names for this config by querying the live provider API.

    Always queries the provider to get the full list of available models,
    regardless of what's currently in enabled_models. This allows users to
    update their model selection when clicking 'Fetch Models' in the UI.
    """
    try:
        return await _model_config_service.list_models_for_config(config_id, db)
    except ModelConfigNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ── Model Usage Guardrail Endpoints ──────────────────────────────────────────
#
# Phase 3.7 rework: each POST creates exactly one (model, period) row.
# A duplicate (model_id, period) returns 409 with a deterministic error
# code so the UI can render the conflict without parsing free text.


@ModelUsageGuardrailRouter.get("/model-usage-limits", response_model=list[ModelUsageGuardrailLimitRead])
async def list_model_usage_limits(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[ModelUsageGuardrailLimitRead]:
    configs = await _model_usage_guardrail_service.list_configurations(db)
    return [ModelUsageGuardrailLimitRead.model_validate(c) for c in configs]


@ModelUsageGuardrailRouter.post(
    "/model-usage-limits",
    response_model=ModelUsageGuardrailLimitRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_model_usage_limit(
    body: ModelUsageGuardrailLimitCreate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "create")),
) -> ModelUsageGuardrailLimitRead:
    try:
        config = await _model_usage_guardrail_service.create_configuration(
            model_id=body.model_id,
            model_name=body.model_name,
            model_config_id=body.model_config_id,
            period=body.period,
            limit_value=body.limit_value,
            unit=body.unit,
            enforcement_posture=body.enforcement_posture,
            is_active=body.is_active,
            details=body.details,
            db=db,
        )
    except ModelGuardrailDuplicatePeriodError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "guardrail_period_conflict",
                "model_config_id": str(exc.model_config_id),
                "period": exc.period.value,
            },
        ) from exc
    except ModelGuardrailModelNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return ModelUsageGuardrailLimitRead.model_validate(config)


@ModelUsageGuardrailRouter.get(
    "/model-usage-limits/{config_id}",
    response_model=ModelUsageGuardrailLimitRead,
)
async def get_model_usage_limit(
    config_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> ModelUsageGuardrailLimitRead:
    config = await _model_usage_guardrail_service.get_configuration(config_id, db)
    if config is None:
        raise HTTPException(status_code=404, detail="Model usage limit not found")
    return ModelUsageGuardrailLimitRead.model_validate(config)


@ModelUsageGuardrailRouter.put(
    "/model-usage-limits/{config_id}",
    response_model=ModelUsageGuardrailLimitRead,
)
async def update_model_usage_limit(
    config_id: uuid.UUID,
    body: ModelUsageGuardrailLimitUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> ModelUsageGuardrailLimitRead:
    payload = body.model_dump(exclude_unset=True)
    config = await _model_usage_guardrail_service.update_configuration(
        config_id,
        db=db,
        **payload,
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Model usage limit not found")
    return ModelUsageGuardrailLimitRead.model_validate(config)


@ModelUsageGuardrailRouter.delete(
    "/model-usage-limits/{config_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_model_usage_limit(
    config_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> None:
    deleted = await _model_usage_guardrail_service.delete_configuration(config_id, db)
    if not deleted:
        raise HTTPException(status_code=404, detail="Model usage limit not found")


@ModelUsageGuardrailRouter.get("/model-usage-posture", response_model=list[ModelUsagePostureRead])
async def get_model_usage_posture(
    db: DbSession,
    refresh: bool = Query(True),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[ModelUsagePostureRead]:
    if refresh:
        await _model_usage_guardrail_service.refresh_posture_snapshots(db)
    postures = await _model_usage_guardrail_service.get_current_posture(db)
    return [ModelUsagePostureRead.model_validate(p) for p in postures]


# ── Model Availability Endpoints ─────────────────────────────────────────────


@ModelAvailabilityRouter.put(
    "/model-configs/{config_id}/disabled",
    response_model=ModelConfigRead,
)
async def set_vendor_disabled(
    config_id: uuid.UUID,
    body: VendorDisabledUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> ModelConfigRead:
    """Toggle vendor-level ``ModelConfig.is_disabled`` and cascade to
    ModelAvailability rows.
    """
    try:
        config = await _model_availability_service.set_vendor_disabled(
            db, config_id, body.is_disabled
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ModelConfigRead.model_validate(config)


@ModelAvailabilityRouter.put(
    "/model-configs/{config_id}/models/{model_name}/disabled",
)
async def set_model_availability(
    config_id: uuid.UUID,
    model_name: str,
    body: ModelAvailabilityUpdate,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "update")),
) -> dict:
    """Toggle per-model availability with ``disabled_reason = manual``."""
    try:
        row = await _model_availability_service.set_model_disabled(
            db, config_id, model_name, body.is_disabled
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "id": str(row.id),
        "model_name": row.model_name,
        "vendor_model_config_id": str(row.vendor_model_config_id),
        "is_disabled": row.is_disabled,
        "disabled_reason": row.disabled_reason.value,
    }


@ModelAvailabilityRouter.get(
    "/model-availability",
    response_model=list[ModelAvailabilityVendorRead],
)
async def get_model_availability(
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[ModelAvailabilityVendorRead]:
    """Return the full vendor → model → guardrail hierarchy.

    The response is a flat list of vendor rows, each carrying the
    effective (vendor-cascaded) model disable state and embedded
    guardrail summaries. The list shape matches the frontend's
    ``ModelAvailabilityHierarchy`` type and the
    ``useModelAvailability`` hook contract.
    """
    from app.schemas.agents import (
        ModelAvailabilityGuardrailSummary,
        ModelAvailabilityModelRead,
    )

    hierarchy = await _model_availability_service.list_hierarchy(db)
    return [
        ModelAvailabilityVendorRead(
            vendor_config_id=v["vendor_model_config_id"],
            vendor_display_name=v["display_name"],
            is_disabled=v["is_disabled"],
            models=[
                ModelAvailabilityModelRead(
                    model_name=m["model_name"],
                    is_disabled=m["effective_is_disabled"],
                    disabled_reason=m["disabled_reason"],
                    guardrails=[
                        ModelAvailabilityGuardrailSummary(
                            id=g["id"],
                            period=g["period"],
                            limit_value=g["limit_value"],
                            unit=g["unit"],
                            enforcement_posture=g["enforcement_posture"],
                            is_active=g["is_active"],
                            usage_value=g["usage_value"],
                            posture_state=g["posture_state"],
                        )
                        for g in m["guardrails"]
                    ],
                )
                for m in v["models"]
            ],
        )
        for v in hierarchy
    ]


@ModelAvailabilityRouter.post(
    "/preflight/availability",
    response_model=PreflightAvailabilityResponse,
    # The Agent Runtime pre-execution check is permission-gated the same
    # way the rest of the guardrail surface is — it is a runtime/control
    # plane contract, not a public endpoint.
    dependencies=[Depends(require_permission(RT_AGENT, "read"))],
)
async def preflight_availability(
    body: PreflightAvailabilityRequest,
    db: DbSession,
) -> PreflightAvailabilityResponse:
    """Pre-execution availability check used by Agent Runtime before dispatch.

    Returns ``allowed=True`` when the supplied model is enabled by at
    least one vendor; otherwise returns a deny verdict with a stable
    ``blocked_by`` token (model_disabled / vendor_disabled /
    model_not_found).
    """
    outcome = await _model_availability_service.check_availability(
        db, model_name=body.model_id, vendor_config_id=body.vendor_model_config_id
    )
    return PreflightAvailabilityResponse(
        allowed=outcome.allowed,
        reason=outcome.reason,
        disabled_reason=outcome.disabled_reason,
        blocked_by=outcome.blocked_by,
    )


# ── Runtime Control Endpoints ───────────────────────────────────────────────


def _topology_statuses(include_terminal: bool) -> list[AgentJobStatus]:
    """Status list for the live topology projection.

    ``waiting_for_human`` is a non-terminal live state — jobs paused for a
    human intervention must stay visible on the runtime monitor.
    ``include_terminal=true`` means ALL terminal jobs (no recency window);
    otherwise recently-terminal jobs join the live set via the controller's
    ``recent_minutes`` window.
    """
    statuses = [
        AgentJobStatus.queued,
        AgentJobStatus.running,
        AgentJobStatus.waiting_for_human,
    ]
    if include_terminal:
        statuses += [
            AgentJobStatus.completed,
            AgentJobStatus.failed,
            AgentJobStatus.terminated,
        ]
    return statuses


def _runtime_topology_read(projection: Any) -> RuntimeTopologyRead:
    """Serialize a ``RuntimeTopologyProjection`` into the response schema.

    Shared by the REST endpoint and the SSE stream so the pushed payload is
    byte-for-byte the same shape as the polled one (no push/pull drift).
    """
    return RuntimeTopologyRead(
        nodes=[
            RuntimeTopologyNodeRead(
                session_id=node.session_id,
                agent_type_id=node.agent_type_id,
                agent_type_name=node.agent_type_name,
                status=node.status,
                depth_from_root=node.depth_from_root,
                parent_session_id=node.parent_session_id,
                started_at=node.started_at,
                created_at=node.created_at,
                termination_category=node.termination_category,
                kind=node.kind,
                title=node.title,
                needs_intervention=node.needs_intervention,
                trigger_source=node.trigger_source,
                trigger_source_label=node.trigger_source_label,
                trigger_user_label=node.trigger_user_label,
                trigger_user_id=node.trigger_user_id,
                schedule_id=node.schedule_id,
                schedule_cron=node.schedule_cron,
                schedule_description=node.schedule_description,
                trigger_client_id=node.trigger_client_id,
                trigger_client_name=node.trigger_client_name,
                tool_calls=[
                    ToolCallRouteRead(
                        tool_name=call.tool_name,
                        mcp_slug=call.mcp_slug,
                        called_at=call.called_at,
                        route_type=call.route_type,
                    )
                    for call in node.tool_calls
                ],
            )
            for node in projection.nodes
        ],
        edges=[
            RuntimeTopologyEdgeRead(
                parent_session_id=edge.parent_session_id,
                child_session_id=edge.child_session_id,
                depth_from_root=edge.depth_from_root,
            )
            for edge in projection.edges
        ],
        root_session_ids=projection.root_session_ids,
    )


async def _compute_runtime_topology(
    db: DbSession,
    include_terminal: bool,
    max_nodes: int,
    recent_minutes: int,
) -> RuntimeTopologyRead:
    """Compute the topology projection with the live/terminal status split."""
    projection = await _runtime_topology_controller.get_active_topology(
        db,
        include_statuses=_topology_statuses(include_terminal),
        max_nodes=max_nodes,
        recent_minutes=recent_minutes,
    )  # include_conversations and include_instances default to True
    return _runtime_topology_read(projection)


@RuntimeControlRouter.get("/topology", response_model=RuntimeTopologyRead)
async def get_runtime_topology(
    db: DbSession,
    include_terminal: bool = Query(False),
    max_nodes: int = Query(200, ge=1, le=1000),
    recent_minutes: int = Query(
        30,
        ge=0,
        le=10080,
        description=(
            "Include terminal jobs (completed/failed/terminated) whose "
            "completion time (completed_at, falling back to created_at) is "
            "within this many minutes, so just-finished runs stay visible "
            "on the live map. 0 disables the window; include_terminal=true "
            "supersedes it (all terminal jobs, no window)."
        ),
    ),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> RuntimeTopologyRead:
    """Return the live runtime topology projection for the Agent Runtime Monitor.

    Includes jobs in live states (queued / running / waiting_for_human)
    plus — within the ``recent_minutes`` window — recently terminal jobs
    (completed_at, falling back to created_at, inside the window), so a
    just-finished run and its recorded tool routes remain visible. The
    existing "terminal direct children of included jobs" logic then pulls
    in their children. Everything respects the ``max_nodes`` budget
    (ordered by created_at desc, live statuses first).

    ``include_terminal=true`` keeps its existing meaning — ALL terminal
    jobs are returned regardless of age (no window). ``recent_minutes=0``
    disables the recent-terminal window entirely.
    """
    return await _compute_runtime_topology(db, include_terminal, max_nodes, recent_minutes)


# ── Runtime topology SSE stream ──────────────────────────────────────────────

# Cadence of the server-side projection recompute (~2s per the tech spec).
TOPOLOGY_STREAM_POLL_SECONDS = 2.0
# SSE comment keep-alive interval so proxies/load balancers do not close an
# idle connection (~15s per the tech spec).
TOPOLOGY_STREAM_HEARTBEAT_SECONDS = 15.0
# Generous max lifetime — the stream closes and browser EventSource clients
# reconnect naturally, keeping connections and server tasks bounded.
TOPOLOGY_STREAM_MAX_LIFETIME_SECONDS = 600.0

# The stream path is registered in JWTAuthMiddleware.PUBLIC_PATHS because it
# authenticates ITSELF via the ``?token=`` query param (EventSource cannot set
# Authorization headers) — same pattern as the Communication Hub chat
# WebSocket (``WebSocketServer.authenticate`` in ``app/api/ws/chat.py``).


async def _authenticate_stream_request(
    request: Request, token: str | None
) -> tuple[dict | None, bool]:
    """Validate the SSE stream JWT and return ``(claims, is_super_admin)``.

    Token source precedence:
      1. ``?token=`` query param — the EventSource path (browser EventSource
         cannot set request headers).
      2. ``Authorization: Bearer`` header — for header-capable clients.

    When the auth middleware already validated an Authorization header (its
    identity is on ``request.state``), those claims are reused. Validation
    goes through the same tier pipeline the middleware uses
    (``validate_raw_token``: super admin → OIDC registry → legacy client),
    mirroring the Communication Hub chat WebSocket authenticate pattern.
    """
    identity = getattr(request.state, "identity", None)
    if identity:
        return identity, bool(getattr(request.state, "is_super_admin", False))

    if not token:
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            token = header[len("Bearer "):]
    if not token:
        return None, False

    return await validate_raw_token(token)


async def _topology_stream_events(
    db: DbSession,
    *,
    include_terminal: bool,
    max_nodes: int,
    recent_minutes: int,
) -> AsyncGenerator[str, None]:
    """SSE event generator: hash-gated payload emission + heartbeat keep-alives.

    - Recomputes the projection every ~2s with the SAME controller call and
      query parameters as the REST endpoint.
    - Emits the full ``RuntimeTopologyRead`` JSON as ``data:`` ONLY when its
      SHA-256 hash differs from the last emission — unchanged state costs the
      client nothing.
    - Emits a ``: heartbeat`` comment when the connection would otherwise be
      silent for ~15s.
    - Stops cleanly after the max lifetime (clients reconnect naturally via
      EventSource auto-reconnect). A client disconnect cancels the generator
      (Starlette tears the stream down), which the ``finally`` below logs —
      the same contract as the execution-log stream endpoint.
    """
    last_hash: str | None = None
    last_write = time.monotonic()
    deadline = time.monotonic() + TOPOLOGY_STREAM_MAX_LIFETIME_SECONDS
    try:
        while True:
            if time.monotonic() >= deadline:
                logger.info("Runtime topology stream closing: max lifetime reached")
                return
            try:
                payload = (
                    await _compute_runtime_topology(
                        db, include_terminal, max_nodes, recent_minutes
                    )
                ).model_dump_json()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A transient projection failure must not kill the connection —
                # skip this tick; heartbeats keep the socket warm.
                logger.exception("Runtime topology stream: projection computation failed")
                payload = None

            now = time.monotonic()
            if payload is not None:
                digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                if digest != last_hash:
                    last_hash = digest
                    last_write = now
                    yield f"data: {payload}\n\n"
            if now - last_write >= TOPOLOGY_STREAM_HEARTBEAT_SECONDS:
                last_write = now
                yield ": heartbeat\n\n"
            await asyncio.sleep(TOPOLOGY_STREAM_POLL_SECONDS)
    except (asyncio.CancelledError, GeneratorExit):
        logger.info("Runtime topology stream cancelled: client disconnected")
        raise


@RuntimeControlRouter.get("/topology/stream")
async def stream_runtime_topology(
    request: Request,
    db: DbSession,
    token: str | None = Query(
        None,
        description=(
            "JWT passed as a query parameter — browser EventSource cannot set "
            "Authorization headers (same pattern as the Communication Hub chat "
            "WebSocket)."
        ),
    ),
    include_terminal: bool = Query(False),
    max_nodes: int = Query(200, ge=1, le=1000),
    recent_minutes: int = Query(30, ge=0, le=10080),
) -> StreamingResponse:
    """Server-sent-events stream of the live runtime topology projection.

    The payload contract is identical to ``GET /agents/runtime/topology`` (the
    same ``RuntimeTopologyRead`` JSON). Events are emitted only when the
    projection actually changes (content-hash comparison); ``: heartbeat``
    comments keep the connection alive through idle periods. Auth: the JWT is
    accepted via the ``?token=`` query param or the ``Authorization`` header,
    and the SAME agent-read permission as the REST endpoint is enforced
    BEFORE the stream opens (401 for a bad token, 403 for a denied
    permission — no events are ever sent on a rejected connection).
    """
    claims, is_super_admin = await _authenticate_stream_request(request, token)
    if claims is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing authentication token",
        )
    # Same permission as GET /agents/runtime/topology — permission parity.
    await authorize_identity(db, claims, RT_AGENT, "read", is_super_admin=is_super_admin)

    return StreamingResponse(
        _topology_stream_events(
            db,
            include_terminal=include_terminal,
            max_nodes=max_nodes,
            recent_minutes=recent_minutes,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Disable intermediary buffering so events flush immediately.
            "X-Accel-Buffering": "no",
        },
    )


@RuntimeControlRouter.post(
    "/terminal-jobs/purge",
    response_model=RuntimeTerminalJobPurgeRead,
)
async def purge_terminal_jobs(
    db: DbSession,
    older_than_hours: int = Query(
        24,
        ge=0,
        le=8760,
        description=(
            "Delete AgentJob rows with status in {completed, failed} whose "
            "updated_at is older than this many hours. Defaults to 24h; "
            "pass 0 to purge all terminal jobs."
        ),
    ),
    _: dict = Depends(require_permission(RT_AGENT, "delete")),
) -> RuntimeTerminalJobPurgeRead:
    """Purge completed/failed agent jobs to release database resources.

    The runtime control dashboard intentionally only shows *live* runs
    (queued + running). Terminal jobs are kept for audit and observability
    for a configurable retention window, but operators can force a purge
    earlier than the retention horizon via this endpoint.

    Includes ``terminated`` sessions (operator-initiated
    cancellations) alongside ``completed`` and ``failed`` so they
    count toward the same retention horizon.

    Deletion cascades to ``agent_run_relationships`` (FK ON DELETE
    CASCADE) and to ``session_logs`` rows that reference the session
    through the application-level delete path.
    """
    from sqlalchemy import delete as sql_delete

    from app.db.models.agents import AgentJob, AgentJobStatus

    statuses = [
        AgentJobStatus.completed,
        AgentJobStatus.failed,
        AgentJobStatus.terminated,
    ]
    cutoff = datetime.now(UTC) - timedelta(hours=older_than_hours)

    # Count before deletion so the response can show the remaining terminal
    # population (which is the same set, just minus what we deleted).
    count_stmt = select(func.count(AgentJob.id)).where(AgentJob.status.in_(statuses))
    if older_than_hours > 0:
        count_stmt = count_stmt.where(AgentJob.updated_at < cutoff)
    total_before = (await db.execute(count_stmt)).scalar_one()

    delete_stmt = sql_delete(AgentJob).where(AgentJob.status.in_(statuses))
    if older_than_hours > 0:
        delete_stmt = delete_stmt.where(AgentJob.updated_at < cutoff)
    delete_result = await db.execute(delete_stmt)
    purged = delete_result.rowcount or 0

    await db.commit()

    return RuntimeTerminalJobPurgeRead(
        purged_count=purged,
        remaining_terminal_count=max(total_before - purged, 0),
        cutoff=cutoff,
        statuses=statuses,
    )


@RuntimeControlRouter.post("/terminate", response_model=TerminationRequestRead)
async def request_runtime_termination(
    body: RuntimeTerminateRequest,
    request: Request,
    db: DbSession,
) -> TerminationRequestRead:
    """Submit a permission-gated runtime terminate request.

    This endpoint returns explicit policy-denial reasons and always records
    termination request outcomes in Control Center persistence.
    """
    from app.db.models.identity import Identity
    from app.db.models.platform_user import PlatformUser
    from app.db.tenant_scoping import execute_unscoped
    from app.services.permissions.permission_engine import PermissionEngine

    claims = get_current_claims(request)
    sub: str | None = claims.get("sub")
    if not sub:
        raise HTTPException(status_code=403, detail="No identity claims found.")

    # Identity-plane lookups (FIX-20260929-221449): resolving WHO is
    # requesting the termination (PlatformUser by sub, canonical human
    # Identity by subject) is platform-level — tenant-scope-exempt.
    user_result = await execute_unscoped(
        db, select(PlatformUser).where(PlatformUser.sub == sub)
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=403,
            detail="User not found in platform. Please re-authenticate.",
        )

    identity_result = await execute_unscoped(
        db, select(Identity).where(Identity.subject == sub)
    )
    identity = identity_result.scalar_one_or_none()
    if identity is None:
        raise HTTPException(
            status_code=403,
            detail="Identity not found in platform. Please re-authenticate.",
        )

    auth = await PermissionEngine().authorize(
        db=db,
        user_id=user.id,
        module=RT_AGENT,
        action="execute",
        resource_id="*",
        resource_tags={},
    )

    try:
        request_record = await _termination_orchestrator.request_termination(
            target_session_id=body.target_session_id,
            requested_by_user_id=identity.id,
            scope=body.termination_scope,
            operator_reason=body.operator_reason,
            db=db,
            can_terminate=auth.allowed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TerminationDeniedError as exc:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "termination_permission_denied",
                "reason": exc.reason,
            },
        )

    return TerminationRequestRead.model_validate(request_record)


@RuntimeControlRouter.get(
    "/terminate/{request_id}",
    response_model=list[TerminationCascadeOutcomeRead],
)
async def get_runtime_termination_outcomes(
    request_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[TerminationCascadeOutcomeRead]:
    request_record = await _termination_orchestrator.get_termination_request(request_id, db)
    if request_record is None:
        raise HTTPException(status_code=404, detail="Termination request not found")

    outcomes = await _termination_orchestrator.get_cascade_outcomes(request_id, db)
    return [TerminationCascadeOutcomeRead.model_validate(o) for o in outcomes]


@RuntimeControlRouter.get("/policy-events", response_model=list[ExecutionLogEntryRead])
async def list_runtime_policy_events(
    db: DbSession,
    session_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    _: dict = Depends(require_permission(RT_AGENT, "read")),
) -> list[ExecutionLogEntryRead]:
    """List structured runtime policy events for dashboard/log correlation."""
    from app.db.models.session_logs import ExecutionEventCategory, ExecutionLogEntry

    # execution_logs is a parent-scoped table: joining the tenant-scoped
    # AgentJob parent constrains the events to the request's tenant in
    # tenant context (the FK guarantees the parent, so the inner join does
    # not change the row set in single-tenant mode).
    stmt = (
        select(ExecutionLogEntry)
        .join(AgentJob, AgentJob.id == ExecutionLogEntry.session_id)
        .where(
            ExecutionLogEntry.event_category.in_(
                [
                    ExecutionEventCategory.guardrail,
                    ExecutionEventCategory.validation,
                    ExecutionEventCategory.termination,
                    ExecutionEventCategory.posture,
                ]
            )
        )
    )
    if session_id is not None:
        stmt = stmt.where(ExecutionLogEntry.session_id == session_id)

    result = await db.execute(
        stmt.order_by(ExecutionLogEntry.timestamp.desc(), ExecutionLogEntry.id.desc()).limit(limit)
    )
    entries = list(result.scalars().all())
    entries.reverse()
    return [ExecutionLogEntryRead.model_validate(e) for e in entries]

