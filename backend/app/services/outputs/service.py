"""OutputService — typed agent output persistence and querying.

Provides save_typed, list_outputs, get_output, and export_csv operations
for AgentOutput records. All database access is through SQLAlchemy async
sessions (CC-owned database).
"""
from __future__ import annotations

import csv
import io
import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.agent_output import AgentOutput, AgentOutputValidationStatus
from app.db.models.agents import AgentJob, AgentJobStatus, AgentOutputType, AgentType

logger = logging.getLogger(__name__)


class OutputService:
    """Business logic for typed agent output persistence and querying."""

    async def save_typed(
        self,
        db: AsyncSession,
        data_type_id: uuid.UUID,
        agent_type_id: uuid.UUID,
        session_id: uuid.UUID,
        field_values: dict[str, Any] | None,
        validation_status: str,
        raw_output: str | None = None,
        tenant_id: uuid.UUID | None = None,
        result_type: str = "typed",
    ) -> AgentOutput:
        """Persist a typed AgentOutput record and link to the session.

        Creates an AgentOutput row and updates AgentJob.output_id to link
        the session to the output record.

        Args:
            db: Database session.
            data_type_id: FK to AgentDataType.
            agent_type_id: FK to AgentType.
            session_id: FK to AgentJob (execution session).
            field_values: Validated field values (or None on validation error).
            validation_status: "valid" or "validation_error".
            raw_output: Unstructured fallback text.
            tenant_id: Owning tenant — stamped explicitly (never relies on
                session flush stamping).
            result_type: Declared result type recorded at execution time
                (task 3.3); a typed record is always ``typed``.

        Returns:
            The created AgentOutput record.
        """
        status_enum = (
            AgentOutputValidationStatus.valid
            if validation_status == "valid"
            else AgentOutputValidationStatus.validation_error
        )
        try:
            result_type_enum = AgentOutputType(result_type)
        except ValueError:
            result_type_enum = AgentOutputType.typed

        output = AgentOutput(
            tenant_id=tenant_id,
            data_type_id=data_type_id,
            agent_type_id=agent_type_id,
            execution_session_id=session_id,
            field_values=field_values,
            validation_status=status_enum,
            raw_output=raw_output,
            result_type=result_type_enum,
        )
        db.add(output)
        await db.flush()
        await db.refresh(output)

        # Wire the output_id back to the AgentJob for convenience linking
        job = await db.get(AgentJob, session_id)
        if job:
            job.output_id = output.id
            await db.flush()
            logger.info(
                "Linked output %s to session %s (job.output_id=%s)",
                output.id, session_id, job.output_id,
            )
        else:
            logger.warning("Could not find AgentJob for session %s", session_id)

        logger.info(
            "Saved typed output %s for session %s (status=%s, fields=%s)",
            output.id, session_id, validation_status, list(output.field_values.keys()) if output.field_values else None,
        )
        return output

    async def list_outputs(
        self,
        db: AsyncSession,
        filters: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> tuple[list[AgentOutput], int]:
        """List agent outputs with optional filters and pagination.

        Supports filters: data_type_id, agent_type_id, date_from, date_to,
        page, page_size.  When ``tenant_id`` is given, only that tenant's
        outputs are visible (defense in depth).

        Args:
            db: Database session.
            filters: Dict of filter parameters.
            tenant_id: Optional owning-tenant predicate.

        Returns:
            Tuple of (items, total_count).
        """
        filters = filters or {}
        query = select(AgentOutput).options(
            selectinload(AgentOutput.data_type),
            selectinload(AgentOutput.agent_type),
            selectinload(AgentOutput.execution_session),
        )
        if tenant_id is not None:
            query = query.where(AgentOutput.tenant_id == tenant_id)

        # Apply filters
        if filters.get("data_type_id"):
            query = query.where(
                AgentOutput.data_type_id == filters["data_type_id"]
            )
        if filters.get("agent_type_id"):
            query = query.where(
                AgentOutput.agent_type_id == filters["agent_type_id"]
            )
        if filters.get("date_from"):
            date_from = filters["date_from"]
            if isinstance(date_from, str):
                date_from = datetime.fromisoformat(date_from)
            query = query.where(AgentOutput.created_at >= date_from)
        if filters.get("date_to"):
            date_to = filters["date_to"]
            if isinstance(date_to, str):
                date_to = datetime.fromisoformat(date_to)
            query = query.where(AgentOutput.created_at <= date_to)

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await db.execute(count_query)
        total = count_result.scalar_one()

        # Apply pagination
        page = filters.get("page", 1)
        page_size = filters.get("page_size", 20)
        query = (
            query.order_by(AgentOutput.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await db.execute(query)
        items = list(result.scalars().all())

        return items, total

    async def get_output(
        self,
        db: AsyncSession,
        output_id: uuid.UUID,
        tenant_id: uuid.UUID | None = None,
    ) -> AgentOutput | None:
        """Get a single output by ID with relationships loaded."""
        result = await db.execute(
            select(AgentOutput)
            .where(
                AgentOutput.id == output_id,
                *(
                    [AgentOutput.tenant_id == tenant_id]
                    if tenant_id is not None
                    else []
                ),
            )
            .options(
                selectinload(AgentOutput.data_type),
                selectinload(AgentOutput.agent_type),
                selectinload(AgentOutput.execution_session),
            )
        )
        return result.scalar_one_or_none()

    async def export_csv(
        self,
        db: AsyncSession,
        filters: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> str:
        """Export filtered outputs as a CSV string.

        Column headers are derived from the data type's field definitions
        when a single data_type_id filter is applied, falling back to
        base columns otherwise.

        Args:
            db: Database session.
            filters: Same filter params as list_outputs (without pagination).
            tenant_id: Optional owning-tenant predicate.

        Returns:
            CSV-formatted string.
        """
        filters = filters or {}
        query = select(AgentOutput).options(
            selectinload(AgentOutput.data_type),
            selectinload(AgentOutput.agent_type),
        )
        if tenant_id is not None:
            query = query.where(AgentOutput.tenant_id == tenant_id)

        # Apply filters (same as list_outputs but no pagination)
        if filters.get("data_type_id"):
            query = query.where(
                AgentOutput.data_type_id == filters["data_type_id"]
            )
        if filters.get("agent_type_id"):
            query = query.where(
                AgentOutput.agent_type_id == filters["agent_type_id"]
            )
        if filters.get("date_from"):
            date_from = filters["date_from"]
            if isinstance(date_from, str):
                date_from = datetime.fromisoformat(date_from)
            query = query.where(AgentOutput.created_at >= date_from)
        if filters.get("date_to"):
            date_to = filters["date_to"]
            if isinstance(date_to, str):
                date_to = datetime.fromisoformat(date_to)
            query = query.where(AgentOutput.created_at <= date_to)

        query = query.order_by(AgentOutput.created_at.desc())

        result = await db.execute(query)
        items = list(result.scalars().all())

        # Determine columns
        base_columns = [
            "id",
            "data_type",
            "agent_type",
            # Task 3.12: the declared result type and validation verdict ride
            # the export so filtered views match the UI without payload
            # parsing (historical rows were backfilled as typed).
            "result_type",
            "validation_status",
            "created_at",
        ]
        field_columns: list[str] = []

        # Derive field columns from the data type schema
        if items and items[0].data_type and items[0].data_type.fields:
            for field in items[0].data_type.fields:
                if isinstance(field, dict) and field.get("name"):
                    field_columns.append(field["name"])

        columns = base_columns + field_columns

        # Write CSV
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(columns)

        for item in items:
            row = []
            for col in columns:
                if col == "id":
                    row.append(str(item.id))
                elif col == "data_type":
                    row.append(item.data_type.name if item.data_type else "")
                elif col == "agent_type":
                    row.append(item.agent_type.name if item.agent_type else "")
                elif col == "result_type":
                    row.append(
                        item.result_type.value
                        if getattr(item, "result_type", None)
                        else ""
                    )
                elif col == "validation_status":
                    row.append(item.validation_status.value)
                elif col == "created_at":
                    row.append(item.created_at.isoformat() if item.created_at else "")
                elif col in field_columns and item.field_values:
                    row.append(str(item.field_values.get(col, "")))
                else:
                    row.append("")
            writer.writerow(row)

        csv_str = output.getvalue()
        output.close()
        return csv_str

    async def list_auto_outputs(
        self,
        db: AsyncSession,
        filters: dict[str, Any] | None = None,
        tenant_id: uuid.UUID | None = None,
    ) -> tuple[list[AgentJob], int]:
        """List completed text-type agent jobs that have output_data.

        Returns AgentJob records whose agent type's declared result type is a
        text surface — ``text`` (current vocabulary) plus the legacy ``auto``
        and ``markdown`` values, which read as ``text`` — and whose
        ``output_data`` is not null, ordered by newest first. Text results have
        no typed ``AgentOutput`` record; this session-envelope listing is how
        they stay browsable, legacy rows included.

        Args:
            db: Database session.
            filters: Dict of filter parameters (agent_type_id, date_from,
                date_to, page, page_size).
            tenant_id: Optional owning-tenant predicate.

        Returns:
            Tuple of (items, total_count).
        """
        filters = filters or {}

        query = (
            select(AgentJob)
            .join(AgentType, AgentJob.agent_type_id == AgentType.id)
            .where(
                AgentType.output_type.in_(
                    [
                        AgentOutputType.auto,
                        AgentOutputType.text,
                        # Legacy value — reads as text, so legacy rows stay
                        # visible on the text surface.
                        AgentOutputType.markdown,
                    ]
                )
            )
            .where(AgentJob.status == AgentJobStatus.completed)
            .where(AgentJob.output_data.isnot(None))
            .options(selectinload(AgentJob.agent_type))
        )
        if tenant_id is not None:
            query = query.where(AgentJob.tenant_id == tenant_id)

        if filters.get("agent_type_id"):
            query = query.where(AgentJob.agent_type_id == filters["agent_type_id"])
        if filters.get("date_from"):
            date_from = filters["date_from"]
            if isinstance(date_from, str):
                date_from = datetime.fromisoformat(date_from)
            query = query.where(AgentJob.created_at >= date_from)
        if filters.get("date_to"):
            date_to = filters["date_to"]
            if isinstance(date_to, str):
                date_to = datetime.fromisoformat(date_to)
            query = query.where(AgentJob.created_at <= date_to)

        count_query = select(func.count()).select_from(query.subquery())
        count_result = await db.execute(count_query)
        total = count_result.scalar_one()

        page = filters.get("page", 1)
        page_size = filters.get("page_size", 20)
        query = (
            query.order_by(AgentJob.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        result = await db.execute(query)
        items = list(result.scalars().all())
        return items, total

    async def query_output_history(
        self,
        db: AsyncSession,
        agent_type_id: uuid.UUID | str | None = None,
        session_id: uuid.UUID | str | None = None,
        date_from: datetime | str | None = None,
        date_to: datetime | str | None = None,
        limit: int = 50,
        offset: int = 0,
        tenant_id: uuid.UUID | None = None,
    ) -> list[AgentOutput]:
        """Query AgentOutput records for agent tool use (get_output tool path).

        All parameters are optional. Results are ordered by created_at descending.
        This method is intentionally separate from list_outputs to maintain a
        clean boundary between agent tool API and operator API semantics.

        Args:
            db: Database session.
            agent_type_id: Optional filter by agent type ID.
            session_id: Optional filter by execution session ID.
            date_from: Optional ISO string or datetime — include records on or after.
            date_to: Optional ISO string or datetime — include records on or before.
            limit: Maximum number of records to return (default 50).
            offset: Number of records to skip (default 0).
            tenant_id: Optional owning-tenant predicate.

        Returns:
            List of matching AgentOutput records ordered by created_at desc.
        """
        if isinstance(agent_type_id, str):
            agent_type_id = uuid.UUID(agent_type_id)
        if isinstance(session_id, str):
            session_id = uuid.UUID(session_id)
        if isinstance(date_from, str):
            date_from = datetime.fromisoformat(date_from)
        if isinstance(date_to, str):
            date_to = datetime.fromisoformat(date_to)

        query = select(AgentOutput)
        if tenant_id is not None:
            query = query.where(AgentOutput.tenant_id == tenant_id)

        if agent_type_id is not None:
            query = query.where(AgentOutput.agent_type_id == agent_type_id)
        if session_id is not None:
            query = query.where(AgentOutput.execution_session_id == session_id)
        if date_from is not None:
            query = query.where(AgentOutput.created_at >= date_from)
        if date_to is not None:
            query = query.where(AgentOutput.created_at <= date_to)

        query = (
            query.order_by(AgentOutput.created_at.desc())
            .offset(offset)
            .limit(limit)
        )

        result = await db.execute(query)
        return list(result.scalars().all())
