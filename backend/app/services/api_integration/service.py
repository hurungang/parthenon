"""API integration registry/lifecycle service.

Tenant-scoped CRUD over the shared tool server (``kind=api``) + profile,
summary/detail assembly, initial import delegation, version/curation/
activation delegation, integration activate/deactivate and delete cleanup.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import inspect as sa_inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiVersionStatus,
)
from app.db.models.mcp_hub import (
    SYSTEM_MANAGED_SERVER_SLUGS,
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpTool,
)
from app.services.agents.tool_naming import RESERVED_SERVER_NAMES
from app.services.api_integration.projector import (
    ActivationPrerequisiteError,
    CuratorProjector,
    effective_description,
    is_version_editable,
    load_profile,
    load_version_operations,
)
from app.services.api_integration.sessions import (
    ApiSessionService,
    serialize_session,
    session_is_usable,
)
from app.services.api_integration.spec_source import (
    SpecFetchError,
    fetch_spec_from_url,
    normalize_spec_url,
)
from app.services.api_integration.versions import (
    ApiIntegrationVersionService,
    VersionConflictError,
    VersionValidationError,
)

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_RESERVED_PREFIXES = ("system-", "decision-", "cc-")


# ── Errors ───────────────────────────────────────────────────────────────────


class ApiIntegrationError(Exception):
    """Base API integration error mapped to HTTP responses."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "api_integration_error",
        status_code: int = 400,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.errors = list(errors or [])

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": self.errors,
        }


class ApiIntegrationValidationError(ApiIntegrationError):
    """Structured validation/conflict error."""

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
        *,
        code: str = "validation_failed",
        status_code: int = 422,
    ) -> None:
        super().__init__(
            message, code=code, status_code=status_code, errors=errors
        )


class ApiIntegrationNotFoundError(ApiIntegrationError):
    """Integration (or owning tool server) not found in the calling tenant."""

    def __init__(self, message: str = "API integration not found") -> None:
        super().__init__(message, code="not_found", status_code=404)


# ── Serialization helpers ────────────────────────────────────────────────────


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _loaded(obj: Any, attr: str) -> Any:
    """Read a relationship only when it is eagerly loaded (async-safe)."""
    try:
        if attr in sa_inspect(obj).unloaded:
            return None
    except Exception:  # noqa: BLE001 — best-effort inspection
        return getattr(obj, attr, None)
    return getattr(obj, attr, None)


def _loaded_list(obj: Any, attr: str) -> list[Any]:
    value = _loaded(obj, attr)
    return list(value) if value else []


def _safe_attr(obj: Any, attr: str, default: Any = None) -> Any:
    """Read a scalar attribute without triggering async lazy/expired reloads.

    SQLAlchemy expires server-default/onupdate columns after a flush; reading
    them via ``getattr`` inside a serializer would attempt synchronous I/O in
    an async session. Return the loaded value when present, else *default*.
    """
    try:
        state = sa_inspect(obj)
        if attr in state.dict:
            return state.dict[attr]
        if attr in state.expired_attributes:
            return default
    except Exception:  # noqa: BLE001 — plain/mocked objects
        pass
    try:
        return getattr(obj, attr, default)
    except Exception:  # noqa: BLE001
        return default


def _dt_sort_key(value: Any) -> float:
    if isinstance(value, datetime):
        try:
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc).timestamp()
            return value.timestamp()
        except Exception:  # noqa: BLE001
            return 0.0
    return 0.0


def _server_load_options() -> list[Any]:
    return [
        selectinload(McpServer.profile)
        .selectinload(ApiIntegrationProfile.versions)
        .selectinload(ApiIntegrationVersion.operations),
        selectinload(McpServer.sessions),
    ]


def serialize_operation(
    operation: ApiOperation,
    *,
    editable: bool = False,
    version_is_active: bool = False,
    server_status: Any = McpServerStatus.active,
) -> dict[str, Any]:
    """Response-safe operation read model."""
    server_active = _enum_value(server_status) == McpServerStatus.active.value
    is_available = bool(version_is_active and server_active and operation.is_selected)
    if is_available:
        availability = "available"
    elif operation.is_selected and version_is_active and not server_active:
        availability = "unavailable"
    elif operation.is_selected:
        availability = "pending"
    else:
        availability = "inactive"
    return {
        "id": operation.id,
        "version_id": operation.api_integration_version_id,
        "operation_key": operation.operation_key,
        "operation_id": operation.operation_id,
        "method": operation.method,
        "path": operation.path,
        "summary": operation.summary,
        "api_description": operation.api_description,
        "curated_description": operation.curated_description,
        "effective_description": effective_description(operation),
        "input_schema": operation.input_schema or {},
        "response_schema": operation.response_schema,
        "tool_name": operation.tool_name,
        "is_selected": bool(operation.is_selected),
        "sync_status": operation.sync_status,
        "availability": availability,
        "is_available": is_available,
        "editable": bool(editable),
        "created_at": _iso(_safe_attr(operation, "created_at")),
        "updated_at": _iso(_safe_attr(operation, "updated_at")),
    }


def serialize_version_summary(
    version: ApiIntegrationVersion,
    *,
    profile: ApiIntegrationProfile | None = None,
    versions: list[ApiIntegrationVersion] | None = None,
    editable: bool | None = None,
    is_active: bool | None = None,
    integration_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Response-safe version summary with counts/traceability."""
    operations = _loaded_list(version, "operations")
    if versions is None:
        versions = [version]
    if editable is None:
        editable = (
            is_version_editable(profile, version, versions)
            if profile is not None
            else version.status == ApiVersionStatus.active
        )
    if is_active is None:
        if profile is not None:
            is_active = profile.active_version_id == version.id
        else:
            is_active = version.status == ApiVersionStatus.active
    return {
        "id": version.id,
        "integration_id": (
            integration_id
            if integration_id is not None
            else (profile.tool_server_id if profile is not None else None)
        ),
        "version_number": version.version_number,
        "status": version.status,
        "source_format": version.source_format,
        "spec_title": version.spec_title,
        "spec_version": version.spec_version,
        "base_url": version.base_url,
        "source_url": getattr(version, "source_url", None),
        "parse_status": version.parse_status,
        "parse_errors": list(version.parse_errors or []),
        "warnings": list(version.warnings or []),
        "content_hash": version.content_hash,
        "base_version_id": version.base_version_id,
        "change_summary": version.change_summary,
        "created_by_id": version.created_by_id,
        "created_at": _iso(_safe_attr(version, "created_at")),
        "activated_by_id": version.activated_by_id,
        "activated_at": _iso(_safe_attr(version, "activated_at")),
        "catalogue_count": len(operations),
        "exposed_count": sum(1 for op in operations if op.is_selected),
        "editable": bool(editable),
        "is_active": bool(is_active),
    }


def serialize_version_detail(
    version: ApiIntegrationVersion,
    *,
    profile: ApiIntegrationProfile,
    versions: list[ApiIntegrationVersion],
    server: McpServer,
    editable: bool,
    is_active: bool,
) -> dict[str, Any]:
    summary = serialize_version_summary(
        version,
        profile=profile,
        versions=versions,
        editable=editable,
        is_active=is_active,
    )
    operations = sorted(
        _loaded_list(version, "operations"), key=lambda op: op.operation_key
    )
    summary["operations"] = [
        serialize_operation(
            op,
            editable=editable,
            version_is_active=is_active,
            server_status=server.status,
        )
        for op in operations
    ]
    return summary


def _find_version_by_id(
    versions: list[ApiIntegrationVersion], version_id: uuid.UUID | None
) -> ApiIntegrationVersion | None:
    if version_id is None:
        return None
    for version in versions:
        if version.id == version_id:
            return version
    return None


def _display_version(
    profile: ApiIntegrationProfile | None,
    versions: list[ApiIntegrationVersion],
) -> ApiIntegrationVersion | None:
    if profile is not None and profile.active_version_id is not None:
        active = _find_version_by_id(versions, profile.active_version_id)
        if active is not None:
            return active
    if versions:
        return max(versions, key=lambda v: v.version_number)
    return None


def _wizard_stage(
    server: McpServer,
    versions: list[ApiIntegrationVersion],
    display: ApiIntegrationVersion | None,
    sessions: list[McpSession],
) -> str:
    """Derived wizard stage: never stored."""
    if not versions or display is None:
        return "import"
    operations = _loaded_list(display, "operations")
    if not any(op.is_selected for op in operations):
        return "curation"
    active_sessions = [s for s in sessions if s.is_active]
    if not any(session_is_usable(s) for s in active_sessions):
        return "session"
    return "review"


def serialize_integration_summary(server: McpServer) -> dict[str, Any]:
    """Response-safe integration summary (list row)."""
    profile = _loaded(server, "profile")
    versions = (
        sorted(
            _loaded_list(profile, "versions"),
            key=lambda v: v.version_number,
            reverse=True,
        )
        if profile is not None
        else []
    )
    sessions = _loaded_list(server, "sessions")
    active_version = (
        _find_version_by_id(versions, profile.active_version_id)
        if profile is not None
        else None
    )
    latest_version = versions[0] if versions else None
    display = active_version or latest_version
    operations = _loaded_list(display, "operations") if display is not None else []

    timestamps = [
        _safe_attr(server, "updated_at"),
        _safe_attr(server, "created_at"),
    ]
    if display is not None:
        timestamps.append(_safe_attr(display, "created_at"))
        activated_at = _safe_attr(display, "activated_at")
        if activated_at:
            timestamps.append(activated_at)
        for op in operations:
            timestamps.append(_safe_attr(op, "updated_at"))
    for session in sessions:
        timestamps.append(_safe_attr(session, "updated_at"))
    timestamps = [t for t in timestamps if isinstance(t, datetime)]
    last_updated = max(timestamps, key=_dt_sort_key) if timestamps else None

    return {
        "id": server.id,
        "name": server.name,
        "slug": server.slug,
        "description": server.description,
        "kind": "api",
        "status": server.status,
        "base_url": server.base_url or "",
        "active_version_id": active_version.id if active_version is not None else None,
        "active_version_number": (
            active_version.version_number if active_version is not None else None
        ),
        "active_version": (
            serialize_version_summary(
                active_version,
                profile=profile,
                versions=versions,
            )
            if active_version is not None
            else None
        ),
        "latest_version": (
            serialize_version_summary(
                latest_version,
                profile=profile,
                versions=versions,
            )
            if latest_version is not None
            else None
        ),
        "version_count": len(versions),
        "exposed_count": sum(1 for op in operations if op.is_selected),
        "catalogue_count": len(operations),
        "session_count": len(sessions),
        "wizard_stage": _wizard_stage(server, versions, display, sessions),
        "created_at": _iso(_safe_attr(server, "created_at")),
        "updated_at": _iso(_safe_attr(server, "updated_at")),
        "last_updated_at": _iso(last_updated),
    }


def serialize_integration_detail(server: McpServer) -> dict[str, Any]:
    """Integration detail incl. active/display version catalogue + versions + sessions."""
    summary = serialize_integration_summary(server)
    profile = _loaded(server, "profile")
    versions = (
        sorted(
            _loaded_list(profile, "versions"),
            key=lambda v: v.version_number,
            reverse=True,
        )
        if profile is not None
        else []
    )
    active_version = (
        _find_version_by_id(versions, profile.active_version_id)
        if profile is not None
        else None
    )
    display = active_version or (versions[0] if versions else None)
    operations = (
        sorted(
            _loaded_list(display, "operations"), key=lambda op: op.operation_key
        )
        if display is not None
        else []
    )
    editable = (
        is_version_editable(profile, display, versions)
        if profile is not None and display is not None
        else False
    )
    summary["catalogue_version_id"] = display.id if display is not None else None
    # Editable version for the caller: active version, else latest draft, else display.
    drafts = [v for v in versions if v.status == ApiVersionStatus.draft]
    editable_version = (
        active_version
        or (max(drafts, key=lambda v: v.version_number) if drafts else None)
        or display
    )
    summary["editable_version"] = (
        serialize_version_summary(
            editable_version, profile=profile, versions=versions
        )
        if editable_version is not None
        else None
    )
    summary["catalogue"] = [
        serialize_operation(
            op,
            editable=editable,
            version_is_active=bool(
                profile is not None
                and display is not None
                and profile.active_version_id == display.id
            ),
            server_status=server.status,
        )
        for op in operations
    ]
    summary["versions"] = [
        serialize_version_summary(
            version, profile=profile, versions=versions
        )
        for version in versions
    ]
    summary["sessions"] = [
        serialize_session(session)
        for session in sorted(
            _loaded_list(server, "sessions"), key=lambda s: (s.name, str(s.id))
        )
    ]
    return summary


# ── Service ──────────────────────────────────────────────────────────────────


class ApiIntegrationService:
    """Tenant-scoped API integration registry/lifecycle service."""

    def __init__(self) -> None:
        self.projector = CuratorProjector()
        self.versions = ApiIntegrationVersionService()
        self.sessions = ApiSessionService()

    # ── Queries ───────────────────────────────────────────────────────────

    def _server_stmt(self, tenant_id: uuid.UUID | None):
        stmt = (
            select(McpServer)
            .options(*_server_load_options())
            .where(McpServer.kind == McpServerKind.api)
            .execution_options(populate_existing=True)
        )
        if tenant_id is not None:
            stmt = stmt.where(McpServer.tenant_id == tenant_id)
        return stmt

    async def require_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
    ) -> McpServer:
        parsed = integration_id
        if not isinstance(parsed, uuid.UUID):
            try:
                parsed = uuid.UUID(str(integration_id))
            except (ValueError, TypeError) as exc:
                raise ApiIntegrationNotFoundError() from exc
        result = await db.execute(
            self._server_stmt(tenant_id).where(McpServer.id == parsed)
        )
        server = result.scalar_one_or_none()
        if server is None:
            raise ApiIntegrationNotFoundError()
        return server

    async def list_integrations(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        stmt = self._server_stmt(tenant_id)
        all_rows = (
            await db.execute(stmt.order_by(McpServer.name, McpServer.id))
        ).scalars().all()
        items = [serialize_integration_summary(server) for server in all_rows]
        total = len(items)
        return items[offset : offset + limit], total

    # ── Validation helpers ────────────────────────────────────────────────

    @staticmethod
    def _validate_slug(slug: str) -> str:
        cleaned = str(slug or "").strip().lower()
        if not cleaned or len(cleaned) > 100 or not _SLUG_RE.match(cleaned):
            raise ApiIntegrationValidationError(
                "Invalid integration slug.",
                [
                    {
                        "code": "invalid_slug",
                        "field": "slug",
                        "problem": (
                            "Slug must be lowercase letters, digits and hyphens "
                            "(1–100 characters, no leading/trailing hyphen)."
                        ),
                        "remedy": "Example: 'billing-api'.",
                    }
                ],
            )
        if (
            cleaned in RESERVED_SERVER_NAMES
            or cleaned in SYSTEM_MANAGED_SERVER_SLUGS
            or cleaned.startswith(_RESERVED_PREFIXES)
        ):
            raise ApiIntegrationValidationError(
                f"The slug '{cleaned}' is reserved for built-in tools.",
                [
                    {
                        "code": "reserved_slug",
                        "field": "slug",
                        "problem": f"The slug '{cleaned}' is reserved.",
                        "remedy": (
                            "Choose a slug that is not 'system', 'decision' or 'cc' "
                            "and does not start with 'system-', 'decision-' or 'cc-'."
                        ),
                    }
                ],
                code="reserved_slug",
                status_code=409,
            )
        return cleaned

    async def _slug_exists(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        slug: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> bool:
        stmt = select(McpServer.id).where(McpServer.slug == slug)
        if tenant_id is not None:
            stmt = stmt.where(McpServer.tenant_id == tenant_id)
        if exclude_id is not None:
            stmt = stmt.where(McpServer.id != exclude_id)
        return (await db.execute(stmt.limit(1))).first() is not None

    # ── CRUD ──────────────────────────────────────────────────────────────

    async def create_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        *,
        name: str,
        slug: str,
        description: str | None = None,
    ) -> McpServer:
        clean_name = str(name or "").strip()
        if not clean_name or len(clean_name) > 200:
            raise ApiIntegrationValidationError(
                "Integration name is required.",
                [
                    {
                        "code": "invalid_name",
                        "field": "name",
                        "problem": "A non-empty name (≤200 characters) is required.",
                        "remedy": "Provide the integration name.",
                    }
                ],
            )
        clean_slug = self._validate_slug(slug)
        if await self._slug_exists(db, tenant_id, clean_slug):
            raise ApiIntegrationValidationError(
                f"An integration or MCP server with slug '{clean_slug}' already exists.",
                [
                    {
                        "code": "slug_exists",
                        "field": "slug",
                        "problem": (
                            f"The slug '{clean_slug}' is already used by another "
                            "MCP server or API integration in this workspace."
                        ),
                        "remedy": "Choose a unique slug.",
                    }
                ],
                code="slug_exists",
                status_code=409,
            )
        now = datetime.now(timezone.utc)
        server = McpServer(
            tenant_id=tenant_id,
            name=clean_name,
            slug=clean_slug,
            description=description,
            kind=McpServerKind.api,
            base_url="",
            status=McpServerStatus.draft,
            created_at=now,
            updated_at=now,
        )
        db.add(server)
        await db.flush()
        profile = ApiIntegrationProfile(
            tool_server_id=server.id, created_at=now, updated_at=now
        )
        db.add(profile)
        await db.flush()
        return server

    async def update_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        *,
        name: str | None = None,
        slug: str | None = None,
        description: Any = "__unset__",
    ) -> McpServer:
        server = await self.require_integration(db, tenant_id, integration_id)
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name or len(clean_name) > 200:
                raise ApiIntegrationValidationError(
                    "Integration name is required.",
                    [
                        {
                            "code": "invalid_name",
                            "field": "name",
                            "problem": "A non-empty name (≤200 characters) is required.",
                            "remedy": "Provide a valid integration name.",
                        }
                    ],
                )
            server.name = clean_name
        if slug is not None:
            clean_slug = self._validate_slug(slug)
            if clean_slug != server.slug:
                versions = _loaded_list(
                    _loaded(server, "profile"), "versions"
                ) if _loaded(server, "profile") else []
                tool_existing = (
                    await db.execute(
                        select(McpTool.id).where(McpTool.server_id == server.id).limit(1)
                    )
                ).first()
                if versions or tool_existing is not None:
                    raise ApiIntegrationValidationError(
                        "The slug is immutable once the integration has a specification or projected tools.",
                        [
                            {
                                "code": "slug_immutable",
                                "field": "slug",
                                "problem": "The integration slug cannot be changed once exposed.",
                                "remedy": "Keep the existing slug; create a new integration for a different slug.",
                            }
                        ],
                        code="slug_immutable",
                        status_code=409,
                    )
                if await self._slug_exists(
                    db, tenant_id, clean_slug, exclude_id=server.id
                ):
                    raise ApiIntegrationValidationError(
                        f"An integration or MCP server with slug '{clean_slug}' already exists.",
                        [
                            {
                                "code": "slug_exists",
                                "field": "slug",
                                "problem": f"The slug '{clean_slug}' is already in use.",
                                "remedy": "Choose a unique slug.",
                            }
                        ],
                        code="slug_exists",
                        status_code=409,
                    )
                server.slug = clean_slug
        if description != "__unset__":
            server.description = description
        server.updated_at = datetime.now(timezone.utc)
        await db.flush()
        await db.refresh(server)
        return await self.require_integration(db, tenant_id, server.id)

    async def delete_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
    ) -> None:
        server = await self.require_integration(db, tenant_id, integration_id)
        await self.projector.delete_projection(db, server)
        await db.delete(server)
        await db.flush()

    async def _resolve_spec_input(
        self,
        *,
        content: str | dict[str, Any] | None,
        source_format: Any,
        source_url: str | None,
    ) -> tuple[str | dict[str, Any], Any, str | None]:
        """Resolve inline spec content or fetch it from an optional source URL."""
        clean_url = (
            normalize_spec_url(source_url)
            if source_url is not None and str(source_url).strip()
            else None
        )
        has_content = (
            bool(content.strip()) if isinstance(content, str) else bool(content)
        )
        if not has_content:
            if clean_url is None:
                raise SpecFetchError(
                    "Provide the OpenAPI specification content or a specification URL.",
                    code="missing_spec_content",
                )
            fetched = await fetch_spec_from_url(clean_url)
            return fetched.content, source_format, fetched.source_url
        return content, source_format, clean_url

    # ── Initial import ────────────────────────────────────────────────────

    async def import_initial_spec(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        *,
        content: str | dict[str, Any],
        source_format: Any = None,
        source_url: str | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        resolved_content, resolved_format, clean_source_url = (
            await self._resolve_spec_input(
                content=content,
                source_format=source_format,
                source_url=source_url,
            )
        )
        version = await self.versions.create_initial_version(
            db,
            server,
            resolved_content,
            resolved_format,
            created_by_id=created_by_id,
            source_url=clean_source_url,
        )
        context = await self.versions.get_version_context(db, server, version.id)
        fresh_version: ApiIntegrationVersion = context["version"]
        profile: ApiIntegrationProfile = context["profile"]
        versions = context["versions"]
        return {
            "integration_id": server.id,
            "version": serialize_version_summary(
                fresh_version,
                profile=profile,
                versions=versions,
                editable=True,
                is_active=False,
            ),
            "catalogue": [
                serialize_operation(
                    op,
                    editable=True,
                    version_is_active=False,
                    server_status=server.status,
                )
                for op in sorted(
                    _loaded_list(fresh_version, "operations"),
                    key=lambda op: op.operation_key,
                )
            ],
            "warnings": list(fresh_version.warnings or []),
            "parse_status": fresh_version.parse_status,
            "catalogue_count": len(_loaded_list(fresh_version, "operations")),
            "exposed_count": sum(
                1
                for op in _loaded_list(fresh_version, "operations")
                if op.is_selected
            ),
        }

    # ── Lifecycle ─────────────────────────────────────────────────────────

    async def activate_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        *,
        activated_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        profile = await load_profile(db, server)
        versions = sorted(
            await self.versions._load_versions(db, profile),
            key=lambda v: v.version_number,
        )
        if not versions:
            raise ApiIntegrationValidationError(
                "Import an OpenAPI specification before activating the integration.",
                [
                    {
                        "code": "no_version",
                        "field": "versions",
                        "problem": "The integration has no specification version.",
                        "remedy": "Import an OpenAPI 3.x specification first (creates version 1).",
                    }
                ],
                code="no_version",
                status_code=409,
            )
        target = _find_version_by_id(versions, profile.active_version_id)
        if target is None:
            target = max(versions, key=lambda v: v.version_number)
        summary = await self.versions.activate_version(
            db,
            server,
            target.id,
            activated_by_id=activated_by_id,
        )
        activated = summary["version"]
        versions_after = summary.get("versions", versions)
        profile_after = summary.get("profile", profile)
        return {
            "integration_id": server.id,
            "status": server.status,
            "active_version_id": activated.id,
            "active_version_number": activated.version_number,
            "active_version": serialize_version_summary(
                activated,
                profile=profile_after,
                versions=versions_after,
            ),
            "exposed_count": summary.get("exposed_count", 0),
            "hidden_tool_count": 0,
            "message": f"Version {activated.version_number} activated.",
        }

    async def deactivate_integration(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        profile = await load_profile(db, server)
        versions = sorted(
            await self.versions._load_versions(db, profile),
            key=lambda v: v.version_number,
        )
        result = await self.projector.deactivate_integration_projection(
            db, server
        )
        active = _find_version_by_id(versions, profile.active_version_id)
        return {
            "integration_id": server.id,
            "status": server.status,
            "active_version_id": active.id if active is not None else None,
            "active_version_number": (
                active.version_number if active is not None else None
            ),
            "active_version": (
                serialize_version_summary(
                    active, profile=profile, versions=versions
                )
                if active is not None
                else None
            ),
            "exposed_count": sum(
                1
                for op in _loaded_list(active, "operations")
                if op.is_selected
            )
            if active is not None
            else 0,
            "hidden_tool_count": result.get("hidden_tool_count", 0),
            "message": "Integration deactivated; projected tools are hidden.",
        }

    # ── Version delegation ────────────────────────────────────────────────

    async def compare_version(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        *,
        content: str | dict[str, Any],
        source_format: Any = None,
        source_url: str | None = None,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        resolved_content, resolved_format, clean_source_url = (
            await self._resolve_spec_input(
                content=content,
                source_format=source_format,
                source_url=source_url,
            )
        )
        comparison = await self.versions.compare_candidate(
            db,
            server,
            resolved_content,
            resolved_format,
            source_url=clean_source_url,
        )
        return comparison.to_result()

    async def save_version(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        *,
        content: str | dict[str, Any],
        source_format: Any = None,
        source_url: str | None = None,
        curation_updates: list[dict[str, Any]] | None = None,
        created_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        resolved_content, resolved_format, clean_source_url = (
            await self._resolve_spec_input(
                content=content,
                source_format=source_format,
                source_url=source_url,
            )
        )
        result = await self.versions.save_upgrade_version(
            db,
            server,
            resolved_content,
            resolved_format,
            curation_updates=curation_updates,
            created_by_id=created_by_id,
            source_url=clean_source_url if clean_source_url is not None else None,
        )
        version_summary = None
        if result.version is not None:
            profile = await load_profile(db, server)
            versions = [result.version]
            version_summary = serialize_version_summary(
                result.version,
                profile=profile,
                versions=versions,
                editable=True,
                is_active=False,
            )
        return result.to_response(version_summary=version_summary)

    async def list_versions(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
    ) -> list[dict[str, Any]]:
        server = await self.require_integration(db, tenant_id, integration_id)
        profile = await load_profile(db, server)
        versions = await self.versions._load_versions(db, profile)
        ordered = sorted(
            versions, key=lambda v: v.version_number, reverse=True
        )
        return [
            serialize_version_summary(
                version,
                profile=profile,
                versions=versions,
                editable=is_version_editable(profile, version, versions),
                is_active=profile.active_version_id == version.id,
            )
            for version in ordered
        ]

    async def get_version_detail(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        version_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        context = await self.versions.get_version_context(
            db, server, version_id
        )
        return serialize_version_detail(
            context["version"],
            profile=context["profile"],
            versions=context["versions"],
            server=server,
            editable=context["editable"],
            is_active=context["is_active"],
        )

    async def update_version_operations(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        version_id: uuid.UUID | str,
        updates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        context = await self.versions.get_version_context(
            db, server, version_id
        )
        version: ApiIntegrationVersion = context["version"]
        profile: ApiIntegrationProfile = context["profile"]
        result = await self.versions.update_version_operations(
            db, server, version_id, updates
        )
        version_is_active = profile.active_version_id == version.id
        server_active = server.status == McpServerStatus.active
        is_live = bool(version_is_active and server_active)
        operations = sorted(
            result["operations"], key=lambda op: op.operation_key
        )
        updated = [
            {
                "operation_key": op.operation_key,
                "is_selected": bool(op.is_selected),
                "curated_description": op.curated_description,
                "effective_description": effective_description(op),
                "sync_status": _enum_value(op.sync_status),
                "available": bool(is_live and op.is_selected),
            }
            for op in result["updated_operations"]
        ]
        return {
            "version_id": version.id,
            "version_number": version.version_number,
            "version_status": version.status,
            "editable": True,
            "is_active": version_is_active,
            "is_live": is_live,
            "server_status": server.status,
            "exposed_count": int(result["exposed_count"]),
            "catalogue_count": int(result["catalogue_count"]),
            "updated": updated,
            "operations": [
                serialize_operation(
                    op,
                    editable=context["editable"],
                    version_is_active=version_is_active,
                    server_status=server.status,
                )
                for op in operations
            ],
        }

    async def activate_version(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        version_id: uuid.UUID | str,
        *,
        activated_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        summary = await self.versions.activate_version(
            db, server, version_id, activated_by_id=activated_by_id
        )
        activated = summary["version"]
        demoted = summary.get("demoted_version")
        profile = summary.get("profile") or await load_profile(db, server)
        versions = summary.get("versions") or []
        return {
            "integration_id": server.id,
            "active_version_id": activated.id,
            "active_version_number": activated.version_number,
            "activated_version": serialize_version_summary(
                activated, profile=profile, versions=versions
            ),
            "demoted_version": (
                serialize_version_summary(
                    demoted, profile=profile, versions=versions
                )
                if demoted is not None
                else None
            ),
            "integration_status": server.status,
            "exposed_count": summary.get("exposed_count", 0),
            "catalogue_count": summary.get("catalogue_count", 0),
            "tool_count": summary.get("tool_count", 0),
            "message": f"Version {activated.version_number} activated.",
        }

    async def discard_version(
        self,
        db: AsyncSession,
        tenant_id: uuid.UUID | None,
        integration_id: uuid.UUID | str,
        version_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        server = await self.require_integration(db, tenant_id, integration_id)
        result = await self.versions.discard_version(db, server, version_id)
        return {
            "discarded_version_id": result["discarded_version_id"],
            "version_number": result["version_number"],
            "message": f"Version {result['version_number']} discarded.",
        }
