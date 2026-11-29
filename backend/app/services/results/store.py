"""Result Store — persists structured agent/SOP outputs."""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.results import ResultRecord

logger = logging.getLogger(__name__)

#: Task 3.9 — one content type per result, derived from the declared result
#: type (typed/JSON → application/json, markdown → text/markdown, text →
#: text/plain). The agent type's stored output type is only the fallback for
#: legacy rows that carry no recorded envelope facts.
RESULT_CONTENT_TYPES: dict[str, str] = {
    "typed": "application/json",
    "json": "application/json",
    "markdown": "text/markdown",
    "text": "text/plain",
}

#: Read-time reverse map (task 3.12): a stored record's content type resolves
#: back to the declared result family shown on repository reads. The
#: application/json bucket cannot distinguish typed from contract-less JSON —
#: the data-type identity lives on the typed output record and the session, so
#: the repository resolves it conservatively as ``json``.
_CONTENT_TYPE_RESULT_TYPES: dict[str, str] = {
    "application/json": "json",
    "text/markdown": "markdown",
    "text/plain": "text",
}


def content_type_for_result_type(
    envelope_result_type: Any | None,
    agent_type_output_value: str | None = None,
) -> str:
    """One content type per result, derived from the declared type (task 3.9).

    The envelope's recorded ``result_type`` decides (typed/JSON → JSON,
    markdown → markdown, text → text). The agent type's stored output type is
    only the fallback for legacy rows that carry no recorded facts.
    """
    from app.services.agents.io_contract import normalize_declared_result_type

    if envelope_result_type is not None:
        declared = normalize_declared_result_type(envelope_result_type)
        derived = RESULT_CONTENT_TYPES.get(declared.value)
        if derived is not None:
            return derived
    if agent_type_output_value in RESULT_CONTENT_TYPES:
        return RESULT_CONTENT_TYPES[agent_type_output_value]
    return "text/plain"


def envelope_facts_for_record(record: ResultRecord) -> dict[str, str | None]:
    """Envelope facts for a repository read (task 3.12, read-time only).

    A repository record stores rendered result content, so the facts are
    resolved at READ time from the record's own content type (the write path
    already derived it from the declared result type — task 3.9). Historical
    rows resolve through the same map; nothing is written back and no
    retroactive validation runs.
    """
    content_type = getattr(record, "content_type", None)
    declared = _CONTENT_TYPE_RESULT_TYPES.get(str(content_type or ""))
    return {
        # Repository records exist only for produced results.
        "status": "completed" if declared is not None else None,
        "result_type": declared,
        # The contract verdict is recorded on the session row and on the typed
        # output record — not on repository content records.
        "validation_status": None,
    }


class ResultStore:
    """Persists structured result records for the Result Repository."""

    async def save(
        self,
        payload: dict[str, Any],
        db: AsyncSession,
        title: str | None = None,
        tags: list[str] | None = None,
        agent_type_id: Any | None = None,
        agent_instance_id: Any | None = None,
        conversation_session_id: Any | None = None,
        content_type: str = "application/json",
    ) -> ResultRecord:
        """Persist a structured result record."""
        record = ResultRecord(
            agent_type_id=agent_type_id,
            agent_instance_id=agent_instance_id,
            conversation_session_id=conversation_session_id,
            title=title,
            content_type=content_type,
            payload=payload,
            tags=tags,
        )
        db.add(record)
        await db.flush()
        await db.refresh(record)
        logger.info("Saved result record %s (title=%s)", record.id, title)
        return record

    async def get(self, result_id: Any, db: AsyncSession) -> ResultRecord | None:
        """Retrieve a result record by ID."""
        return await db.get(ResultRecord, result_id)

    async def list_records(
        self,
        db: AsyncSession,
        agent_type_id: Any | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ResultRecord]:
        """List result records with optional filtering."""
        query = select(ResultRecord).order_by(ResultRecord.created_at.desc())
        if agent_type_id:
            query = query.where(ResultRecord.agent_type_id == agent_type_id)
        query = query.limit(limit).offset(offset)
        result = await db.execute(query)
        return list(result.scalars().all())
