"""Pydantic v2 schemas for Agent management."""
import enum
import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import inspect as sa_inspect

from app.db.models.agents import (
    AgentIdentityKind,
    AgentIdentityStatus,
    AgentIdentityType,
    AgentInputType,
    AgentInstanceStatus,
    AgentJobStatus,
    AgentOutputType,
    AgentPlanStatus,
    AgentResultValidationStatus,
    AgentTokenStatus,
    GuardrailConversationalContinuationPolicy,
    GuardrailConversationalTokenVisibilityMode,
    GuardrailTokenEnforcementMode,
    GuardrailTokenFallbackMode,
    SessionStopCategory,
    SessionStopReason,
    ModelProvider,
)
from app.schemas.agent_type_bindings import (
    CredentialRequirementServer,
    SkillBindingCreate,
    SkillBindingResponse,
    SopBindingCreate,
    SopBindingResponse,
)
from app.db.models.model_guardrail_configuration import (
    ModelGuardrailEnforcementPosture,
    ModelGuardrailPeriod,
    ModelUsageUnit,
)
from app.db.models.model_availability import ModelAvailabilityDisabledReason
from app.db.models.model_usage_posture import ModelUsagePosturePeriod, ModelUsagePostureState
from app.db.models.session_logs import ExecutionActorType, ExecutionEventCategory
from app.db.models.termination_cascade_outcome import TerminationOutcome
from app.db.models.termination_request import (
    TerminationPermissionEvaluationOutcome,
    TerminationRequestStatus,
    TerminationScope,
)
from app.services.agents.io_contract import DeclaredResultType, describe_agent_contract

_MIN_MAX_ITERATIONS = 1
_MAX_MAX_ITERATIONS = 1000
_MIN_MAX_DELEGATION_DEPTH = 0
_MIN_MAX_DELEGATED_STEPS = 0
_MAX_MAX_DELEGATED_STEPS = 5000
_MIN_EXECUTION_TIMEOUT_SECONDS = 1
_MAX_EXECUTION_TIMEOUT_SECONDS = 86400
_MIN_TOKEN_BUDGET = 1
_MAX_TOKEN_BUDGET = 10_000_000


def _validate_guardrail_contract(
    *,
    input_type: AgentInputType,
    guardrail_max_iterations: int,
    guardrail_max_delegation_depth: int,
    guardrail_max_delegated_steps: int,
    guardrail_execution_timeout_seconds: int,
    guardrail_token_budget: int | None,
    guardrail_token_enforcement_mode: GuardrailTokenEnforcementMode,
) -> None:
    if not (_MIN_MAX_ITERATIONS <= guardrail_max_iterations <= _MAX_MAX_ITERATIONS):
        raise ValueError(
            f"guardrail_max_iterations must be between {_MIN_MAX_ITERATIONS} and {_MAX_MAX_ITERATIONS}"
        )
    # Max Delegation Depth has NO platform upper bound — any non-negative
    # integer is accepted.  The configured value is the sole depth limit.
    if guardrail_max_delegation_depth < _MIN_MAX_DELEGATION_DEPTH:
        raise ValueError(
            f"guardrail_max_delegation_depth must be >= {_MIN_MAX_DELEGATION_DEPTH}"
        )
    if not (
        _MIN_MAX_DELEGATED_STEPS
        <= guardrail_max_delegated_steps
        <= _MAX_MAX_DELEGATED_STEPS
    ):
        raise ValueError(
            f"guardrail_max_delegated_steps must be between {_MIN_MAX_DELEGATED_STEPS} and {_MAX_MAX_DELEGATED_STEPS}"
        )
    if not (
        _MIN_EXECUTION_TIMEOUT_SECONDS
        <= guardrail_execution_timeout_seconds
        <= _MAX_EXECUTION_TIMEOUT_SECONDS
    ):
        raise ValueError(
            "guardrail_execution_timeout_seconds must be between "
            f"{_MIN_EXECUTION_TIMEOUT_SECONDS} and {_MAX_EXECUTION_TIMEOUT_SECONDS}"
        )
    if guardrail_token_budget is not None and not (
        _MIN_TOKEN_BUDGET <= guardrail_token_budget <= _MAX_TOKEN_BUDGET
    ):
        raise ValueError(
            f"guardrail_token_budget must be between {_MIN_TOKEN_BUDGET} and {_MAX_TOKEN_BUDGET} when provided"
        )

    if (
        input_type == AgentInputType.conversation
        and guardrail_token_enforcement_mode == GuardrailTokenEnforcementMode.enforce
    ):
        raise ValueError(
            "Conversational agent types cannot use hard token enforcement mode; use observe mode"
        )


# ── Plan / Topology Schemas ────────────────────────────────────────────────────


class PlanOutputMode(str, enum.Enum):
    """How the final user-facing output of a workflow is produced (Software 3.0).

    - ``deterministic``: assembled from tool data (typed JSON, or markdown/HTML
      rendered from ``output_template``) — no model call.
    - ``llm_render``: open-ended prose needing semantic judgment — one final
      LLM semantic-bridge render step.
    """

    deterministic = "deterministic"
    llm_render = "llm_render"


class PlanStepRead(BaseModel):
    model_config = {"from_attributes": True}

    order: int
    #: Optional parent step ``order`` — flat steps render as a tree when set.
    parent_order: int | None = None
    type: str
    name: str
    description: str | None = None
    # Software 3.0 scriptability marks (set by the plan-generating LLM):
    # - scriptable: False marks a step that genuinely needs a model
    #   (semantic bridging / judgment / interaction).
    # - output_mode / output_template (on the final step) decide whether the
    #   final result is assembled deterministically or LLM-rendered.
    scriptable: bool = True
    output_mode: PlanOutputMode | None = None
    output_template: str | None = None
    # Script linkage (E4a): populated when the step is backed by a compiled script.
    script_definition_id: uuid.UUID | None = None
    script_version_id: uuid.UUID | None = None


class TopologyNodeRead(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    type: str
    label: str
    meta: dict[str, Any] | None = None
    usage: str | None = None


class TopologyEdgeRead(BaseModel):
    model_config = {"from_attributes": True}

    source: str
    target: str
    label: str | None = None
    style: str | None = None


class AgentPlanRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_type_id: uuid.UUID
    plan_steps: list[PlanStepRead] = []
    topology_nodes: list[TopologyNodeRead] = []
    topology_edges: list[TopologyEdgeRead] = []
    generation_status: AgentPlanStatus
    generation_error: str | None = None
    agent_config_hash: str | None = None
    generated_at: datetime | None = None

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "AgentPlanRead":  # type: ignore[override]
        """Extract topology_nodes/topology_edges from the JSON topology column."""
        if hasattr(obj, "topology"):  # ORM AgentPlan object
            topology: dict[str, Any] = obj.topology or {}
            data = {
                "id": obj.id,
                "agent_type_id": obj.agent_type_id,
                "plan_steps": obj.plan_steps or [],
                "topology_nodes": topology.get("nodes", []),
                "topology_edges": topology.get("edges", []),
                "generation_status": obj.generation_status,
                "generation_error": obj.generation_error,
                "agent_config_hash": obj.agent_config_hash,
                "generated_at": obj.generated_at,
            }
            return super().model_validate(data, **kwargs)
        return super().model_validate(obj, **kwargs)


# ── Agent Role Schemas ─────────────────────────────────────────────────────────


class AgentRoleCreate(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    description: str | None = None
    sop_ids: list[uuid.UUID] = []
    skill_ids: list[uuid.UUID] = []


class AgentRoleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    sop_ids: list[uuid.UUID] | None = None
    skill_ids: list[uuid.UUID] | None = None


class AgentRoleRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: str | None
    sop_ids: list[uuid.UUID] = []
    skill_ids: list[uuid.UUID] = []
    created_at: datetime
    updated_at: datetime

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "AgentRoleRead":  # type: ignore[override]
        """Extract sop_ids / skill_ids without triggering lazy relationship loads."""
        if hasattr(obj, "__tablename__"):
            sop_ids: list[uuid.UUID] = []
            skill_ids: list[uuid.UUID] = []

            try:
                insp = sa_inspect(obj)
                if "sop_assignments" not in insp.unloaded:
                    sop_ids = [a.sop_id for a in obj.sop_assignments]
                if "skill_assignments" not in insp.unloaded:
                    skill_ids = [a.skill_id for a in obj.skill_assignments]
            except Exception:
                # Keep default empty lists when inspection is unavailable.
                pass

            data = {
                "id": obj.id,
                "name": obj.name,
                "description": obj.description,
                "sop_ids": sop_ids,
                "skill_ids": skill_ids,
                "created_at": obj.created_at,
                "updated_at": obj.updated_at,
            }
            return super().model_validate(data, **kwargs)
        return super().model_validate(obj, **kwargs)


class AgentRoleIdentityAssignment(BaseModel):
    """Request body for bulk-assigning identities to a role (or roles to an identity)."""

    identity_ids: list[uuid.UUID] = []


class AgentRoleAssignment(BaseModel):
    """Request body for bulk-assigning roles to an identity."""

    role_ids: list[uuid.UUID] = []


# ── Agent Identity Schemas ─────────────────────────────────────────────────────


class AgentIdentityCreate(BaseModel):
    """Create an agent identity of either kind.

    A ``provider_backed`` identity must supply ``realm_name`` and
    ``realm_username`` (the OIDC principal). A ``built_in`` identity is
    token-free and provider-free, so it needs only ``name``.
    """

    name: Annotated[
        str,
        StringConstraints(min_length=1, max_length=200, pattern=r"^[a-z0-9\-]+$"),
    ]
    identity_kind: AgentIdentityKind = AgentIdentityKind.provider_backed
    identity_type: AgentIdentityType = AgentIdentityType.realm_user
    realm_name: Annotated[
        str, StringConstraints(min_length=1, max_length=200)
    ] | None = None
    realm_username: Annotated[
        str, StringConstraints(min_length=1, max_length=500)
    ] | None = None
    status: AgentIdentityStatus = AgentIdentityStatus.active

    @model_validator(mode="after")
    def _validate_realm_fields_for_kind(self) -> "AgentIdentityCreate":
        """Realm fields are required for provider-backed, forbidden for built-in."""
        if self.identity_kind == AgentIdentityKind.provider_backed:
            missing = [
                field
                for field in ("realm_name", "realm_username")
                if not getattr(self, field)
            ]
            if missing:
                raise ValueError(
                    "realm_name and realm_username are required for a "
                    f"provider-backed agent identity (missing: {', '.join(missing)})"
                )
        else:
            supplied = [
                field
                for field in ("realm_name", "realm_username")
                if getattr(self, field)
            ]
            if supplied:
                raise ValueError(
                    "realm_name and realm_username cannot be set on a built-in "
                    f"agent identity (got: {', '.join(supplied)})"
                )
        return self


class AgentIdentityUpdate(BaseModel):
    """Kind-aware update payload.

    Name and status are always editable. ``realm_name``/``realm_username``
    are meaningful only for provider-backed identities (the service refuses
    them for a built-in identity rather than silently dropping them), and
    ``identity_kind`` is immutable after creation.
    """

    name: Annotated[
        str,
        StringConstraints(min_length=1, max_length=200, pattern=r"^[a-z0-9\-]+$"),
    ] | None = None
    identity_kind: AgentIdentityKind | None = None
    realm_name: str | None = None
    realm_username: str | None = None
    status: AgentIdentityStatus | None = None


class AgentIdentityRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    identity_kind: AgentIdentityKind = AgentIdentityKind.provider_backed
    identity_type: AgentIdentityType
    realm_name: str | None
    realm_username: str | None
    status: AgentIdentityStatus
    token_expires_at: datetime | None
    has_refresh_token: bool = False  # True when an encrypted refresh token is stored
    refresh_token_expires_at: datetime | None = None
    token_status: AgentTokenStatus | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _compute_has_refresh_token(cls, v: Any) -> Any:
        """Derive has_refresh_token from the ORM model without exposing the encrypted token."""
        if not isinstance(v, dict) and hasattr(v, "refresh_token"):
            return {
                "id": v.id,
                "name": v.name,
                "identity_kind": getattr(
                    v, "identity_kind", AgentIdentityKind.provider_backed
                ),
                "identity_type": v.identity_type,
                "realm_name": v.realm_name,
                "realm_username": v.realm_username,
                "status": v.status,
                "token_expires_at": v.token_expires_at,
                "has_refresh_token": v.refresh_token is not None,
                "refresh_token_expires_at": v.refresh_token_expires_at,
                "token_status": v.token_status,
                "created_at": v.created_at,
                "updated_at": v.updated_at,
            }
        return v


class AgentIdentityOAuthAuthorizeResponse(BaseModel):
    """Response from the OAuth authorize endpoint — contains the IdP redirect URL."""

    authorization_url: str


class WorkflowGenerationModelOption(BaseModel):
    model_id: str
    config_id: uuid.UUID
    config_display_name: str
    provider_type: ModelProvider


class WorkflowGenerationModelConfigRead(BaseModel):
    selected_model_id: str | None = None
    options: list[WorkflowGenerationModelOption]


class WorkflowGenerationModelConfigUpdate(BaseModel):
    model_id: str | None = None


# ── Per-tenant Assistant Model Config Schemas ─────────────────────────────────


class AssistantModelConfigRead(BaseModel):
    """Per-tenant assistant model selection (Control Center Assistant)."""

    selected_model_id: str | None = None
    options: list[WorkflowGenerationModelOption]


class AssistantModelConfigUpdate(BaseModel):
    model_id: str | None = None


# ── Agent Job Schemas ──────────────────────────────────────────────────────────


class AgentJobCreate(BaseModel):
    agent_type_id: uuid.UUID
    input_data: dict[str, Any] | None = None


class AgentOptimizeRequest(BaseModel):
    """Trigger a dedicated optimization execution for an agent type.

    Optimization is its own action — it never reuses a normal run's task input.
    """

    agent_type_id: uuid.UUID


class OptimizationGateRead(BaseModel):
    """Composed plan/optimize preconditions for the Optimize + Generate-plan actions.

    ``can_optimize`` / ``successful_executions`` / ``reason`` keep their original
    meaning; the remaining fields are additive so the UI can explain WHICH
    precondition is unmet (conversational → authoring model → executions).
    """

    can_optimize: bool
    successful_executions: int
    reason: str | None = None
    #: Base-plan generation precondition: authoring model configured AND the
    #: agent is not conversational (the execution count does not apply).
    can_generate_plan: bool = False
    #: Derived authoring-model state ("not configured / re-select" is false).
    workflow_model_configured: bool = False
    #: Raw stored authoring model id — echoed even when no longer available.
    workflow_model_id: str | None = None
    is_conversational: bool = False
    reason_code: str | None = None
    #: Optimization-CONVERSATION entry (a mode of the agent itself): available
    #: for typed and conversational subjects, with a reason when work cannot
    #: start. Independent of the one-shot ``can_optimize`` precondition.
    optimization_conversation_available: bool = False
    optimization_conversation_reason_code: str | None = None
    #: Derived optimizer-model state: an explicit workspace selection or the
    #: inherited plan-authoring model (never the agent's runtime model).
    optimizer_model_configured: bool = False
    optimizer_model_id: str | None = None
    optimizer_model_source: str | None = None
    optimizer_model_reason_code: str | None = None
    #: An optimization run (``optimize-and-verify``) is queued/running/paused
    #: for this agent type right now. The UI shows progress and re-reads the
    #: plan when this flips back to false.
    optimization_in_flight: bool = False


class AgentJobStatusRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_type_id: uuid.UUID
    status: AgentJobStatus
    stop_category: SessionStopCategory | None = None
    stop_reason: SessionStopReason | None = None
    stop_details: dict[str, Any] | None = None
    started_at: datetime | None
    completed_at: datetime | None
    output_data: dict[str, Any] | str | list[Any] | None = None
    error_message: str | None
    created_at: datetime
    agent_type_name: str | None = None
    triggered_by_user_name: str | None = None
    output_id: uuid.UUID | None = None  # FK to AgentOutput for typed outputs
    output_type: AgentOutputType | None = None  # Resolved from AgentType; None for legacy records
    #: Dedicated optimization run (``optimize-and-verify`` command) — flagged in
    #: session lists so operators can tell it apart from business executions.
    is_optimization: bool = False
    # Task 3.12/3.13: envelope facts surfaced as first-class fields so lists
    # can filter without parsing the payload. ``declared_result_type`` is the
    # recorded fact for new rows and is resolved through the read adapter for
    # historical rows (auto → text, conversational → markdown); it is set by
    # the session service as a transient attribute — never written back.
    declared_result_type: str | None = None
    result_validation_status: AgentResultValidationStatus | None = None


class AgentJobRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_type_id: uuid.UUID
    triggered_by_user_id: uuid.UUID | None
    input_data: dict[str, Any] | None
    #: Dedicated optimization run (``optimize-and-verify`` command).
    is_optimization: bool = False
    status: AgentJobStatus
    stop_category: SessionStopCategory | None = None
    stop_reason: SessionStopReason | None = None
    stop_details: dict[str, Any] | None = None
    started_at: datetime | None
    completed_at: datetime | None
    output_data: dict[str, Any] | str | list[Any] | None
    error_message: str | None
    conversation_history: list[dict[str, Any]] | None = None
    created_at: datetime
    agent_type_name: str | None = None
    triggered_by_user_name: str | None = None
    output_id: uuid.UUID | None = None  # FK to AgentOutput for typed outputs
    # Task 3.12/3.13: envelope facts (see AgentJobStatusRead).
    declared_result_type: str | None = None
    result_validation_status: AgentResultValidationStatus | None = None


# ── A2A (Agent-to-Agent) Communication Schemas ────────────────────────────────


class A2ARequest(BaseModel):
    """Request to initiate A2A communication through Communication Hub.

    Used by SopOrchestrator to delegate to another agent type.
    """

    target_agent_type_slug: str
    conversation_metadata: dict[str, Any]
    request_payload: dict[str, Any]


class A2AResponse(BaseModel):
    """Response from Communication Hub when A2A request is accepted."""

    receiver_instance_id: str
    session_link_id: str
    status: str  # "accepted" or error message
    receiver_session_id: str | None = None
    response_payload: dict[str, Any] | None = None


class A2ASessionRead(BaseModel):
    """Read schema for agent A2A session records."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    requester_instance_id: str
    receiver_instance_id: str
    receiver_is_dynamic: bool
    session_link_id: str
    status: str
    created_at: datetime
    disconnect_at: datetime | None


# ── ModelConfig Schemas ────────────────────────────────────────────────────


def _validate_optional_base_url(value: str | None) -> str | None:
    """Reject credentials embedded in a model provider base address."""
    if value is None:
        return None
    from app.core.url_sanitizer import UnsafeURLError, sanitize_base_url

    stripped = value.strip()
    if not stripped:
        return stripped
    try:
        return sanitize_base_url(stripped)
    except UnsafeURLError as exc:
        raise ValueError(str(exc)) from exc


class ModelConfigCreate(BaseModel):
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    provider_type: ModelProvider
    api_base_url: str | None = None
    api_key: str | None = None  # Plaintext — encrypted before storage
    enabled_models: list[str] = []  # Allowlist of model IDs; empty = all models allowed

    @field_validator("api_base_url")
    @classmethod
    def _check_api_base_url(cls, value: str | None) -> str | None:
        return _validate_optional_base_url(value)


class ModelConfigUpdate(BaseModel):
    display_name: str | None = None
    provider_type: ModelProvider | None = None
    api_base_url: str | None = None
    api_key: str | None = None  # When omitted, existing credential is unchanged
    enabled_models: list[str] | None = None  # None = leave unchanged; [] = clear allowlist

    @field_validator("api_base_url")
    @classmethod
    def _check_api_base_url(cls, value: str | None) -> str | None:
        return _validate_optional_base_url(value)


class ModelConfigRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    display_name: str
    provider_type: ModelProvider
    api_base_url: str | None
    has_credentials: bool
    enabled_models: list[str]
    is_disabled: bool = False
    created_at: datetime
    updated_at: datetime

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "ModelConfigRead":  # type: ignore[override]
        """Derive has_credentials from encrypted_api_key presence."""
        if hasattr(obj, "encrypted_api_key"):
            from app.core.api_masking import configured_indicator

            data = {
                "id": obj.id,
                "display_name": obj.display_name,
                "provider_type": obj.provider_type,
                "api_base_url": obj.api_base_url,
                "has_credentials": configured_indicator(obj.encrypted_api_key),
                "enabled_models": obj.enabled_models or [],
                "is_disabled": bool(getattr(obj, "is_disabled", False)),
                "created_at": obj.created_at,
                "updated_at": obj.updated_at,
            }
            return super().model_validate(data, **kwargs)
        return super().model_validate(obj, **kwargs)


# ── Model Usage Guardrail Schemas ───────────────────────────────────────────
#
# Phase 3.7 rework: the previous flat per-model row with four period-limit
# columns is replaced by ONE row per (model, period). The body shape below
# creates exactly one guardrail per call. The frontend passes the model
# NAME (the canonical provider-scoped identifier, e.g. "gpt-4.1-nano") as
# ``model_id``; ``model_config_id`` is the resolved vendor UUID so the API
# contract can carry both shapes for backwards compatibility with the
# existing `useAvailableModels` hook. The service resolves the name to a
# ModelConfig in-Python (see ``ModelUsageGuardrailService``).


class ModelUsageGuardrailLimitCreate(BaseModel):
    """Create a single per-period guardrail row.

    The service resolves ``model_id`` (the provider-scoped model name) to a
    ModelConfig UUID and stores the FK + the human-friendly name. Callers
    MAY also pass ``model_config_id`` directly if they already know the
    vendor UUID.
    """

    model_id: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    model_name: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    model_config_id: uuid.UUID | None = None
    period: ModelGuardrailPeriod
    limit_value: int = Field(ge=0)
    unit: ModelUsageUnit = ModelUsageUnit.k
    enforcement_posture: ModelGuardrailEnforcementPosture = (
        ModelGuardrailEnforcementPosture.terminate
    )
    is_active: bool = True
    details: dict[str, Any] | None = None


class ModelUsageGuardrailLimitUpdate(BaseModel):
    """Partial update of a single per-period guardrail row.

    ``model_id`` and ``period`` are immutable (use delete + create to change
    them); everything else can be updated independently.
    """

    limit_value: int | None = Field(default=None, ge=0)
    unit: ModelUsageUnit | None = None
    enforcement_posture: ModelGuardrailEnforcementPosture | None = None
    is_active: bool | None = None
    details: dict[str, Any] | None = None


class ModelUsageGuardrailLimitRead(BaseModel):
    """Read shape for a single per-period guardrail row."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    model_id: uuid.UUID
    model_name: str
    period: ModelGuardrailPeriod
    limit_value: int
    unit: ModelUsageUnit
    enforcement_posture: ModelGuardrailEnforcementPosture
    is_active: bool
    details: dict[str, Any]
    created_at: datetime
    updated_at: datetime


# ── Model Availability Schemas ──────────────────────────────────────────────


class ModelAvailabilityCreate(BaseModel):
    """Create a per-model availability row under a vendor."""

    model_name: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    vendor_model_config_id: uuid.UUID
    is_disabled: bool = False
    disabled_reason: ModelAvailabilityDisabledReason = (
        ModelAvailabilityDisabledReason.manual
    )


class ModelAvailabilityRead(BaseModel):
    """Read shape for a per-model availability row."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    model_name: str
    vendor_model_config_id: uuid.UUID
    is_disabled: bool
    disabled_reason: ModelAvailabilityDisabledReason
    created_at: datetime
    updated_at: datetime


class ModelAvailabilityUpdate(BaseModel):
    """Update payload for a per-model availability row.

    Operators can also use the ``reason`` field to record why a vendor or
    model was disabled, surfacing in the dashboard and execution logs.
    """

    is_disabled: bool
    reason: Annotated[str | None, StringConstraints(max_length=500)] = None


class VendorDisabledUpdate(BaseModel):
    """Update payload for the vendor-level ``ModelConfig.is_disabled`` toggle."""

    is_disabled: bool
    reason: Annotated[str | None, StringConstraints(max_length=500)] = None


class PreflightAvailabilityRequest(BaseModel):
    """Request shape for the Agent Runtime pre-execution availability check.

    ``model_id`` is the provider-scoped model name (e.g. "gpt-4o"); the
    service resolves it to a vendor ModelConfig to evaluate the cascade
    state. ``vendor_model_config_id`` is optional — when omitted, the
    service considers all vendors that offer the model.
    """

    model_id: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    vendor_model_config_id: uuid.UUID | None = None


class PreflightAvailabilityResponse(BaseModel):
    """Response shape for the pre-execution availability check."""

    allowed: bool
    reason: str | None = None
    disabled_reason: ModelAvailabilityDisabledReason | None = None
    blocked_by: Annotated[
        str | None,
        StringConstraints(max_length=64),
    ] = None  # "model_disabled" | "vendor_disabled" | "model_not_found"


class ModelAvailabilityGuardrailSummary(BaseModel):
    """One guardrail row summary as embedded in the hierarchy view."""

    id: uuid.UUID
    period: ModelGuardrailPeriod
    limit_value: int
    unit: ModelUsageUnit
    enforcement_posture: ModelGuardrailEnforcementPosture
    is_active: bool
    usage_value: int | None = None
    posture_state: ModelUsagePostureState | None = None


class ModelAvailabilityModelRead(BaseModel):
    """One model row in the vendor → model hierarchy."""

    model_name: str
    # Effective disable state for this (vendor, model_name) pair —
    # true when the per-model row is disabled OR the vendor is disabled
    # (vendor cascade). Frontend-facing field name is ``is_disabled``
    # so it can be treated as a simple on/off flag in the UI.
    is_disabled: bool
    disabled_reason: ModelAvailabilityDisabledReason
    guardrails: list[ModelAvailabilityGuardrailSummary] = []


class ModelAvailabilityVendorRead(BaseModel):
    """One vendor row in the vendor → model hierarchy.

    Field names are aligned with the frontend
    ``ModelAvailabilityHierarchy = VendorAvailabilityNode[]`` type so
    the dashboard's ``hierarchy.map(vendor => ...)`` and switch handlers
    work without ad-hoc renames.
    """

    vendor_config_id: uuid.UUID
    vendor_display_name: str
    is_disabled: bool
    models: list[ModelAvailabilityModelRead] = []


class ModelUsagePostureRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    model_guardrail_configuration_id: uuid.UUID
    model_id: uuid.UUID
    posture_period: ModelUsagePosturePeriod
    usage_value: int
    limit_value: int
    posture_state: ModelUsagePostureState
    observed_at: datetime
    details: dict[str, Any]


# ── Runtime Control Schemas ────────────────────────────────────────────────


class ToolCallRouteRead(BaseModel):
    """A single tool call resolved to an MCP server slug for route drawing."""

    tool_name: str
    mcp_slug: str
    called_at: datetime | None = None
    # Routing path the call took (``RuntimeToolCall.route_type`` value:
    # system/mcp/a2a).  ``None`` for legacy chat-sourced tool-call rows
    # that predate the runtime tool-call store.
    route_type: str | None = None


class RuntimeTopologyNodeRead(BaseModel):
    session_id: uuid.UUID
    agent_type_id: uuid.UUID
    agent_type_name: str | None = None
    # Phase 3.13/3.16: ``status`` is a free-form string.  For
    # ``kind="agent"`` nodes it carries the ``AgentJobStatus``
    # value (queued/running/completed/failed/terminated).  For
    # ``kind="instance"`` nodes it carries the
    # ``AgentInstanceStatus`` value (created/active/closed/error).
    # For ``kind="conversation"`` nodes it carries the effective
    # *runtime* status — either the literal ``ConversationStatus``
    # value (closed/archived/error) or one of the synthetic runtime
    # values:
    #   - "active" — a backing AgentJob is in {queued, running}
    #   - "sleep"  — the session is open but no agent is currently
    #               driving it (e.g. user opened the chat but hasn't
    #               sent a message yet, or the previous turn's agent
    #               has finished and a new one hasn't started)
    # Frontend renders it via the appropriate i18n key based on
    # ``kind``.
    status: str
    depth_from_root: int
    parent_session_id: uuid.UUID | None = None
    started_at: datetime | None = None
    created_at: datetime
    termination_category: str | None = None
    # Phase 3.13/3.16: distinguishes agent runs ("agent"),
    # conversation sessions ("conversation"), and agent instances
    # ("instance").  Defaults to "agent" for backwards
    # compatibility.
    kind: str = "agent"
    title: str | None = None
    # Whether this node has a pending human-intervention request.
    needs_intervention: bool = False
    # Trigger provenance: who/what triggered this node.
    trigger_source: str = "unknown"
    # Human-readable trigger source label (user display name or schedule name).
    trigger_source_label: str | None = None
    trigger_user_label: str | None = None
    trigger_user_id: uuid.UUID | None = None
    schedule_id: uuid.UUID | None = None
    schedule_cron: str | None = None
    schedule_description: str | None = None
    # The client entity's own details (client-triggered nodes only).
    trigger_client_id: uuid.UUID | None = None
    trigger_client_name: str | None = None
    # Tool-call history (latest first), each resolved to an MCP server slug.
    tool_calls: list[ToolCallRouteRead] = []


class RuntimeTopologyEdgeRead(BaseModel):
    parent_session_id: uuid.UUID
    child_session_id: uuid.UUID
    depth_from_root: int


class RuntimeTopologyRead(BaseModel):
    nodes: list[RuntimeTopologyNodeRead]
    edges: list[RuntimeTopologyEdgeRead]
    root_session_ids: list[uuid.UUID]


class RuntimeTerminalJobPurgeRead(BaseModel):
    """Result of purging completed/failed agent jobs to release resources."""

    purged_count: int
    remaining_terminal_count: int
    cutoff: datetime
    statuses: list[AgentJobStatus]


class RuntimeTerminateRequest(BaseModel):
    target_session_id: uuid.UUID
    termination_scope: TerminationScope = TerminationScope.cascade_subtree
    operator_reason: Annotated[str | None, StringConstraints(max_length=1000)] = None


class TerminationRequestRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    requested_by_user_id: uuid.UUID
    target_agent_job_id: uuid.UUID
    termination_scope: TerminationScope
    permission_evaluation_outcome: TerminationPermissionEvaluationOutcome
    permission_evaluation_reason: str | None = None
    request_status: TerminationRequestStatus
    requested_at: datetime
    completed_at: datetime | None = None


class TerminationCascadeOutcomeRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    termination_request_id: uuid.UUID
    affected_agent_job_id: uuid.UUID
    cascade_level: int
    termination_outcome: TerminationOutcome
    outcome_reason: str | None = None
    processed_at: datetime


# ── Agent Type Schemas ─────────────────────────────────────────────────────────────────────────────────


class AgentTypeCreate(BaseModel):
    name: Annotated[
        str,
        StringConstraints(min_length=1, max_length=200, pattern=r"^[a-z0-9\-]+$"),
    ]
    description: str | None = None
    identity_id: uuid.UUID | None = None
    role_id: uuid.UUID | None = None
    model_id: str | None = None  # Provider-scoped model identifier (e.g., "gpt-4o")
    system_instruction: str | None = None
    input_type: AgentInputType = AgentInputType.none
    input_schema: dict[str, Any] | None = None
    #: Required when ``input_type='text'`` — explains what to provide.
    input_description: str | None = None
    #: Declared result type. Omitted → ``text`` for task agents and
    #: ``markdown`` (forced) for conversational agents. ``auto`` is rejected for
    #: new configurations — the legacy value is readable, never selectable.
    output_type: AgentOutputType | None = None
    output_schema: dict[str, Any] | None = None
    output_data_type_id: uuid.UUID | None = None
    #: Optional input contract (non-conversational agents with input_type
    #: ``typed``). Must resolve inside the calling tenant.
    input_data_type_id: uuid.UUID | None = None
    sop_bindings: list[SopBindingCreate] = []
    skill_bindings: list[SkillBindingCreate] = []
    # System-provided agent types are seeded (never user-created); this
    # field is surfaced for parity with the read schema but the write path
    # ignores it (always False for user-driven creates).
    is_system: bool = False
    guardrail_max_iterations: int = 10
    guardrail_max_delegation_depth: int = 3
    guardrail_max_delegated_steps: int = 20
    guardrail_execution_timeout_seconds: int = 300
    guardrail_token_budget: int | None = None
    guardrail_token_enforcement_mode: GuardrailTokenEnforcementMode = (
        GuardrailTokenEnforcementMode.observe
    )
    guardrail_token_fallback_mode: GuardrailTokenFallbackMode = (
        GuardrailTokenFallbackMode.observe_and_log
    )
    guardrail_conversational_token_visibility_mode: GuardrailConversationalTokenVisibilityMode = (
        GuardrailConversationalTokenVisibilityMode.enabled
    )
    guardrail_conversational_continuation_policy: GuardrailConversationalContinuationPolicy = (
        GuardrailConversationalContinuationPolicy.allow
    )

    @model_validator(mode="after")
    def _validate_guardrails(self) -> "AgentTypeCreate":
        _validate_guardrail_contract(
            input_type=self.input_type,
            guardrail_max_iterations=self.guardrail_max_iterations,
            guardrail_max_delegation_depth=self.guardrail_max_delegation_depth,
            guardrail_max_delegated_steps=self.guardrail_max_delegated_steps,
            guardrail_execution_timeout_seconds=self.guardrail_execution_timeout_seconds,
            guardrail_token_budget=self.guardrail_token_budget,
            guardrail_token_enforcement_mode=self.guardrail_token_enforcement_mode,
        )
        return self


class AgentTypeUpdate(BaseModel):
    name: Annotated[
        str,
        StringConstraints(min_length=1, max_length=200, pattern=r"^[a-z0-9\-]+$"),
    ] | None = None
    description: str | None = None
    identity_id: uuid.UUID | None = None
    role_id: uuid.UUID | None = None
    model_id: str | None = None  # Provider-scoped model identifier
    is_active: bool | None = None
    system_instruction: str | None = None
    input_type: AgentInputType | None = None
    input_schema: dict[str, Any] | None = None
    input_description: str | None = None
    output_type: AgentOutputType | None = None
    output_schema: dict[str, Any] | None = None
    output_data_type_id: uuid.UUID | None = None
    input_data_type_id: uuid.UUID | None = None
    sop_bindings: list[SopBindingCreate] | None = None
    skill_bindings: list[SkillBindingCreate] | None = None
    # System-provided agent types are protected from user-driven mutation;
    # this field is surfaced for schema parity but the write path never
    # applies it (is_system cannot be toggled via REST).
    is_system: bool | None = None
    guardrail_max_iterations: int | None = None
    guardrail_max_delegation_depth: int | None = None
    guardrail_max_delegated_steps: int | None = None
    guardrail_execution_timeout_seconds: int | None = None
    guardrail_token_budget: int | None = None
    guardrail_token_enforcement_mode: GuardrailTokenEnforcementMode | None = None
    guardrail_token_fallback_mode: GuardrailTokenFallbackMode | None = None
    guardrail_conversational_token_visibility_mode: GuardrailConversationalTokenVisibilityMode | None = None
    guardrail_conversational_continuation_policy: GuardrailConversationalContinuationPolicy | None = None

    @model_validator(mode="after")
    def _validate_guardrail_delegation_depth(self) -> "AgentTypeUpdate":
        """Enforce the delegation-depth floor on the update path too.

        Max Delegation Depth has no platform upper bound, but the non-negative
        floor still applies — and the update path is the operator's main editing
        entry point, so it must not accept a value the create path rejects.
        Only the depth field is checked here; the remaining optional guardrail
        bounds are validated by the create contract and left unchanged.
        """
        if (
            self.guardrail_max_delegation_depth is not None
            and self.guardrail_max_delegation_depth < _MIN_MAX_DELEGATION_DEPTH
        ):
            raise ValueError(
                f"guardrail_max_delegation_depth must be >= {_MIN_MAX_DELEGATION_DEPTH}"
            )
        return self


class AgentTypeRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: str | None
    identity_id: uuid.UUID | None
    role_id: uuid.UUID | None
    model_id: str | None
    is_active: bool
    is_system: bool
    system_instruction: str | None
    input_type: AgentInputType
    input_schema: dict[str, Any] | None
    input_description: str | None = None
    output_type: AgentOutputType
    output_schema: dict[str, Any] | None
    output_data_type_id: uuid.UUID | None = None
    output_data_type_name: str | None = None
    plan_stale: bool = False
    #: The latest optimized plan predates the current configuration (any
    #: impacting change — SOP content, skill content/instructions, data types
    #: incl. children, instructions, bindings). Manual regeneration required.
    optimized_plan_stale: bool = False
    output_data_type_slug: str | None = None
    input_data_type_id: uuid.UUID | None = None
    input_data_type_name: str | None = None
    input_data_type_slug: str | None = None
    # ── identity binding view (builtin-agent-identities) ──────────────────
    #: Kind/status of the bound identity, and the bound MCP servers whose
    #: effective credential requirement is ``per_identity`` — enough for the
    #: form to warn that a built-in identity is incompatible, with no extra
    #: endpoint. Populated by the read endpoints; empty when unset.
    identity_kind: AgentIdentityKind | None = None
    identity_status: AgentIdentityStatus | None = None
    per_identity_credential_servers: list[CredentialRequirementServer] = []
    # ── resolved contract (task 2.7) ──────────────────────────────────────
    #: Normalised declared result type (``auto`` reads as ``text`` for task
    #: agents and ``markdown`` for conversational agents).
    declared_result_type: DeclaredResultType = DeclaredResultType.text
    is_conversational: bool = False
    #: Legacy markers — present for pre-change rows; the stored values are
    #: never rewritten.
    legacy_contract: bool = False
    legacy_reasons: list[str] = []
    legacy_auto: bool = False
    typed_without_data_type: bool = False
    legacy_input_schema: bool = False
    legacy_output_schema: bool = False
    input_data_type_guided_representable: bool | None = None
    output_data_type_guided_representable: bool | None = None
    sop_bindings: list[SopBindingResponse] = []
    skill_bindings: list[SkillBindingResponse] = []
    guardrail_max_iterations: int
    guardrail_max_delegation_depth: int
    guardrail_max_delegated_steps: int
    guardrail_execution_timeout_seconds: int
    guardrail_token_budget: int | None
    guardrail_token_enforcement_mode: GuardrailTokenEnforcementMode
    guardrail_token_fallback_mode: GuardrailTokenFallbackMode
    guardrail_conversational_token_visibility_mode: GuardrailConversationalTokenVisibilityMode
    guardrail_conversational_continuation_policy: GuardrailConversationalContinuationPolicy
    created_at: datetime
    updated_at: datetime
    plan: AgentPlanRead | None = None

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "AgentTypeRead":  # type: ignore[override]
        """Build from ORM object, safely loading relationships only when available."""
        if hasattr(obj, "__tablename__"):  # SQLAlchemy ORM instance
            from sqlalchemy import inspect as sa_inspect

            plan: AgentPlanRead | None = None
            sop_bindings: list[SopBindingResponse] = []
            skill_bindings: list[SkillBindingResponse] = []
            input_data_type = None
            output_data_type = None
            try:
                insp = sa_inspect(obj)
                # Only access the plan relationship if it has already been loaded
                if "plan" not in insp.unloaded:
                    plan_orm = obj.plan
                    if plan_orm is not None:
                        plan = AgentPlanRead.model_validate(plan_orm)
                if "input_data_type" not in insp.unloaded:
                    input_data_type = obj.input_data_type
                if "output_data_type" not in insp.unloaded:
                    output_data_type = obj.output_data_type
                # Extract binding data from loaded relationships
                if "sop_bindings" not in insp.unloaded:
                    for b in obj.sop_bindings:
                        sop_bindings.append(
                            SopBindingResponse(
                                id=b.id,
                                sop_id=b.sop_id,
                                sop_name=b.sop.name if b.sop else str(b.sop_id),
                                order=b.order,
                                created_at=b.created_at,
                            )
                        )
                if "skill_bindings" not in insp.unloaded:
                    for b in obj.skill_bindings:
                        skill_bindings.append(
                            SkillBindingResponse(
                                id=b.id,
                                skill_id=b.skill_id,
                                skill_name=b.skill.name if b.skill else str(b.skill_id),
                                order=b.order,
                                created_at=b.created_at,
                            )
                        )
            except Exception:
                pass  # Relationship not loaded or inspect failed

            contract_view = describe_agent_contract(
                stored_result_type=obj.output_type,
                input_type=obj.input_type,
                input_schema=obj.input_schema,
                output_schema=obj.output_schema,
                input_data_type=input_data_type,
                output_data_type=output_data_type,
            )

            data = {
                "id": obj.id,
                "name": obj.name,
                "description": obj.description,
                "identity_id": obj.identity_id,
                "role_id": obj.role_id,
                "model_id": obj.model_id,
                "is_active": obj.is_active,
                "is_system": obj.is_system,
                "system_instruction": obj.system_instruction,
                "input_type": obj.input_type,
                "input_schema": obj.input_schema,
                "input_description": obj.input_description,
                "output_type": obj.output_type,
                "output_schema": obj.output_schema,
                "output_data_type_id": obj.output_data_type_id,
                "output_data_type_name": contract_view.output_data_type.name,
                "output_data_type_slug": contract_view.output_data_type.slug,
                "input_data_type_id": obj.input_data_type_id,
                "input_data_type_name": contract_view.input_data_type.name,
                "input_data_type_slug": contract_view.input_data_type.slug,
                "declared_result_type": contract_view.declared_result_type,
                "is_conversational": contract_view.conversational,
                "legacy_contract": contract_view.legacy,
                "legacy_reasons": list(contract_view.legacy_reasons),
                "legacy_auto": contract_view.legacy_auto,
                "typed_without_data_type": contract_view.typed_without_data_type,
                "legacy_input_schema": contract_view.legacy_input_schema,
                "legacy_output_schema": contract_view.legacy_output_schema,
                "input_data_type_guided_representable": (
                    contract_view.input_data_type.guided_representable
                ),
                "output_data_type_guided_representable": (
                    contract_view.output_data_type.guided_representable
                ),
                "sop_bindings": sop_bindings,
                "skill_bindings": skill_bindings,
                "guardrail_max_iterations": obj.guardrail_max_iterations,
                "guardrail_max_delegation_depth": obj.guardrail_max_delegation_depth,
                "guardrail_max_delegated_steps": obj.guardrail_max_delegated_steps,
                "guardrail_execution_timeout_seconds": obj.guardrail_execution_timeout_seconds,
                "guardrail_token_budget": obj.guardrail_token_budget,
                "guardrail_token_enforcement_mode": obj.guardrail_token_enforcement_mode,
                "guardrail_token_fallback_mode": obj.guardrail_token_fallback_mode,
                "guardrail_conversational_token_visibility_mode": obj.guardrail_conversational_token_visibility_mode,
                "guardrail_conversational_continuation_policy": obj.guardrail_conversational_continuation_policy,
                "created_at": obj.created_at,
                "updated_at": obj.updated_at,
                "plan": plan,
            }
            return super().model_validate(data, **kwargs)
        return super().model_validate(obj, **kwargs)


# ── Agent Instance Schemas (legacy) ───────────────────────────────────────────


class AgentInstanceRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_type_id: uuid.UUID
    status: AgentInstanceStatus
    session_handle: str
    initiator_subject: str | None
    created_at: datetime
    closed_at: datetime | None


class AgentInitResponse(BaseModel):
    session_handle: str
    instance_id: uuid.UUID
    agent_type_id: uuid.UUID


# ── Session Execution Log Schemas ──────────────────────────────────────────────


class ExecutionLogEntryRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    session_id: uuid.UUID
    timestamp: datetime
    log_level: str
    event_type: str
    event_category: ExecutionEventCategory
    correlation_id: str | None = None
    actor_type: ExecutionActorType
    message: str
    data: dict[str, Any]


class ExecutionLogRead(BaseModel):
    """Prompt log entry — system instruction and user prompt captured before the first LLM call."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    session_id: uuid.UUID
    system_instruction: str | None
    user_prompt: str | None
    logged_at: datetime
