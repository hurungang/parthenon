"""Input-contract resolution and typed-input validation against an agent type.

Task 6.2 (unified-agent-io-contract): every typed submission is validated
against the agent's resolved input contract **before** the session/job is
enqueued. The resolver is the same everywhere (the pure contract module,
:mod:`app.services.agents.io_contract`) — this module only adds the database
lookups (input data type + one-level children) and the shared field-level
rejection shape.

Agents without an enforced input data-type contract accept the same payloads
they accepted before this change (legacy free-text input schemas stay readable
and non-enforcing, per the backward-compat adapter).
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

__all__ = [
    "resolve_child_data_types",
    "resolve_input_contract_snapshot",
    "validate_input_against_contract",
]


async def resolve_child_data_types(
    db: AsyncSession,
    parent_ids: list[uuid.UUID],
) -> dict[str, Any]:
    """Resolve the one-level child data types referenced by the given parents.

    Reads the child-reference projection (same tenant, one level — enforced by
    the data-type service on write) and returns ``{child_id: row}`` for the
    snapshot's child expansion. Lookup failures never break the caller: an
    empty map simply keeps the unexpanded reference extension in the schema.
    """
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
    except Exception as exc:  # noqa: BLE001 — defensive: expansion is best-effort
        logger.warning("Child data-type resolution failed: %s", exc)
        return {}


async def resolve_input_contract_snapshot(
    db: AsyncSession,
    agent_type: Any,
    *,
    tenant_id: uuid.UUID | None = None,
) -> Any:
    """Resolve the agent type's contract snapshot (input side resolved).

    Loads the referenced input data type (tenant-contained: a dangling or
    cross-tenant assignment resolves to ``None`` and therefore to an
    unenforced contract) plus its one-level children, and returns the
    :class:`ContractSnapshot` from the single contract module.
    """
    from app.db.models.agent_data_type import AgentDataType
    from app.services.agents.io_contract import resolve_contract

    input_data_type_id = getattr(agent_type, "input_data_type_id", None)
    input_row: Any = None
    if input_data_type_id is not None:
        input_row = await db.get(AgentDataType, input_data_type_id)
        if input_row is not None and (
            tenant_id is not None
            and getattr(input_row, "tenant_id", None) is not None
            and input_row.tenant_id != tenant_id
        ):
            input_row = None  # cross-tenant assignment never silently enforces

    child_data_types = await resolve_child_data_types(
        db, [pk for pk in (input_data_type_id,) if pk]
    )
    return resolve_contract(
        agent_type,
        input_data_type=input_row,
        child_data_types=child_data_types,
    )


async def validate_input_against_contract(
    db: AsyncSession,
    agent_type: Any,
    payload: dict[str, Any] | None,
    *,
    tenant_id: uuid.UUID | None = None,
    error_code: str = "invalid_input",
) -> Any:
    """Validate a typed submission against the agent's input contract.

    Task 6.2 + the delegation contract (task 3.6): the supplied payload is
    validated against the resolved input data type. An invalid payload raises
    a structured HTTP 422 naming every offending field — **no session/job row
    is created and no execution is started**.

    A contract that is not an enforced data-type contract (no input data
    type, a legacy free-text schema, a conversational agent) accepts the same
    payloads it accepted before this change.

    Returns the resolved contract snapshot so callers can reuse it (e.g. for
    contract exposure on the config surface).
    """
    from fastapi import HTTPException

    from app.services.agents.io_contract import ContractSource
    from app.db.models.agents import AgentInputType
    from app.services.validation.schema_validation_service import SchemaValidationService

    # Free-text input: the payload must carry a non-empty ``text`` string; no
    # data-type validation applies.
    if getattr(agent_type, "input_type", None) is AgentInputType.text or (
        getattr(agent_type, "input_type", "") == "text"
    ):
        text_value = (payload or {}).get("text") if isinstance(payload, dict) else None
        if not isinstance(text_value, str) or not text_value.strip():
            agent_name = getattr(agent_type, "name", "agent")
            raise HTTPException(
                status_code=422,
                detail={
                    "error": error_code,
                    "message": (
                        f"A text-input run for '{agent_name}' requires a "
                        "non-empty 'text' string. No execution was started."
                    ),
                    "agent_type": agent_name,
                    "fields": [
                        {
                            "field": "text",
                            "message": "a non-empty text string is required",
                        }
                    ],
                },
            )
        return await resolve_input_contract_snapshot(
            db, agent_type, tenant_id=tenant_id
        )

    snapshot = await resolve_input_contract_snapshot(
        db, agent_type, tenant_id=tenant_id
    )
    input_contract = snapshot.input_contract
    if input_contract.source is not ContractSource.data_type or not input_contract.enforced:
        return snapshot  # legacy/unenforced contract — never enforced

    from app.db.models.agent_data_type import AgentDataType

    input_row = await db.get(
        AgentDataType,
        getattr(agent_type, "input_data_type_id"),
    )
    fields = (getattr(input_row, "fields", None) or []) if input_row is not None else []
    if not fields:
        return snapshot  # a contract with no projected fields enforces nothing

    # Child-reference fields (type "child", optionally lists) are validated
    # too — one level deep — via a DB-backed child-fields resolver.
    from app.services.validation.schema_validation_service import SchemaValidationService

    def _resolve_child_fields(child_id: str) -> list[dict] | None:
        child_row = input_contract_child_cache.get(child_id)
        if child_row is None:
            return None
        return getattr(child_row, "fields", None) or []

    input_contract_child_cache: dict[str, Any] = {}
    for f in fields:
        if isinstance(f, dict) and f.get("type") == "child" and f.get("child_data_type_id"):
            cid = str(f["child_data_type_id"])
            if cid not in input_contract_child_cache:
                input_contract_child_cache[cid] = await db.get(AgentDataType, uuid.UUID(cid))

    validation = SchemaValidationService().validate(
        payload or {}, fields, child_fields_resolver=_resolve_child_fields
    )
    if validation.valid:
        return snapshot

    agent_name = getattr(agent_type, "name", "agent")
    logger.info(
        "Input for '%s' rejected: payload violates the input contract "
        "(%d field error(s))",
        agent_name,
        len(validation.errors),
    )
    raise HTTPException(
        status_code=422,
        detail={
            "error": error_code,
            "message": (
                f"The submitted input does not satisfy the input contract of "
                f"'{agent_name}'. No execution was started."
            ),
            "agent_type": agent_name,
            "fields": [
                {"field": err.field, "message": err.message}
                for err in validation.errors
            ],
        },
    )
