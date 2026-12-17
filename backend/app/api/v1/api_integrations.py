"""API Integrations REST routers: core CRUD, versions/upgrade/activation, sessions.

All routes are tenant-scoped (``scope_for_session``) and gated by
``integration::api_integration`` (``read`` for reads, ``manage`` for every
mutation). Missing or other-tenant ids (including version ids) return 404.
Structured errors are returned as JSON problem payloads.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_permission
from app.core.resource_types import RT_INTEGRATION_API_INTEGRATION
from app.db.models.platform_user import PlatformUser
from app.db.session import DbSession
from app.db.tenant_scoping import execute_unscoped, scope_for_session
from app.schemas.api_integration import (
    ApiActivationResponse,
    ApiInitialSpecImportRequest,
    ApiInitialSpecImportResult,
    ApiIntegrationCreate,
    ApiIntegrationDetail,
    ApiIntegrationSummary,
    ApiIntegrationUpdate,
    ApiIntegrationVersionDetail,
    ApiIntegrationVersionSummary,
    ApiOperationTestRequest,
    ApiOperationTestResponse,
    ApiSessionCreate,
    ApiSpecFetchRequest,
    ApiSpecFetchResponse,
    ApiSessionRead,
    ApiSessionUpdate,
    ApiVersionActivationResponse,
    ApiVersionCompareRequest,
    ApiVersionCompareResult,
    ApiVersionDiscardResponse,
    ApiVersionOperationsResult,
    ApiVersionOperationsUpdateRequest,
    ApiVersionSaveRequest,
    ApiVersionSaveResponse,
)
from app.services.api_integration.exposure import OperationExposureError
from app.services.api_integration.projector import (
    ActivationPrerequisiteError,
    ProjectionValidationError,
)
from app.services.api_integration.rest_executor import (
    RestExecutor,
    RestExecutorError,
)
from app.services.api_integration.spec_source import (
    SpecFetchError,
    fetch_spec_from_url,
)
from app.services.validation.mcp_input_validator import validate_mcp_tool_input
from app.services.api_integration.service import (
    ApiIntegrationError,
    ApiIntegrationNotFoundError,
    ApiIntegrationService,
    ApiIntegrationValidationError,
    serialize_integration_detail,
)
from app.services.api_integration.sessions import (
    ApiSessionError,
    ApiSessionService,
    serialize_session,
)
from app.services.api_integration.versions import (
    VersionConflictError,
    VersionNotFoundError,
    VersionValidationError,
)

_API_ERRORS = (
    ApiIntegrationError,
    ApiIntegrationValidationError,
    ApiIntegrationNotFoundError,
    ApiSessionError,
    VersionValidationError,
    VersionConflictError,
    VersionNotFoundError,
    ActivationPrerequisiteError,
    OperationExposureError,
    ProjectionValidationError,
    RestExecutorError,
    SpecFetchError,
)

_read_dep = require_permission(RT_INTEGRATION_API_INTEGRATION, "read")
_manage_dep = require_permission(RT_INTEGRATION_API_INTEGRATION, "manage")

_service = ApiIntegrationService()
_session_service = ApiSessionService()


def _tenant_id(db: AsyncSession) -> uuid.UUID | None:
    return scope_for_session(db)


def _http_error(exc: Exception) -> HTTPException:
    status_code = int(getattr(exc, "status_code", 422) or 422)
    if hasattr(exc, "to_detail"):
        detail = exc.to_detail()  # type: ignore[attr-defined]
    else:
        detail = {
            "error": getattr(exc, "code", "error"),
            "message": str(exc),
            "problems": [],
        }
    return HTTPException(status_code=status_code, detail=detail)


async def _actor_id(request: Request, db: AsyncSession) -> uuid.UUID | None:
    """Resolve the calling PlatformUser id for version traceability (best-effort)."""
    claims: dict[str, Any] = getattr(request.state, "identity", {}) or {}
    sub = claims.get("sub")
    if not sub:
        return None
    try:
        result = await execute_unscoped(
            db, select(PlatformUser).where(PlatformUser.sub == sub)
        )
        user = result.scalar_one_or_none()
        return user.id if user is not None else None
    except Exception:  # noqa: BLE001 — traceability is best-effort
        return None


# ── Core integration router ──────────────────────────────────────────────────

ApiIntegrationRouter = APIRouter(
    prefix="/api-integrations", tags=["API Integrations"]
)


@ApiIntegrationRouter.post("/spec-fetch", response_model=ApiSpecFetchResponse)
async def fetch_api_spec(
    body: ApiSpecFetchRequest,
    _: dict = Depends(_read_dep),
) -> dict[str, Any]:
    """Retrieve an OpenAPI document from a URL (used by import/upgrade screens)."""
    try:
        fetched = await fetch_spec_from_url(body.url)
        return {
            "content": fetched.content,
            "source_url": fetched.source_url,
            "source_format": fetched.source_format,
        }
    except SpecFetchError as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.get("", response_model=list[ApiIntegrationSummary])
async def list_api_integrations(
    request: Request,
    db: DbSession,
    response: Response,
    _: dict = Depends(_read_dep),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[dict[str, Any]]:
    """List the tenant's API integrations with counts and active-version indicator."""
    items, total = await _service.list_integrations(
        db, _tenant_id(db), limit=limit, offset=offset
    )
    response.headers["X-Total-Count"] = str(total)
    return items


@ApiIntegrationRouter.post(
    "",
    response_model=ApiIntegrationDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_integration(
    body: ApiIntegrationCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Create a draft API integration (name, slug, description)."""
    try:
        server = await _service.create_integration(
            db,
            _tenant_id(db),
            name=body.name,
            slug=body.slug,
            description=body.description,
        )
        fresh = await _service.require_integration(db, _tenant_id(db), server.id)
        return serialize_integration_detail(fresh)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.get("/{integration_id}", response_model=ApiIntegrationDetail)
async def get_api_integration(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> dict[str, Any]:
    """Integration detail with active version/catalogue/versions/sessions."""
    try:
        server = await _service.require_integration(
            db, _tenant_id(db), integration_id
        )
        return serialize_integration_detail(server)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.put("/{integration_id}", response_model=ApiIntegrationDetail)
async def update_api_integration(
    integration_id: uuid.UUID,
    body: ApiIntegrationUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Update basic info (name, description); slug immutable once exposed."""
    fields = body.model_fields_set
    try:
        server = await _service.update_integration(
            db,
            _tenant_id(db),
            integration_id,
            name=body.name if "name" in fields else None,
            slug=body.slug if "slug" in fields else None,
            description=body.description if "description" in fields else "__unset__",
        )
        return serialize_integration_detail(server)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.delete(
    "/{integration_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_api_integration(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> None:
    """Delete the integration, versions/operations, projected tools and sessions."""
    try:
        await _service.delete_integration(db, _tenant_id(db), integration_id)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.post(
    "/{integration_id}/spec-imports",
    response_model=ApiInitialSpecImportResult,
    status_code=status.HTTP_201_CREATED,
)
async def import_api_spec(
    integration_id: uuid.UUID,
    body: ApiInitialSpecImportRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Initial OpenAPI 3.x JSON/YAML import — creates draft version 1."""
    try:
        return await _service.import_initial_spec(
            db,
            _tenant_id(db),
            integration_id,
            content=body.resolved_content,
            source_format=body.source_format,
            source_url=body.resolved_source_url,
            created_by_id=await _actor_id(request, db),
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.post(
    "/{integration_id}/activate", response_model=ApiActivationResponse
)
async def activate_api_integration(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Activate the draft integration by activating its current version."""
    try:
        return await _service.activate_integration(
            db,
            _tenant_id(db),
            integration_id,
            activated_by_id=await _actor_id(request, db),
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationRouter.post(
    "/{integration_id}/deactivate", response_model=ApiActivationResponse
)
async def deactivate_api_integration(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Hide projected tools without deleting rows/grants/bindings."""
    try:
        return await _service.deactivate_integration(
            db, _tenant_id(db), integration_id
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


# ── Version router ───────────────────────────────────────────────────────────

ApiIntegrationVersionRouter = APIRouter(
    prefix="/api-integrations/{integration_id}/versions",
    tags=["API Integrations — Versions"],
)


@ApiIntegrationVersionRouter.get(
    "", response_model=list[ApiIntegrationVersionSummary]
)
async def list_api_versions(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> list[dict[str, Any]]:
    """List versions with status/counts/traceability/change summary."""
    try:
        return await _service.list_versions(db, _tenant_id(db), integration_id)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.post(
    "/compare", response_model=ApiVersionCompareResult
)
async def compare_api_version(
    integration_id: uuid.UUID,
    body: ApiVersionCompareRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> dict[str, Any]:
    """Validate a candidate spec and compare it with the active version (creates nothing)."""
    try:
        return await _service.compare_version(
            db,
            _tenant_id(db),
            integration_id,
            content=body.resolved_content,
            source_format=body.source_format,
            source_url=body.resolved_source_url,
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.post("", response_model=ApiVersionSaveResponse)
async def save_api_version(
    integration_id: uuid.UUID,
    body: ApiVersionSaveRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Save an upgraded specification (new non-active draft only when changed)."""
    try:
        curation = [
            item.model_dump(exclude_unset=True) for item in body.operations
        ]
        return await _service.save_version(
            db,
            _tenant_id(db),
            integration_id,
            content=body.resolved_content,
            source_format=body.source_format,
            source_url=body.resolved_source_url,
            curation_updates=curation,
            created_by_id=await _actor_id(request, db),
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.get(
    "/{version_id}", response_model=ApiIntegrationVersionDetail
)
async def get_api_version(
    integration_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> dict[str, Any]:
    """Version detail with metadata, catalogue and editable flag."""
    try:
        return await _service.get_version_detail(
            db, _tenant_id(db), integration_id, version_id
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.put(
    "/{version_id}/operations", response_model=ApiVersionOperationsResult
)
async def update_api_version_operations(
    integration_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ApiVersionOperationsUpdateRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """In-place curation/exposure update (never creates a version)."""
    try:
        updates = [
            item.model_dump(exclude_unset=True) for item in body.operations
        ]
        return await _service.update_version_operations(
            db, _tenant_id(db), integration_id, version_id, updates
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.post(
    "/{version_id}/operations/test", response_model=ApiOperationTestResponse
)
async def test_api_operation(
    integration_id: uuid.UUID,
    version_id: uuid.UUID,
    body: ApiOperationTestRequest,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> dict[str, Any]:
    """Try one operation from a version using the integration's sessions.

    Works for draft, active or historical versions (confirms configuration
    before or after activation); credentials stay inside Control Center.
    """
    try:
        server = await _service.require_integration(db, _tenant_id(db), integration_id)
        context = await _service.versions.get_version_context(db, server, version_id)
        version = context["version"]
        operation = next(
            (op for op in (version.operations or []) if op.operation_key == body.operation_key),
            None,
        )
        if operation is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "operation_not_found",
                    "message": "Operation not found in this version.",
                    "problems": [],
                },
            )
        problems = validate_mcp_tool_input(
            operation.tool_name, body.tool_input, operation.input_schema
        )
        if problems:
            return {
                "success": False,
                "result": None,
                "error": "Input validation failed: " + "; ".join(problems),
                "raw_response": None,
            }
        try:
            result = await RestExecutor().execute_operation(
                operation=operation,
                version=version,
                server=server,
                tool_input=body.tool_input,
                db=db,
                session_id=str(body.session_id) if body.session_id else None,
            )
            return {
                "success": True,
                "result": result,
                "error": None,
                "raw_response": result,
            }
        except RestExecutorError as exc:
            return {
                "success": False,
                "result": None,
                "error": exc.message,
                "raw_response": None,
            }
    except HTTPException:
        raise
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.post(
    "/{version_id}/activate", response_model=ApiVersionActivationResponse
)
async def activate_api_version(
    integration_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Explicit activation (forward or rollback by activating an older version)."""
    try:
        return await _service.activate_version(
            db,
            _tenant_id(db),
            integration_id,
            version_id,
            activated_by_id=await _actor_id(request, db),
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationVersionRouter.post(
    "/{version_id}/discard", response_model=ApiVersionDiscardResponse
)
async def discard_api_version(
    integration_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Discard an unactivated non-active draft version."""
    try:
        return await _service.discard_version(
            db, _tenant_id(db), integration_id, version_id
        )
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


# ── Session router ───────────────────────────────────────────────────────────

ApiIntegrationSessionRouter = APIRouter(
    prefix="/api-integrations/{integration_id}/sessions",
    tags=["API Integrations — Sessions"],
)


@ApiIntegrationSessionRouter.get("", response_model=list[ApiSessionRead])
async def list_api_sessions(
    integration_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_read_dep),
) -> list[dict[str, Any]]:
    """List API sessions with indicators only (never credentials)."""
    try:
        server = await _service.require_integration(
            db, _tenant_id(db), integration_id
        )
        sessions = await _session_service.list_sessions(db, server)
        return [serialize_session(session) for session in sessions]
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationSessionRouter.post(
    "", response_model=ApiSessionRead, status_code=status.HTTP_201_CREATED
)
async def create_api_session(
    integration_id: uuid.UUID,
    body: ApiSessionCreate,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Create a named API session (auth subset; credentials write-only)."""
    try:
        server = await _service.require_integration(
            db, _tenant_id(db), integration_id
        )
        session = await _session_service.create_session(
            db,
            server,
            name=body.name,
            description=body.description,
            auth_type=body.auth_type,
            credentials=body.credentials,
            credential_config=body.credential_config,
            identity_subject=body.identity_subject,
            identity_binding=body.identity_binding,
            is_default=body.is_default,
            is_active=body.is_active,
        )
        return serialize_session(session)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationSessionRouter.put("/{session_id}", response_model=ApiSessionRead)
async def update_api_session(
    integration_id: uuid.UUID,
    session_id: uuid.UUID,
    body: ApiSessionUpdate,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> dict[str, Any]:
    """Update/rotate a session (omitted credentials preserve the stored value)."""
    try:
        server = await _service.require_integration(
            db, _tenant_id(db), integration_id
        )
        fields = body.model_fields_set
        kwargs: dict[str, Any] = {}
        for key in (
            "name",
            "description",
            "auth_type",
            "credential_config",
            "identity_subject",
            "identity_binding",
            "is_default",
            "is_active",
        ):
            if key in fields:
                kwargs[key] = getattr(body, key)
        if "credentials" in fields:
            kwargs["credentials"] = body.credentials
        session = await _session_service.update_session(
            db, server, session_id, **kwargs
        )
        return serialize_session(session)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc


@ApiIntegrationSessionRouter.delete(
    "/{session_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_api_session(
    integration_id: uuid.UUID,
    session_id: uuid.UUID,
    request: Request,
    db: DbSession,
    _: dict = Depends(_manage_dep),
) -> None:
    """Delete a session and its protected credentials."""
    try:
        server = await _service.require_integration(
            db, _tenant_id(db), integration_id
        )
        await _session_service.delete_session(db, server, session_id)
    except _API_ERRORS as exc:
        raise _http_error(exc) from exc
