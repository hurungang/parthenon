"""Data Type API router — CRUD endpoints for the Agent Data Type registry.

Routes return the canonical definition (``schema``), the guided projection
(``fields``), guided representability, child references and expanded usage so a
single detail response is enough to render both editor views and the delete
dialog. A validate-only route parses a source-mode definition without writing.
"""
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.deps import require_permission
from app.core.resource_types import RT_AGENT_DATA_TYPES
from app.db.session import DbSession
from app.schemas.data_types import (
    DataTypeCreate,
    DataTypeFieldResponse,
    DataTypeListResponse,
    DataTypeResponse,
    DataTypeUpdate,
    DataTypeValidateSourceRequest,
    DataTypeValidateSourceResponse,
)
from app.services.data_types import schema_canonicalizer as canonical
from app.services.agents.config_change_service import AgentConfigChangeService
from app.services.data_types.service import (
    DataTypeConflictError,
    DataTypeDuplicateError,
    DataTypeNotFoundError,
    DataTypeService,
    DataTypeValidationError,
)

logger = logging.getLogger(__name__)

DataTypeRouter = APIRouter(prefix="/data-types", tags=["Data Types"])

_service = DataTypeService()


#: Guided field types the API can render. Legacy rows may carry artifacts of the
#: old JSON-Schema output migration (``array``/``object``); those are coerced to
#: ``string`` so Pydantic still validates the response.
VALID_FIELD_TYPES = frozenset(
    {"string", "number", "boolean", "date", "datetime", "enum", "child"}
)


def _to_field_response(fields: list) -> list[DataTypeFieldResponse]:
    """Convert raw field dicts from the DB to DataTypeFieldResponse objects."""
    result: list[DataTypeFieldResponse] = []
    for f in fields:
        if not isinstance(f, dict):
            result.append(f)
            continue
        field_type = f.get("type", "string")
        if field_type not in VALID_FIELD_TYPES:
            f = {**f, "type": "string"}
        result.append(DataTypeFieldResponse(**f))
    return result


def _definition(dt) -> tuple[dict[str, Any] | None, bool]:
    """Resolve the definition to return: canonical, or derived for legacy rows."""
    if isinstance(getattr(dt, "schema", None), dict) and dt.schema:
        return dt.schema, bool(dt.is_guided_representable)
    schema, representable = canonical.resolve_definition(
        None, getattr(dt, "fields", None)
    )
    # Respect the backfill's representability verdict for pre-change rows.
    stored_flag = getattr(dt, "is_guided_representable", True)
    return schema, bool(representable) and bool(stored_flag)


def _to_response(
    dt,
    *,
    usage: dict[str, Any] | None = None,
    child_reference_count: int = 0,
    dependent_parents: list[dict[str, Any]] | None = None,
) -> DataTypeResponse:
    schema, representable = _definition(dt)
    child_references = (usage or {}).get("child_references", [])
    return DataTypeResponse(
        id=dt.id,
        name=dt.name,
        slug=dt.slug,
        description=dt.description,
        fields=_to_field_response(getattr(dt, "fields", []) or []),
        canonical_schema=schema,
        schema_version=int(getattr(dt, "schema_version", 1) or 1),
        is_guided_representable=representable,
        child_references=child_references,
        child_reference_count=child_reference_count
        if child_reference_count
        else len(child_references),
        dependent_parents=dependent_parents or [],
        usage=usage,
        created_at=dt.created_at,
        updated_at=dt.updated_at,
    )


def _validation_http_error(exc: DataTypeValidationError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "error": str(exc),
            "problems": [p.as_dict() for p in exc.problems],
        },
    )


def _tenant_id_for(request: Request) -> uuid.UUID | None:
    from app.core.tenant_context import get_tenant_context

    tenant_context = get_tenant_context(request)
    return tenant_context.tenant_id if tenant_context.is_set else None


@DataTypeRouter.get("", response_model=DataTypeListResponse)
async def list_data_types(
    db: DbSession,
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    search: str | None = Query(None, description="Search by name, slug, or description"),
    usage: bool = Query(False, description="Include expanded consumer usage"),
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "read")),
) -> DataTypeListResponse:
    """List data types with pagination, optional search, and usage info."""
    items, total = await _service.list(
        db=db,
        page=page,
        page_size=page_size,
        search=search,
        usage=usage,
    )

    ids = [item.id for item in items]
    counts = await _service.count_child_references(db, ids)
    usage_map = await _service.get_usage_map(db, ids) if usage else {}

    return DataTypeListResponse(
        items=[
            _to_response(
                dt,
                usage=usage_map.get(dt.id) if usage else None,
                child_reference_count=counts.get(dt.id, 0),
            )
            for dt in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@DataTypeRouter.post(
    "/validate-source",
    response_model=DataTypeValidateSourceResponse,
)
async def validate_source_definition(
    body: DataTypeValidateSourceRequest,
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "create")),
) -> DataTypeValidateSourceResponse:
    """Parse and validate a source-mode definition without persisting it.

    Declared before the identifier routes so the literal path is never captured
    as a data-type identifier.
    """
    schema = body.canonical_schema
    fields = (
        [f.model_dump() for f in body.fields] if body.fields is not None else None
    )

    problems: list[canonical.SchemaProblem] = []
    projected: list[dict[str, Any]] = []

    if schema is None and fields is None:
        problems = [
            canonical.SchemaProblem(None, "Provide either 'schema' or 'fields'")
        ]
    elif schema is not None:
        schema = canonical.strip_unsupported_keywords(schema)
        problems = canonical.validate_schema(schema)
        projected = canonical.schema_to_fields(schema)
    else:
        try:
            derived = canonical.fields_to_schema(fields, strict=True)
            projected = canonical.schema_to_fields(derived)
            schema = derived
        except canonical.SchemaDefinitionError as exc:
            problems = exc.problems
            projected = canonical.schema_to_fields(
                canonical.fields_to_schema(fields, strict=False)
            )

    representable = (
        not problems
        and schema is not None
        and canonical.is_guided_representable(schema)
    )
    return DataTypeValidateSourceResponse(
        valid=not problems,
        is_guided_representable=representable,
        canonical_schema=schema,
        fields=_to_field_response(projected),
        problems=[p.as_dict() for p in problems],
    )


@DataTypeRouter.post(
    "", response_model=DataTypeResponse, status_code=status.HTTP_201_CREATED
)
async def create_data_type(
    body: DataTypeCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "create")),
) -> DataTypeResponse:
    """Create a new data type from guided fields, a canonical definition, or both."""
    fields_dicts = (
        [f.model_dump() for f in body.fields] if body.fields is not None else None
    )
    try:
        result = await _service.create(
            db=db,
            name=body.name,
            slug=body.slug,
            description=body.description,
            fields=fields_dicts,
            schema=body.canonical_schema,
            tenant_id=_tenant_id_for(request),
        )
    except DataTypeDuplicateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DataTypeValidationError as exc:
        raise _validation_http_error(exc)

    dt = result.data_type
    usage_map = await _service.get_usage_map(db, [dt.id])
    return _to_response(dt, usage=usage_map.get(dt.id))


@DataTypeRouter.get("/{data_type_id}", response_model=DataTypeResponse)
async def get_data_type(
    data_type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "read")),
) -> DataTypeResponse:
    """Get a single data type with its definition, child references and dependents."""
    dt = await _service.get(db=db, id=data_type_id)
    if not dt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Data type {data_type_id} not found",
        )

    usage_map = await _service.get_usage_map(db, [dt.id])
    return _to_response(dt, usage=usage_map.get(dt.id))


@DataTypeRouter.put("/{data_type_id}", response_model=DataTypeResponse)
async def update_data_type(
    data_type_id: uuid.UUID,
    body: DataTypeUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "update")),
) -> DataTypeResponse:
    """Update a data type; returns dependent parents when it is used as a child."""
    fields_dicts = (
        [f.model_dump() for f in body.fields] if body.fields is not None else None
    )
    try:
        result = await _service.update(
            db=db,
            id=data_type_id,
            name=body.name,
            slug=body.slug,
            description=body.description,
            fields=fields_dicts,
            schema=body.canonical_schema,
            tenant_id=_tenant_id_for(request),
        )
    except DataTypeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except DataTypeDuplicateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except DataTypeValidationError as exc:
        raise _validation_http_error(exc)

    dt = result.data_type
    # Push-stamp: agents using this type (or a parent referencing it as a
    # child, or a decision tool consuming it) now have outdated authored plans.
    await AgentConfigChangeService.mark_data_type_changed(db, data_type_id)
    # Keep decision tools that consume this type honest: their stored
    # description and input signature must reflect the new field list.
    from app.services.system_one.decision_tool_service import DecisionToolService

    await DecisionToolService().refresh_descriptions_for_data_type(db, data_type_id)
    usage_map = await _service.get_usage_map(db, [dt.id])
    return _to_response(
        dt,
        usage=usage_map.get(dt.id),
        dependent_parents=result.dependent_parents,
    )


@DataTypeRouter.delete(
    "/{data_type_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_data_type(
    data_type_id: uuid.UUID,
    db: DbSession,
    _: dict = Depends(require_permission(RT_AGENT_DATA_TYPES, "delete")),
) -> None:
    """Delete a data type.

    Returns 204 on success.
    Returns 409 with named dependents when the type is referenced as a child by
    a parent data type, as an input or output contract, or by a decision tool.
    """
    # Defensive: collect the impacted agents before a successful delete.
    affected = await AgentConfigChangeService.agent_ids_for_data_type(db, data_type_id)
    try:
        await _service.delete(db=db, id=data_type_id)
    except DataTypeNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except DataTypeConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": str(exc),
                # Pre-change key (output agent types) kept for old clients.
                "referencing_agent_types": exc.referencing_types,
                "parent_data_types": exc.parent_data_types,
                "input_agent_types": exc.input_agent_types,
                "output_agent_types": exc.output_agent_types,
                "decision_tools": exc.decision_tools,
            },
        ) from exc
    await AgentConfigChangeService.mark_agents(db, affected)
