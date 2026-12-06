"""Internal API endpoints for agent output validation and persistence.

All endpoints require service certificate authentication (mTLS).
These are called by Agent Runtime during and after execution.

Routes:
  POST /api/v1/internal/validate-output    — validate payload against data type schema
  POST /api/v1/internal/agent-outputs       — persist typed output record
  GET  /api/v1/internal/agent-outputs       — query typed outputs with filters
"""
from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import require_internal_tenant_context, require_service_certificate
from app.core.tenant_context import TenantContext
from app.db.models.agent_data_type import AgentDataType
from app.db.models.agent_output import AgentOutput
from app.db.models.agents import AgentType
from app.db.session import DbSession
from app.schemas.agent_outputs import (
    AgentOutputCreate,
    AgentOutputListResponse,
    AgentOutputResponse,
    ValidateOutputRequest,
    ValidationResult,
)
from app.services.outputs.service import OutputService
from app.services.validation.schema_validation_service import SchemaValidationService

logger = logging.getLogger(__name__)

InternalOutputsRouter = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[
        Depends(require_service_certificate),
        Depends(require_internal_tenant_context),
    ],
)

_output_service = OutputService()
_validation_service = SchemaValidationService()


# ── Validation Endpoint ─────────────────────────────────────────────────────────


@InternalOutputsRouter.post(
    "/validate-output",
    response_model=ValidationResult,
    dependencies=[Depends(require_service_certificate)],
    summary="Validate payload against data type schema",
)
async def validate_output(
    body: ValidateOutputRequest,
    tenant_ctx: Annotated[TenantContext, Depends(require_internal_tenant_context)],
    db: DbSession,
) -> ValidationResult:
    """Validate a payload against a data type's field schema.

    Fetches the data type by ID (within the bound tenant), then validates
    the payload fields against the schema definition. Returns field-level
    errors for invalid values.
    """
    logger.info(
        "Validating output against data type %s", body.data_type_id
    )

    data_type_result = await db.execute(
        select(AgentDataType).where(
            AgentDataType.id == body.data_type_id,
            AgentDataType.tenant_id == tenant_ctx.tenant_id,
        )
    )
    data_type = data_type_result.scalar_one_or_none()
    if not data_type:
        raise HTTPException(
            status_code=404,
            detail=f"Data type {body.data_type_id} not found",
        )

    fields = data_type.fields or []

    # Pre-fetch child data types (validation is synchronous) — tenant-scoped.
    child_cache: dict[str, list[dict] | None] = {}
    for f in fields:
        if isinstance(f, dict) and f.get("type") == "child" and f.get("child_data_type_id"):
            cid = str(f["child_data_type_id"])
            if cid not in child_cache:
                child_result = await db.execute(
                    select(AgentDataType).where(
                        AgentDataType.id == cid,
                        AgentDataType.tenant_id == tenant_ctx.tenant_id,
                    )
                )
                child_row = child_result.scalar_one_or_none()
                child_cache[cid] = (getattr(child_row, "fields", None) or []) if child_row else None

    result = _validation_service.validate(
        body.payload or {},
        fields,
        child_fields_resolver=lambda cid: child_cache.get(cid),
    )

    logger.info(
        "Validation result for data type %s: valid=%s errors=%d",
        body.data_type_id,
        result.valid,
        len(result.errors),
    )
    return result


# ── Persistence Endpoint ────────────────────────────────────────────────────────


@InternalOutputsRouter.post(
    "/agent-outputs",
    response_model=AgentOutputResponse,
    status_code=201,
    dependencies=[Depends(require_service_certificate)],
    summary="Persist a typed agent output record",
)
async def create_internal_output(
    body: AgentOutputCreate,
    tenant_ctx: Annotated[TenantContext, Depends(require_internal_tenant_context)],
    db: DbSession,
) -> AgentOutputResponse:
    """Persist a typed output record.

    Called by Agent Runtime after validation to store the agent's
    typed output with the assigned data type reference and validation
    status.  The record is stamped with the signed tenant.
    """
    logger.info(
        "Persisting agent output for session %s, data type %s",
        body.execution_session_id,
        body.data_type_id,
    )

    # Verify the data type exists (within the bound tenant)
    data_type_result = await db.execute(
        select(AgentDataType).where(
            AgentDataType.id == body.data_type_id,
            AgentDataType.tenant_id == tenant_ctx.tenant_id,
        )
    )
    data_type = data_type_result.scalar_one_or_none()
    if not data_type:
        raise HTTPException(
            status_code=404,
            detail=f"Data type {body.data_type_id} not found",
        )

    # Verify the agent type exists (within the bound tenant)
    agent_type_result = await db.execute(
        select(AgentType).where(
            AgentType.id == body.agent_type_id,
            AgentType.tenant_id == tenant_ctx.tenant_id,
        )
    )
    agent_type = agent_type_result.scalar_one_or_none()
    if not agent_type:
        raise HTTPException(
            status_code=404,
            detail=f"Agent type {body.agent_type_id} not found",
        )

    output = await _output_service.save_typed(
        db=db,
        data_type_id=body.data_type_id,
        agent_type_id=body.agent_type_id,
        session_id=body.execution_session_id,
        field_values=body.field_values,
        validation_status=body.validation_status,
        raw_output=body.raw_output,
        tenant_id=tenant_ctx.tenant_id,
        result_type=body.result_type,
    )

    return AgentOutputResponse(
        id=output.id,
        data_type_id=output.data_type_id,
        agent_type_id=output.agent_type_id,
        execution_session_id=output.execution_session_id,
        field_values=output.field_values,
        validation_status=output.validation_status.value,
        raw_output=output.raw_output,
        created_at=output.created_at,
        result_type=(
            output.result_type.value if getattr(output, "result_type", None) else None
        ),
        data_type_name=data_type.name,
        agent_type_name=agent_type.name,
    )


# ── Query Endpoint ──────────────────────────────────────────────────────────────


@InternalOutputsRouter.get(
    "/agent-outputs",
    response_model=AgentOutputListResponse,
    dependencies=[Depends(require_service_certificate)],
    summary="Query typed agent outputs with filters",
)
async def query_internal_outputs(
    tenant_ctx: Annotated[TenantContext, Depends(require_internal_tenant_context)],
    db: DbSession,
    data_type_id: uuid.UUID | None = Query(None, description="Filter by data type"),
    agent_type_id: uuid.UUID | None = Query(None, description="Filter by agent type"),
    date_from: str | None = Query(None, description="Filter outputs created on or after this date (ISO format)"),
    date_to: str | None = Query(None, description="Filter outputs created on or before this date (ISO format)"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
) -> AgentOutputListResponse:
    """Query typed agent outputs with optional filters and pagination.

    Used by the query_result system tool and internal services.
    """
    logger.info(
        "Querying agent outputs: data_type=%s agent_type=%s page=%d",
        data_type_id, agent_type_id, page,
    )

    filters = {
        "data_type_id": data_type_id,
        "agent_type_id": agent_type_id,
        "date_from": date_from,
        "date_to": date_to,
        "page": page,
        "page_size": page_size,
    }

    items, total = await _output_service.list_outputs(
        db=db, filters=filters, tenant_id=tenant_ctx.tenant_id
    )

    # Resolve names for each output
    output_responses = []
    for output in items:
        data_type_name = None
        agent_type_name = None
        if output.data_type:
            data_type_name = output.data_type.name
        if output.agent_type:
            agent_type_name = output.agent_type.name

        output_responses.append(
            AgentOutputResponse(
                id=output.id,
                data_type_id=output.data_type_id,
                agent_type_id=output.agent_type_id,
                execution_session_id=output.execution_session_id,
                field_values=output.field_values,
                validation_status=output.validation_status.value,
                raw_output=output.raw_output,
                created_at=output.created_at,
                result_type=(
                    output.result_type.value
                    if getattr(output, "result_type", None)
                    else None
                ),
                data_type_name=data_type_name,
                agent_type_name=agent_type_name,
            )
        )

    return AgentOutputListResponse(
        items=output_responses,
        total=total,
        page=page,
        page_size=page_size,
    )
