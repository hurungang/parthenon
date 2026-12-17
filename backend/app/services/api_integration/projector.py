"""Curator & Projector for API integration versions.

Owns persistence of a version's full operation catalogue, in-place curation
(enable/disable + curated descriptions), activation-prerequisite validation,
and the stable tool projection used on activation/rollback/deactivation/
deletion.

Stable tool rows: one ``McpTool`` row per integration + operation identity
(``tool_name``) across versions. Activation repoints ``api_operation_id`` and
updates the description/schema, activates selected operations and deactivates
absent/unselected ones while preserving rows, permission grants and skill
bindings. The active version's ``base_url`` snapshot is copied into the shared
tool server's ``base_url`` display mirror (never used as a call target).
"""
from __future__ import annotations

import re
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiOperationSyncStatus,
    ApiSpecParseStatus,
    ApiVersionStatus,
)
from app.db.models.mcp_hub import (
    SYSTEM_MANAGED_SERVER_SLUGS,
    McpServer,
    McpServerKind,
    McpServerStatus,
    McpSession,
    McpSessionAuthType,
    McpTool,
)
from app.db.models.skills import SkillToolBinding
from app.services.agents.tool_naming import RESERVED_SERVER_NAMES

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")


# ── Shared helpers ───────────────────────────────────────────────────────────


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def effective_description(operation: ApiOperation) -> str | None:
    """Effective tool description: curated override → API description → summary."""
    curated = _normalize_text(getattr(operation, "curated_description", None))
    if curated:
        return curated
    return _normalize_text(getattr(operation, "api_description", None)) or _normalize_text(
        getattr(operation, "summary", None)
    )


def _problem(code: str, field: str, problem: str, remedy: str) -> dict[str, str]:
    return {"code": code, "field": field, "problem": problem, "remedy": remedy}


class ActivationPrerequisiteError(Exception):
    """Structured activation prerequisite failure."""

    code = "activation_prerequisites_failed"

    def __init__(
        self,
        message: str,
        errors: list[dict[str, str]] | None = None,
        *,
        status_code: int = 422,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.errors = list(errors or [])
        self.status_code = status_code

    def to_detail(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "problems": self.errors,
        }


class ProjectionValidationError(Exception):
    """Structured curation/transition validation error."""

    def __init__(
        self,
        message: str,
        errors: list[dict[str, str]] | None = None,
        *,
        code: str = "validation_failed",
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


def is_version_editable(
    profile: ApiIntegrationProfile,
    version: ApiIntegrationVersion,
    versions: list[ApiIntegrationVersion],
) -> bool:
    """The active version and the latest draft are editable; other inactive versions are view-only."""
    if profile.active_version_id == version.id:
        return True
    if version.status == ApiVersionStatus.active:
        return True
    drafts = [v for v in versions if v.status == ApiVersionStatus.draft]
    if not drafts:
        return False
    latest_draft = max(drafts, key=lambda v: v.version_number)
    return latest_draft.id == version.id


def _version_sort_key(version: ApiIntegrationVersion) -> int:
    return int(getattr(version, "version_number", 0) or 0)


async def load_profile(db: AsyncSession, server: McpServer) -> ApiIntegrationProfile:
    result = await db.execute(
        select(ApiIntegrationProfile).where(
            ApiIntegrationProfile.tool_server_id == server.id
        )
    )
    profile = result.scalar_one_or_none()
    if profile is None:
        raise ProjectionValidationError(
            "API integration profile is missing.",
            [
                _problem(
                    "missing_profile",
                    "integration_id",
                    "The tool server has no API integration profile.",
                    "Recreate the integration.",
                )
            ],
            code="not_found",
            status_code=404,
        )
    return profile


async def load_version_operations(
    db: AsyncSession, version_id: uuid.UUID
) -> list[ApiOperation]:
    result = await db.execute(
        select(ApiOperation)
        .where(ApiOperation.api_integration_version_id == version_id)
        .order_by(ApiOperation.operation_key)
    )
    return list(result.scalars().all())


class CuratorProjector:
    """Version catalogue persistence, in-place curation, activation projection."""

    # ── Collision detection ───────────────────────────────────────────────

    async def find_tool_name_collisions(
        self,
        db: AsyncSession,
        server: McpServer,
        entries: list[tuple[str, str]] | list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        """Find tenant-wide tool-name collisions for candidate operations.

        ``entries`` are ``(operation_key, tool_name)`` pairs (or dicts with
        those keys). A retained tool row / operation belonging to the same
        stable identity (same operation key + same tool name) is NOT a
        collision (stable-row reuse); every other match is.
        """
        normalized: list[tuple[str, str]] = []
        for entry in entries:
            if isinstance(entry, dict):
                op_key = str(entry.get("operation_key") or "")
                tool_name = str(entry.get("tool_name") or "")
            else:
                op_key, tool_name = str(entry[0]), str(entry[1])
            normalized.append((op_key, tool_name))

        collisions: list[dict[str, str]] = []
        if not normalized:
            return collisions

        # Duplicate tool names inside the candidate itself.
        by_name: dict[str, list[str]] = {}
        for op_key, tool_name in normalized:
            by_name.setdefault(tool_name, []).append(op_key)
        for tool_name, keys in by_name.items():
            unique_keys = sorted(set(keys))
            if len(unique_keys) > 1:
                collisions.append(
                    {
                        "code": "tool_name_collision",
                        "field": "tool_name",
                        "tool_name": tool_name,
                        "operation_key": unique_keys[0],
                        "problem": (
                            f"Tool name '{tool_name}' is derived by multiple "
                            f"operations: {', '.join(unique_keys)}."
                        ),
                        "remedy": "Make the operation identities unique in the specification.",
                    }
                )

        names = sorted({name for _, name in normalized})
        key_for_name = {name: keys[0] for name, keys in by_name.items()}

        # Tenant-wide tool rows (both kinds).
        stmt = (
            select(McpTool)
            .join(McpServer, McpServer.id == McpTool.server_id)
            .where(McpTool.name.in_(names))
        )
        if getattr(server, "tenant_id", None) is not None:
            stmt = stmt.where(McpServer.tenant_id == server.tenant_id)
        else:
            stmt = stmt.where(McpServer.tenant_id.is_(None))
        existing_tools = (await db.execute(stmt)).scalars().all()
        for tool in existing_tools:
            candidate_key = key_for_name.get(tool.name, "")
            same_identity = (
                tool.server_id == server.id
                and _normalize_text(tool.original_name) == candidate_key
            )
            if same_identity:
                continue
            collisions.append(
                {
                    "code": "tool_name_collision",
                    "field": "tool_name",
                    "tool_name": tool.name,
                    "operation_key": candidate_key,
                    "problem": (
                        f"Tool name '{tool.name}' already exists in this workspace "
                        f"(retained by another tool row: '{tool.original_name}')."
                    ),
                    "remedy": (
                        "Reject the upgrade or adjust the specification's operationId "
                        "so the derived tool name is unique. No existing row is overwritten."
                    ),
                }
            )

        # Catalogue rows across all versions of this integration. A different
        # operation identity that derives the same tool name would alias a
        # retained stable row at activation time.
        op_stmt = (
            select(ApiOperation, ApiIntegrationVersion.version_number)
            .join(
                ApiIntegrationVersion,
                ApiIntegrationVersion.id == ApiOperation.api_integration_version_id,
            )
            .join(
                ApiIntegrationProfile,
                ApiIntegrationProfile.id == ApiIntegrationVersion.profile_id,
            )
            .where(
                ApiIntegrationProfile.tool_server_id == server.id,
                ApiOperation.tool_name.in_(names),
            )
        )
        for operation, version_number in (await db.execute(op_stmt)).all():
            candidate_key = key_for_name.get(operation.tool_name, "")
            if operation.operation_key == candidate_key:
                continue
            collisions.append(
                {
                    "code": "tool_name_collision",
                    "field": "tool_name",
                    "tool_name": operation.tool_name,
                    "operation_key": candidate_key,
                    "problem": (
                        f"Tool name '{operation.tool_name}' is already used by operation "
                        f"'{operation.operation_key}' in version {version_number}."
                    ),
                    "remedy": (
                        "Adjust the specification's operationId so the derived tool name "
                        "is unique across the integration's versions."
                    ),
                }
            )

        # De-duplicate collision reports by (tool_name, operation_key, problem).
        seen: set[tuple[str, str, str]] = set()
        deduped: list[dict[str, str]] = []
        for item in collisions:
            marker = (
                item.get("tool_name", ""),
                item.get("operation_key", ""),
                item.get("problem", ""),
            )
            if marker in seen:
                continue
            seen.add(marker)
            deduped.append(item)
        return deduped

    # ── Catalogue persistence ─────────────────────────────────────────────

    async def persist_version_catalogue(
        self,
        db: AsyncSession,
        version: ApiIntegrationVersion,
        parsed_spec: Any,
        curation: dict[str, dict[str, Any]] | None = None,
    ) -> list[ApiOperation]:
        """Persist the full imported catalogue for *version*.

        ``curation`` maps ``operation_key`` → ``{"is_selected": bool,
        "curated_description": str|None}``. Operations default unexposed.
        No tool projection happens here (draft/inactive versions never
        project until activation).
        """
        curation = curation or {}
        rows: list[ApiOperation] = []
        now = datetime.now(timezone.utc)
        for parsed_op in parsed_spec.operations:
            entry = curation.get(parsed_op.operation_key) or {}
            is_selected = bool(entry.get("is_selected", False))
            curated_description = _normalize_text(entry.get("curated_description"))
            row = ApiOperation(
                api_integration_version_id=version.id,
                version=version,
                operation_key=parsed_op.operation_key,
                operation_id=getattr(parsed_op, "operation_id", None),
                method=parsed_op.method,
                path=parsed_op.path,
                summary=getattr(parsed_op, "summary", None),
                api_description=getattr(parsed_op, "api_description", None),
                curated_description=curated_description,
                input_schema=parsed_op.input_schema,
                response_schema=getattr(parsed_op, "response_schema", None),
                tool_name=parsed_op.tool_name,
                is_selected=is_selected,
                sync_status=(
                    ApiOperationSyncStatus.pending
                    if is_selected
                    else ApiOperationSyncStatus.inactive
                ),
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            rows.append(row)
        await db.flush()
        return rows

    # ── In-place curation ─────────────────────────────────────────────────

    async def update_version_curation(
        self,
        db: AsyncSession,
        server: McpServer,
        version: ApiIntegrationVersion,
        updates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Apply in-place exposure/description edits on one version.

        Each update dict may carry: ``operation_key`` (or ``operation_id`` /
        ``id``), optional ``is_selected`` and optional ``curated_description``
        (present → set, ``None``/empty → clear the override).

        For the active version on an active integration the stable tool row is
        projected/unprojected immediately, preserving the row, grants and
        bindings. For draft/inactive versions (or an inactive integration) the
        catalogue updates only.
        """
        profile = await load_profile(db, server)
        operations = await load_version_operations(db, version.id)
        by_key = {op.operation_key: op for op in operations}
        by_op_id = {
            op.operation_id: op for op in operations if op.operation_id
        }
        by_id = {op.id: op for op in operations}

        errors: list[dict[str, str]] = []
        changed: list[ApiOperation] = []
        resolved_updates: list[tuple[ApiOperation, dict[str, Any]]] = []
        for item in updates:
            if not isinstance(item, dict):
                errors.append(
                    _problem(
                        "invalid_operation_update",
                        "operations",
                        "Each operation update must be an object.",
                        "Provide {operation_key, is_selected?, curated_description?}.",
                    )
                )
                continue
            op: ApiOperation | None = None
            raw_key = item.get("operation_key")
            raw_op_id = item.get("operation_id")
            raw_id = item.get("id")
            if raw_key is not None:
                op = by_key.get(str(raw_key))
            if op is None and raw_op_id is not None:
                op = by_op_id.get(str(raw_op_id))
            if op is None and raw_id is not None:
                try:
                    op = by_id.get(uuid.UUID(str(raw_id)))
                except (ValueError, TypeError):
                    op = None
            if op is None:
                errors.append(
                    _problem(
                        "operation_not_found",
                        "operation_key",
                        f"Operation '{raw_key or raw_op_id or raw_id}' was not found in this version.",
                        "Use an operation_key from the version's operation catalogue.",
                    )
                )
                continue
            resolved_updates.append((op, item))

        if errors:
            raise ProjectionValidationError(
                "One or more operation updates are invalid.",
                errors,
                code="validation_failed",
                status_code=404 if all(e["code"] == "operation_not_found" for e in errors) else 422,
            )

        touched: dict[uuid.UUID, ApiOperation] = {}
        now = datetime.now(timezone.utc)
        for op, item in resolved_updates:
            dirty = False
            if "is_selected" in item and item["is_selected"] is not None:
                new_selected = bool(item["is_selected"])
                if op.is_selected != new_selected:
                    op.is_selected = new_selected
                    dirty = True
            if "curated_description" in item:
                new_desc = _normalize_text(item.get("curated_description"))
                if _normalize_text(op.curated_description) != new_desc:
                    op.curated_description = new_desc
                    dirty = True
            if dirty:
                op.updated_at = now
                touched[op.id] = op
        await db.flush()

        is_active_version = profile.active_version_id == version.id
        server_active = server.status == McpServerStatus.active
        if is_active_version and server_active:
            tools = (
                await db.execute(
                    select(McpTool).where(McpTool.server_id == server.id)
                )
            ).scalars().all()
            tools_by_name = {tool.name: tool for tool in tools}
            for op in touched.values():
                await self._apply_active_operation(
                    db, server, op, tools_by_name, sync_status_active=True
                )
        else:
            for op in touched.values():
                op.sync_status = (
                    ApiOperationSyncStatus.pending
                    if op.is_selected and not is_active_version
                    else ApiOperationSyncStatus.inactive
                )
        await db.flush()

        return {
            "version": version,
            "operations": operations,
            "updated_operations": list(touched.values()),
            "exposed_count": sum(1 for op in operations if op.is_selected),
            "catalogue_count": len(operations),
            "version_is_active": is_active_version and server_active,
        }

    async def _apply_active_operation(
        self,
        db: AsyncSession,
        server: McpServer,
        op: ApiOperation,
        tools_by_name: dict[str, McpTool],
        *,
        sync_status_active: bool = True,
    ) -> McpTool:
        """Create/update/reactivate (or deactivate) one stable tool row."""
        row = tools_by_name.get(op.tool_name)
        description = effective_description(op)
        if row is None:
            now = datetime.now(timezone.utc)
            row = McpTool(
                server_id=server.id,
                tenant_id=server.tenant_id,
                name=op.tool_name,
                original_name=op.operation_key,
                description=description,
                input_schema=op.input_schema,
                api_operation_id=op.id,
                is_active=bool(op.is_selected and sync_status_active),
                requires_per_identity_credentials=None,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            tools_by_name[op.tool_name] = row
        else:
            row.original_name = op.operation_key
            row.description = description
            row.input_schema = op.input_schema
            row.api_operation_id = op.id
            row.is_active = bool(op.is_selected and sync_status_active)
            row.updated_at = datetime.now(timezone.utc)
            if server.tenant_id is not None:
                row.tenant_id = server.tenant_id
        op.sync_status = (
            ApiOperationSyncStatus.active
            if (op.is_selected and sync_status_active)
            else ApiOperationSyncStatus.inactive
        )
        op.updated_at = datetime.now(timezone.utc)
        return row

    # ── Activation prerequisites ──────────────────────────────────────────

    async def validate_activation_prerequisites(
        self,
        db: AsyncSession,
        version: ApiIntegrationVersion,
        server: McpServer,
    ) -> None:
        """Validate everything required before activating *version*.

        Raises :class:`ActivationPrerequisiteError` with all problems found.
        """
        from app.services.api_integration.sessions import session_is_usable

        errors: list[dict[str, str]] = []

        if version.parse_status == ApiSpecParseStatus.invalid:
            errors.append(
                _problem(
                    "invalid_specification",
                    "specification",
                    "The version's specification is invalid.",
                    "Re-import a valid OpenAPI 3.x specification.",
                )
            )

        # Slug namespace validity / reserved prefixes.
        slug = str(getattr(server, "slug", "") or "")
        if (
            not slug
            or not _SLUG_RE.match(slug)
            or slug in RESERVED_SERVER_NAMES
            or slug in SYSTEM_MANAGED_SERVER_SLUGS
            or slug.startswith(("system-", "decision-", "cc-"))
        ):
            errors.append(
                _problem(
                    "invalid_slug",
                    "slug",
                    f"The slug '{slug}' is not a valid tool namespace.",
                    "Use a lowercase slug not reserved for system, decision or cc tools.",
                )
            )

        # Credential-free, absolute base URL snapshot.
        base_url = str(getattr(version, "base_url", "") or "").strip()
        parts = urllib.parse.urlsplit(base_url) if base_url else None
        if (
            not base_url
            or parts is None
            or parts.scheme not in ("http", "https")
            or not parts.netloc
        ):
            errors.append(
                _problem(
                    "invalid_base_url",
                    "base_url",
                    "The version has no usable base_url snapshot.",
                    "Import a specification whose server URL is an absolute http(s) URL.",
                )
            )

        operations = await load_version_operations(db, version.id)
        exposed = [op for op in operations if op.is_selected]
        if not exposed:
            errors.append(
                _problem(
                    "no_exposed_operations",
                    "operations",
                    "At least one operation must be exposed before activation.",
                    "Enable at least one operation in the version's catalogue.",
                )
            )
        missing_descriptions = [
            op.operation_key for op in exposed if not effective_description(op)
        ]
        if missing_descriptions:
            errors.append(
                _problem(
                    "missing_tool_description",
                    "operations",
                    "Exposed operations are missing a tool description: "
                    + ", ".join(sorted(missing_descriptions))
                    + ".",
                    "Provide a curated description for each exposed operation "
                    "(or use a specification with API descriptions).",
                )
            )

        # At least one active usable session; no active session may be unusable.
        sessions = (
            await db.execute(
                select(McpSession).where(McpSession.server_id == server.id)
            )
        ).scalars().all()
        active_sessions = [s for s in sessions if s.is_active]
        if not active_sessions:
            errors.append(
                _problem(
                    "no_active_session",
                    "sessions",
                    "The integration has no active session.",
                    "Create and activate at least one API session (api_key, bearer_token, basic_auth or none).",
                )
            )
        else:
            unusable: list[str] = []
            for session in active_sessions:
                if session_is_usable(session):
                    continue
                auth = _enum_value(session.auth_type)
                if session.auth_type in (
                    McpSessionAuthType.oauth2,
                    McpSessionAuthType.passthrough,
                ):
                    reason = f"unsupported auth type '{auth}'"
                else:
                    reason = "required credentials are not configured"
                unusable.append(f"{session.name} ({reason})")
            if unusable:
                errors.append(
                    _problem(
                        "session_not_usable",
                        "sessions",
                        "Active sessions are missing required authentication details: "
                        + "; ".join(unusable)
                        + ".",
                        "Configure the required credentials (or auth_type 'none') "
                        "for the active session(s).",
                    )
                )

        # Tenant-wide tool-name collisions.
        collisions = await self.find_tool_name_collisions(
            db,
            server,
            [(op.operation_key, op.tool_name) for op in operations],
        )
        for collision in collisions:
            errors.append(
                {
                    "code": collision.get("code", "tool_name_collision"),
                    "field": collision.get("field", "tool_name"),
                    "problem": collision.get("problem", "Tool name collision."),
                    "remedy": collision.get(
                        "remedy",
                        "Adjust the operation identity so the derived tool name is unique.",
                    ),
                }
            )

        if errors:
            raise ActivationPrerequisiteError(
                "Activation prerequisites are not met.",
                errors,
            )

    # ── Projection: activation / rollback ─────────────────────────────────

    async def activate_version_projection(
        self,
        db: AsyncSession,
        version: ApiIntegrationVersion,
        *,
        server: McpServer | None = None,
        activated_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Project *version* as the active version (forward activation or rollback)."""
        profile = (
            await db.execute(
                select(ApiIntegrationProfile).where(
                    ApiIntegrationProfile.id == version.profile_id
                )
            )
        ).scalar_one_or_none()
        if profile is None:
            raise ProjectionValidationError(
                "API integration profile is missing.",
                code="not_found",
                status_code=404,
            )
        if server is None:
            server = await db.get(McpServer, profile.tool_server_id)
        if server is None:
            raise ProjectionValidationError(
                "API integration not found.",
                code="not_found",
                status_code=404,
            )

        versions = (
            await db.execute(
                select(ApiIntegrationVersion).where(
                    ApiIntegrationVersion.profile_id == profile.id
                )
            )
        ).scalars().all()
        operations = await load_version_operations(db, version.id)
        now = datetime.now(timezone.utc)

        # Demote the previous active version (if different).
        demoted: ApiIntegrationVersion | None = None
        for other in versions:
            if other.id == version.id:
                continue
            if other.status == ApiVersionStatus.active:
                other.status = ApiVersionStatus.inactive
                demoted = other

        # Stable projected tool rows.
        existing_tools = (
            await db.execute(
                select(McpTool).where(McpTool.server_id == server.id)
            )
        ).scalars().all()
        tools_by_name = {tool.name: tool for tool in existing_tools}
        version_tool_names = {op.tool_name for op in operations}
        selected_count = 0
        for op in operations:
            if op.is_selected:
                selected_count += 1
            await self._apply_active_operation(
                db,
                server,
                op,
                tools_by_name,
                sync_status_active=True,
            )
            # _apply_active_operation sets is_active only when selected.
        for tool in existing_tools:
            if tool.name in version_tool_names:
                continue
            # Absent from the activated version: hide and clear the link while
            # preserving the row, permission grants and skill bindings.
            tool.is_active = False
            tool.api_operation_id = None
            tool.updated_at = now

        # Operations of every other version wait as pending/inactive.
        other_ops = (
            await db.execute(
                select(ApiOperation)
                .join(
                    ApiIntegrationVersion,
                    ApiIntegrationVersion.id == ApiOperation.api_integration_version_id,
                )
                .where(
                    ApiIntegrationVersion.profile_id == profile.id,
                    ApiIntegrationVersion.id != version.id,
                )
            )
        ).scalars().all()
        for op in other_ops:
            op.sync_status = (
                ApiOperationSyncStatus.pending
                if op.is_selected
                else ApiOperationSyncStatus.inactive
            )
            op.updated_at = now

        # Version / profile / tool-server cutover.
        version.status = ApiVersionStatus.active
        version.activated_by_id = activated_by_id
        version.activated_at = now
        profile.active_version_id = version.id
        if profile.activated_at is None:
            profile.activated_at = now
        profile.updated_at = now
        server.status = McpServerStatus.active
        server.updated_at = now
        # Display mirror only; the executor always uses the version snapshot.
        server.base_url = version.base_url
        await db.flush()

        active_tool_count = sum(1 for tool in tools_by_name.values() if tool.is_active)
        return {
            "version": version,
            "demoted_version": demoted,
            "active_version_id": version.id,
            "integration_id": server.id,
            "integration_status": server.status.value,
            "exposed_count": selected_count,
            "catalogue_count": len(operations),
            "tool_count": active_tool_count,
        }

    async def deactivate_integration_projection(
        self, db: AsyncSession, server: McpServer
    ) -> dict[str, Any]:
        """Hide all projected tools without deleting rows, grants or bindings."""
        profile = await load_profile(db, server)
        tools = (
            await db.execute(
                select(McpTool).where(McpTool.server_id == server.id)
            )
        ).scalars().all()
        hidden = 0
        now = datetime.now(timezone.utc)
        for tool in tools:
            if tool.is_active:
                hidden += 1
            tool.is_active = False
            tool.updated_at = now
        if profile.active_version_id is not None:
            active_ops = await load_version_operations(db, profile.active_version_id)
            for op in active_ops:
                op.sync_status = ApiOperationSyncStatus.inactive
                op.updated_at = now
        server.status = McpServerStatus.inactive
        server.updated_at = now
        profile.updated_at = now
        await db.flush()
        return {
            "integration_id": server.id,
            "integration_status": server.status.value,
            "hidden_tool_count": hidden,
            "active_version_id": profile.active_version_id,
        }

    async def delete_projection(self, db: AsyncSession, server: McpServer) -> int:
        """Delete projected tools (and their skill bindings) before server delete.

        ``ToolPermission`` rows cascade from the tool FK; ``SkillToolBinding``
        has no DB-level tool FK so references are removed explicitly. The
        profile/versions/operations are removed by the server delete cascade.
        """
        tools = (
            await db.execute(
                select(McpTool).where(McpTool.server_id == server.id)
            )
        ).scalars().all()
        if not tools:
            return 0
        tool_ids = [tool.id for tool in tools]
        await db.execute(
            SkillToolBinding.__table__.delete().where(
                SkillToolBinding.tool_id.in_(tool_ids)
            )
        )
        for tool in tools:
            await db.delete(tool)
        await db.flush()
        return len(tools)
