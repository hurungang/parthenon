"""Public API router for agent output querying and CSV export.

All endpoints require JWT authentication via require_permission.
These are consumed by the frontend Agent Outputs admin page.

Routes:
  GET /api/v1/agent-outputs          — paginated, filterable agent output list
  GET /api/v1/agent-outputs/export   — CSV export with same filters
"""
from __future__ import annotations

import csv
import io
import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.api.deps import require_permission
from app.core.resource_types import RT_AGENT_OUTPUTS
from app.db.session import DbSession
from app.schemas.agent_outputs import (
    AgentOutputListResponse,
    AgentOutputResponse,
    AutoOutputItem,
    AutoOutputListResponse,
)
from app.services.outputs.service import OutputService

logger = logging.getLogger(__name__)

OutputRouter = APIRouter(
    prefix="/agent-outputs",
    tags=["Agent Outputs"],
)

_output_service = OutputService()


@OutputRouter.get("", response_model=AgentOutputListResponse)
async def list_agent_outputs(
    db: DbSession,
    data_type_id: uuid.UUID | None = Query(None, description="Filter by data type ID"),
    agent_type_id: uuid.UUID | None = Query(None, description="Filter by agent type ID"),
    date_from: str | None = Query(None, description="Filter outputs created on or after this date (ISO format)"),
    date_to: str | None = Query(None, description="Filter outputs created on or before this date (ISO format)"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    _: dict = Depends(require_permission(RT_AGENT_OUTPUTS, "read")),
) -> AgentOutputListResponse:
    """Query typed agent outputs with optional filters and pagination.

    Returns a paginated list of agent output records with resolved
    data type and agent type names for display.
    """
    logger.info(
        "Listing agent outputs: data_type=%s agent_type=%s page=%d",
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

    items, total = await _output_service.list_outputs(db=db, filters=filters)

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


@OutputRouter.get("/auto", response_model=AutoOutputListResponse)
async def list_auto_agent_outputs(
    db: DbSession,
    agent_type_id: uuid.UUID | None = Query(None, description="Filter by agent type ID"),
    date_from: str | None = Query(None, description="Filter outputs created on or after this date (ISO format)"),
    date_to: str | None = Query(None, description="Filter outputs created on or before this date (ISO format)"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    _: dict = Depends(require_permission(RT_AGENT_OUTPUTS, "read")),
) -> AutoOutputListResponse:
    """List completed text-type agent jobs that have saved output_data.

    Text results have no typed ``AgentOutput`` record — they are read from the
    session envelope. Returns jobs whose agent type declares a text surface
    (``text`` plus the legacy ``auto`` / ``markdown`` values, which read as
    ``text``). Each item includes a short text preview of the result.
    """
    logger.info(
        "Listing auto agent outputs: agent_type=%s page=%d",
        agent_type_id, page,
    )

    filters = {
        "agent_type_id": agent_type_id,
        "date_from": date_from,
        "date_to": date_to,
        "page": page,
        "page_size": page_size,
    }

    jobs, total = await _output_service.list_auto_outputs(db=db, filters=filters)

    from app.services.agents.io_contract import resolve_stored_result_type

    _PREVIEW_LEN = 200
    items = []
    for job in jobs:
        agent_type_name = job.agent_type.name if job.agent_type else None
        output_preview: str | None = None
        result_value: Any = None
        if isinstance(job.output_data, dict):
            result_value = job.output_data.get("result")
            if isinstance(result_value, str) and result_value:
                output_preview = result_value[:_PREVIEW_LEN]
            elif isinstance(result_value, list):
                # Handle content-block arrays (Anthropic format)
                parts = [
                    b.get("text", "")
                    for b in result_value
                    if isinstance(b, dict) and b.get("type") == "text"
                ]
                text = "\n\n".join(p for p in parts if p)
                output_preview = text[:_PREVIEW_LEN] if text else None
        elif isinstance(job.output_data, str) and job.output_data:
            output_preview = job.output_data[:_PREVIEW_LEN]
        # Task 3.12/3.13: envelope facts resolved at read time (recorded fact
        # first; historical rows through the legacy read adapter). Never
        # written back, never revalidated.
        _declared = resolve_stored_result_type(
            recorded=getattr(job, "result_type", None),
            payload=job.output_data,
            stored_result_type=(
                job.agent_type.output_type if job.agent_type else None
            ),
            input_type=(job.agent_type.input_type if job.agent_type else None),
            has_output_data_type=(
                bool(job.agent_type.output_data_type_id) if job.agent_type else None
            ),
        )
        items.append(
            AutoOutputItem(
                session_id=job.id,
                agent_type_id=job.agent_type_id,
                agent_type_name=agent_type_name,
                output_preview=output_preview,
                created_at=job.created_at,
                result_type=(_declared.value if _declared is not None else None),
                validation_status=(
                    job.result_validation_status.value
                    if getattr(job, "result_validation_status", None)
                    else None
                ),
            )
        )

    return AutoOutputListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@OutputRouter.get("/export")
async def export_agent_outputs_csv(
    db: DbSession,
    data_type_id: uuid.UUID | None = Query(None, description="Filter by data type ID"),
    agent_type_id: uuid.UUID | None = Query(None, description="Filter by agent type ID"),
    date_from: str | None = Query(None, description="Filter outputs created on or after this date (ISO format)"),
    date_to: str | None = Query(None, description="Filter outputs created on or before this date (ISO format)"),
    _: dict = Depends(require_permission(RT_AGENT_OUTPUTS, "read")),
) -> StreamingResponse:
    """Export filtered agent outputs as a CSV file.

    Accepts the same filter parameters as the list endpoint (without
    pagination). Returns a streaming CSV response with Content-Disposition
    attachment header.
    """
    logger.info(
        "Exporting agent outputs CSV: data_type=%s agent_type=%s",
        data_type_id, agent_type_id,
    )

    filters = {
        "data_type_id": data_type_id,
        "agent_type_id": agent_type_id,
        "date_from": date_from,
        "date_to": date_to,
    }

    csv_str = await _output_service.export_csv(db=db, filters=filters)

    # Generate filename with current date
    filename = f"agent-outputs-{datetime.now().strftime('%Y-%m-%d')}.csv"

    return StreamingResponse(
        iter([csv_str]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(csv_str)),
        },
    )

@OutputRouter.get("/{output_id}", response_model=AgentOutputResponse)
async def get_agent_output(    output_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_OUTPUTS, "read")),
) -> AgentOutputResponse:
    """Get a single typed agent output by ID.

    Includes resolved data type and agent type names for display.
    """
    logger.info("Getting agent output: output_id=%s", output_id)

    output = await _output_service.get_output(db=db, output_id=output_id)
    if not output:
        raise HTTPException(status_code=404, detail=f"AgentOutput {output_id} not found")

    data_type_name = None
    agent_type_name = None
    if output.data_type:
        data_type_name = output.data_type.name
    if output.agent_type:
        agent_type_name = output.agent_type.name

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
        data_type_name=data_type_name,
        agent_type_name=agent_type_name,
    )

