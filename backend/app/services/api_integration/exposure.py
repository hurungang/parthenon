"""In-place operation exposure / description curation service.

Curation edits mutate the chosen version's operation rows directly and NEVER
create a version. On the active version (with an active integration) the
projector projects/unprojects the stable tool row immediately — disabling
hides the tool while preserving its row, permission grants and skill
bindings, so re-enabling restores the previous state. Draft/inactive versions
(and an inactive integration) persist catalogue-only edits. View-only inactive
versions are rejected with structured errors.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.mcp_hub import McpServer, McpServerStatus
from app.services.api_integration.projector import (
    CuratorProjector,
    ProjectionValidationError,
    effective_description,
)
from app.services.api_integration.versions import (
    ApiIntegrationVersionService,
    VersionConflictError,
    VersionNotFoundError,
    VersionValidationError,
)

_UNSET = object()


class OperationExposureError(Exception):
    """Blocked/invalid exposure or curation edit mapped to a 4xx response."""

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
        *,
        code: str = "operation_exposure_error",
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.errors = list(errors or [])
        self.code = code
        self.status_code = status_code

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": self.errors,
        }


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


class OperationExposureService:
    """Apply in-place ``is_selected`` / ``curated_description`` edits."""

    def __init__(self) -> None:
        self.projector = CuratorProjector()
        self.versions = ApiIntegrationVersionService()

    @staticmethod
    def _map_error(exc: Exception) -> OperationExposureError:
        if isinstance(exc, OperationExposureError):
            return exc
        if isinstance(exc, VersionNotFoundError):
            return OperationExposureError(
                exc.message, code="version_not_found", status_code=404
            )
        if isinstance(exc, VersionConflictError):
            return OperationExposureError(
                exc.message, exc.errors, code=exc.code, status_code=409
            )
        if isinstance(exc, VersionValidationError):
            return OperationExposureError(
                exc.message,
                exc.errors,
                code=exc.code,
                status_code=exc.status_code,
            )
        if isinstance(exc, ProjectionValidationError):
            code = "operation_not_found" if exc.status_code == 404 else exc.code
            return OperationExposureError(
                exc.message, exc.errors, code=code, status_code=exc.status_code
            )
        raise exc

    async def set_exposure(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
        operation_key: str,
        *,
        is_selected: bool | None = None,
        curated_description: Any = _UNSET,
    ) -> dict[str, Any]:
        """Toggle exposure and/or edit the description of one operation in place."""
        update: dict[str, Any] = {"operation_key": operation_key}
        if is_selected is not None:
            update["is_selected"] = bool(is_selected)
        if curated_description is not _UNSET:
            update["curated_description"] = curated_description
        return await self.apply_updates(db, server, version_id, [update])

    async def apply_updates(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
        updates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Apply a batch of in-place operation curation updates."""
        if not updates:
            raise OperationExposureError(
                "No operation updates were provided.",
                [
                    {
                        "code": "empty_updates",
                        "field": "operations",
                        "problem": "The operations update list is empty.",
                        "remedy": "Provide at least one {operation_key, is_selected?, curated_description?} entry.",
                    }
                ],
                code="validation_failed",
            )
        try:
            context = await self.versions.get_version_context(
                db, server, version_id
            )
        except Exception as exc:  # noqa: BLE001 — map to structured error
            raise self._map_error(exc) from exc

        version = context["version"]
        profile = context["profile"]
        if not context["editable"]:
            raise OperationExposureError(
                "This version is view-only and cannot be modified.",
                [
                    {
                        "code": "version_not_editable",
                        "field": "version_id",
                        "problem": (
                            "Only the active version and the latest draft are editable; "
                            "other inactive versions are view-only."
                        ),
                        "remedy": (
                            "Activate this version or edit the active/latest-draft version."
                        ),
                    }
                ],
                code="version_not_editable",
                status_code=409,
            )

        try:
            result = await self.projector.update_version_curation(
                db, server, version, updates
            )
        except Exception as exc:  # noqa: BLE001 — map to structured error
            raise self._map_error(exc) from exc

        version_is_active = profile.active_version_id == version.id
        server_active = server.status == McpServerStatus.active
        is_live = bool(version_is_active and server_active)

        updated = []
        for op in result["updated_operations"]:
            updated.append(
                {
                    "operation_key": op.operation_key,
                    "is_selected": bool(op.is_selected),
                    "curated_description": op.curated_description,
                    "effective_description": effective_description(op),
                    "sync_status": _enum_value(op.sync_status),
                    "available": bool(is_live and op.is_selected),
                }
            )

        return {
            "version_id": str(version.id),
            "version_number": version.version_number,
            "version_status": _enum_value(version.status),
            "editable": True,
            "is_active": version_is_active,
            "is_live": is_live,
            "server_status": _enum_value(server.status),
            "exposed_count": int(result["exposed_count"]),
            "catalogue_count": int(result["catalogue_count"]),
            "updated": updated,
            "operations": result["operations"],
        }
