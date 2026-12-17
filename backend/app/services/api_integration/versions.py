"""API integration version service.

Owns version snapshots, changed-only comparison against the active version,
save-only-when-changed, activation/rollback, traceability and optional draft
discard. No automatic or background activation exists — every cutover is an
explicit activation call.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models.api_integration import (
    ApiIntegrationProfile,
    ApiIntegrationVersion,
    ApiOperation,
    ApiSpecParseStatus,
    ApiVersionStatus,
)
from app.db.models.mcp_hub import McpServer
from app.services.api_integration.openapi_importer import (
    OpenApiImportError,
    OpenApiImporter,
    ParsedSpec,
    diff_operation_facts,
    operation_facts,
)
from app.services.api_integration.projector import (
    ActivationPrerequisiteError,
    CuratorProjector,
    ProjectionValidationError,
    is_version_editable,
)


# ── Errors & results ─────────────────────────────────────────────────────────


class VersionValidationError(Exception):
    """Invalid version input/transition mapped to a structured 4xx."""

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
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


class VersionConflictError(VersionValidationError):
    """Tool-name collision or view-only/active-discard conflict."""

    def __init__(
        self,
        message: str,
        errors: list[dict[str, Any]] | None = None,
        *,
        code: str = "version_conflict",
        status_code: int = 409,
    ) -> None:
        super().__init__(message, errors, code=code, status_code=status_code)


class VersionNotFoundError(Exception):
    """Version (or owning integration) not found in the calling tenant."""

    def __init__(self, message: str = "Version not found") -> None:
        super().__init__(message)
        self.message = message
        self.code = "version_not_found"
        self.status_code = 404

    def to_detail(self) -> dict[str, Any]:
        return {"error": self.code, "message": self.message, "problems": []}


@dataclass
class VersionSaveResult:
    """Outcome of saving an upgraded specification."""

    changed: bool
    message: str
    version: ApiIntegrationVersion | None
    base_version_id: uuid.UUID | None
    change_summary: dict[str, Any] | None
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    candidate_catalogue: list[dict[str, Any]] = field(default_factory=list)
    version_number: int | None = None

    def to_response(self, *, version_summary: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "message": self.message,
            "version": version_summary,
            "base_version_id": str(self.base_version_id) if self.base_version_id else None,
            "change_summary": self.change_summary,
            "counts": self.counts,
            "warnings": self.warnings,
        }


@dataclass
class CandidateComparison:
    """Changed-only comparison of a candidate spec against the base version."""

    parsed: ParsedSpec
    base_version: ApiIntegrationVersion | None
    counts: dict[str, int]
    changed_operations: list[dict[str, Any]]
    candidate_catalogue: list[dict[str, Any]]
    curation_changes: list[dict[str, Any]]
    change_summary: dict[str, Any]
    has_changes: bool

    def candidate_metadata(self) -> dict[str, Any]:
        return {
            "source_format": self.parsed.source_format.value,
            "spec_title": self.parsed.spec_title,
            "spec_version": self.parsed.spec_version,
            "base_url": self.parsed.base_url,
            "content_hash": self.parsed.content_hash,
            "parse_status": self.parsed.parse_status.value,
            "warnings": self.parsed.warnings,
        }

    def to_result(self) -> dict[str, Any]:
        return {
            "base_version_id": (
                str(self.base_version.id) if self.base_version else None
            ),
            "base_version_number": (
                self.base_version.version_number if self.base_version else None
            ),
            "candidate": self.candidate_metadata(),
            "warnings": self.parsed.warnings,
            "changed_operations": self.changed_operations,
            "counts": self.counts,
            "candidate_catalogue": self.candidate_catalogue,
        }


# ── Helpers ──────────────────────────────────────────────────────────────────


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _effective_description(
    curated: str | None,
    api_description: str | None,
    summary: str | None = None,
) -> str | None:
    curated_text = _normalize_text(curated)
    if curated_text:
        return curated_text
    return _normalize_text(api_description) or _normalize_text(summary)


def _version_operations(version: ApiIntegrationVersion) -> list[ApiOperation]:
    return list(getattr(version, "operations", []) or [])


def _base_facts(op: ApiOperation) -> dict[str, Any]:
    return operation_facts(
        method=op.method,
        path=op.path,
        summary=op.summary,
        api_description=op.api_description,
        input_schema=op.input_schema,
        response_schema=op.response_schema,
    )


class ApiIntegrationVersionService:
    """Version snapshots, comparison, save, activation/rollback and discard."""

    def __init__(self) -> None:
        self.projector = CuratorProjector()
        self.importer = OpenApiImporter()

    # ── Loading helpers ───────────────────────────────────────────────────

    async def _load_profile(
        self, db: AsyncSession, server: McpServer
    ) -> ApiIntegrationProfile:
        from app.services.api_integration.projector import load_profile

        return await load_profile(db, server)

    async def _load_versions(
        self, db: AsyncSession, profile: ApiIntegrationProfile
    ) -> list[ApiIntegrationVersion]:
        result = await db.execute(
            select(ApiIntegrationVersion)
            .options(selectinload(ApiIntegrationVersion.operations))
            .where(ApiIntegrationVersion.profile_id == profile.id)
            .order_by(ApiIntegrationVersion.version_number.asc())
        )
        return list(result.scalars().all())

    async def _get_version(
        self,
        db: AsyncSession,
        profile: ApiIntegrationProfile,
        version_id: uuid.UUID | str,
    ) -> ApiIntegrationVersion:
        parsed = version_id
        if not isinstance(parsed, uuid.UUID):
            try:
                parsed = uuid.UUID(str(version_id))
            except (ValueError, TypeError) as exc:
                raise VersionNotFoundError() from exc
        result = await db.execute(
            select(ApiIntegrationVersion)
            .options(selectinload(ApiIntegrationVersion.operations))
            .where(
                ApiIntegrationVersion.id == parsed,
                ApiIntegrationVersion.profile_id == profile.id,
            )
        )
        version = result.scalar_one_or_none()
        if version is None:
            raise VersionNotFoundError()
        return version

    def _base_version(
        self,
        profile: ApiIntegrationProfile,
        versions: list[ApiIntegrationVersion],
    ) -> ApiIntegrationVersion | None:
        if profile.active_version_id is not None:
            for version in versions:
                if version.id == profile.active_version_id:
                    return version
        if versions:
            return max(versions, key=lambda v: v.version_number)
        return None

    # ── Parsing / comparison ──────────────────────────────────────────────

    def _parse_candidate(
        self,
        content: str | dict[str, Any],
        *,
        slug: str,
        source_format: Any = None,
        source_url: str | None = None,
    ) -> ParsedSpec:
        try:
            return self.importer.parse(
                content,
                slug=slug,
                source_format=source_format,
                source_url=source_url,
            )
        except OpenApiImportError as exc:
            raise VersionValidationError(
                exc.message,
                exc.errors,
                code="invalid_specification",
                status_code=422,
            ) from exc

    async def _compare(
        self,
        db: AsyncSession,
        server: McpServer,
        profile: ApiIntegrationProfile,
        versions: list[ApiIntegrationVersion],
        base_version: ApiIntegrationVersion | None,
        parsed: ParsedSpec,
        curation_updates: list[dict[str, Any]] | None = None,
    ) -> CandidateComparison:
        base_ops = _version_operations(base_version) if base_version else []
        base_by_key = {op.operation_key: op for op in base_ops}
        base_by_tool = {op.tool_name: op for op in base_ops}

        candidate_catalogue: list[dict[str, Any]] = []
        changed_operations: list[dict[str, Any]] = []
        counts = {
            "added": 0,
            "removed": 0,
            "modified": 0,
            "unchanged": 0,
            "changed": 0,
            "total_candidate": len(parsed.operations),
            "total_base": len(base_ops),
        }

        candidate_keys: set[str] = set()
        for parsed_op in parsed.operations:
            key = parsed_op.operation_key
            candidate_keys.add(key)
            base_op = base_by_key.get(key)
            if base_op is None:
                change_type = "added"
                labels: list[str] = []
                is_selected = False
                curated = None
                counts["added"] += 1
            else:
                labels = diff_operation_facts(
                    _base_facts(base_op), parsed_op.facts
                )
                change_type = "modified" if labels else "unchanged"
                if labels:
                    counts["modified"] += 1
                else:
                    counts["unchanged"] += 1
                is_selected = bool(base_op.is_selected)
                curated = _normalize_text(base_op.curated_description)

            entry: dict[str, Any] = {
                "operation_key": key,
                "operation_id": parsed_op.operation_id,
                "method": parsed_op.method.value,
                "path": parsed_op.path,
                "summary": parsed_op.summary,
                "api_description": parsed_op.api_description,
                "curated_description": curated,
                "effective_description": _effective_description(
                    curated, parsed_op.api_description, parsed_op.summary
                ),
                "input_schema": parsed_op.input_schema,
                "response_schema": parsed_op.response_schema,
                "tool_name": parsed_op.tool_name,
                "is_selected": is_selected,
                "change_type": change_type,
                "changes": labels,
            }
            candidate_catalogue.append(entry)
            if change_type in ("added", "modified"):
                changed_operations.append(
                    {
                        "operation_key": key,
                        "change_type": change_type,
                        "tool_name": parsed_op.tool_name,
                        "method": parsed_op.method.value,
                        "path": parsed_op.path,
                        "summary": parsed_op.summary,
                        "api_description": parsed_op.api_description,
                        "changes": labels,
                    }
                )

        for base_op in sorted(base_ops, key=lambda op: op.operation_key):
            if base_op.operation_key in candidate_keys:
                continue
            counts["removed"] += 1
            changed_operations.append(
                {
                    "operation_key": base_op.operation_key,
                    "change_type": "removed",
                    "tool_name": base_op.tool_name,
                    "method": (
                        base_op.method.value
                        if hasattr(base_op.method, "value")
                        else str(base_op.method)
                    ),
                    "path": base_op.path,
                    "summary": base_op.summary,
                    "api_description": base_op.api_description,
                    "changes": [],
                }
            )

        # Apply optional candidate curation overrides (exposure/description).
        if curation_updates:
            entry_by_key = {e["operation_key"]: e for e in candidate_catalogue}
            entry_by_tool = {e["tool_name"]: e for e in candidate_catalogue}
            errors: list[dict[str, str]] = []
            for item in curation_updates:
                if not isinstance(item, dict):
                    errors.append(
                        {
                            "code": "invalid_operation_curation",
                            "field": "curation",
                            "problem": "Each curation entry must be an object.",
                            "remedy": "Provide {operation_key, is_selected?, curated_description?}.",
                        }
                    )
                    continue
                key = item.get("operation_key")
                entry = entry_by_key.get(str(key)) if key is not None else None
                if entry is None and item.get("tool_name") is not None:
                    entry = entry_by_tool.get(str(item.get("tool_name")))
                if entry is None:
                    errors.append(
                        {
                            "code": "operation_not_found",
                            "field": "operation_key",
                            "problem": f"Operation '{key}' was not found in the candidate specification.",
                            "remedy": "Use an operation_key from the candidate catalogue.",
                        }
                    )
                    continue
                if "is_selected" in item and item["is_selected"] is not None:
                    entry["is_selected"] = bool(item["is_selected"])
                if "curated_description" in item:
                    entry["curated_description"] = _normalize_text(
                        item.get("curated_description")
                    )
                    entry["effective_description"] = _effective_description(
                        entry["curated_description"],
                        entry["api_description"],
                        entry.get("summary"),
                    )
            if errors:
                raise VersionValidationError(
                    "One or more candidate curation entries are invalid.",
                    errors,
                    code="validation_failed",
                    status_code=422,
                )

        # Curation-only differences vs the base version (same identity).
        curation_changes: list[dict[str, Any]] = []
        for entry in candidate_catalogue:
            base_op = base_by_key.get(entry["operation_key"])
            if base_op is None:
                continue
            labels: list[str] = []
            if bool(base_op.is_selected) != bool(entry["is_selected"]):
                labels.append("exposure")
            if _normalize_text(base_op.curated_description) != entry["curated_description"]:
                labels.append("curated description")
            if labels:
                curation_changes.append(
                    {
                        "operation_key": entry["operation_key"],
                        "tool_name": entry["tool_name"],
                        "changes": labels,
                    }
                )

        counts["changed"] = counts["added"] + counts["removed"] + counts["modified"]
        changed_operations.sort(
            key=lambda item: (
                {"added": 0, "modified": 1, "removed": 2}.get(
                    item["change_type"], 3
                ),
                item["operation_key"],
            )
        )
        change_summary = {
            "counts": dict(counts),
            "changed_operations": [
                {
                    "operation_key": item["operation_key"],
                    "change_type": item["change_type"],
                    "changes": item["changes"],
                }
                for item in changed_operations
            ],
            "added": [
                item["operation_key"]
                for item in changed_operations
                if item["change_type"] == "added"
            ],
            "removed": [
                item["operation_key"]
                for item in changed_operations
                if item["change_type"] == "removed"
            ],
            "modified": [
                item["operation_key"]
                for item in changed_operations
                if item["change_type"] == "modified"
            ],
            "curation_changes": curation_changes,
        }
        has_changes = bool(changed_operations or curation_changes)
        return CandidateComparison(
            parsed=parsed,
            base_version=base_version,
            counts=counts,
            changed_operations=changed_operations,
            candidate_catalogue=candidate_catalogue,
            curation_changes=curation_changes,
            change_summary=change_summary,
            has_changes=has_changes,
        )

    async def compare_candidate(
        self,
        db: AsyncSession,
        server: McpServer,
        content: str | dict[str, Any],
        source_format: Any = None,
        source_url: str | None = None,
    ) -> CandidateComparison:
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        base_version = self._base_version(profile, versions)
        effective_source_url = (
            source_url.strip() or None
            if source_url is not None
            else (
                getattr(base_version, "source_url", None)
                if base_version is not None
                else None
            )
        )
        parsed = self._parse_candidate(
            content,
            slug=server.slug,
            source_format=source_format,
            source_url=effective_source_url,
        )
        return await self._compare(
            db, server, profile, versions, base_version, parsed
        )

    # ── Initial version ───────────────────────────────────────────────────

    async def create_initial_version(
        self,
        db: AsyncSession,
        server: McpServer,
        content: str | dict[str, Any],
        source_format: Any = None,
        *,
        created_by_id: uuid.UUID | None = None,
        source_url: str | None = None,
    ) -> ApiIntegrationVersion:
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        if versions:
            raise VersionConflictError(
                "A specification has already been imported for this integration; "
                "use the upgrade flow to save a new version.",
                [
                    {
                        "code": "initial_import_not_allowed",
                        "field": "integration_id",
                        "problem": "Version 1 already exists for this integration.",
                        "remedy": "Upload the upgraded specification through the version save flow.",
                    }
                ],
                code="initial_import_not_allowed",
                status_code=409,
            )
        parsed = self._parse_candidate(
            content,
            slug=server.slug,
            source_format=source_format,
            source_url=source_url,
        )

        collisions = await self.projector.find_tool_name_collisions(
            db,
            server,
            [(op.operation_key, op.tool_name) for op in parsed.operations],
        )
        if collisions:
            raise VersionConflictError(
                "Tool-name collision detected; the specification was not imported.",
                collisions,
                code="tool_name_collision",
                status_code=409,
            )

        version = ApiIntegrationVersion(
            profile_id=profile.id,
            version_number=1,
            status=ApiVersionStatus.draft,
            source_format=parsed.source_format,
            spec_title=parsed.spec_title,
            spec_version=parsed.spec_version,
            base_url=parsed.base_url,
            source_url=source_url,
            source_document=parsed.source_document,
            content_hash=parsed.content_hash,
            parse_status=parsed.parse_status,
            parse_errors=[],
            warnings=parsed.warnings,
            base_version_id=None,
            change_summary=None,
            created_by_id=created_by_id,
            created_at=datetime.now(timezone.utc),
        )
        db.add(version)
        await db.flush()
        try:
            await self.projector.persist_version_catalogue(db, version, parsed)
        except Exception:
            await db.rollback()
            raise
        await db.flush()
        return version

    # ── Upgrade save ──────────────────────────────────────────────────────

    async def save_upgrade_version(
        self,
        db: AsyncSession,
        server: McpServer,
        content: str | dict[str, Any],
        source_format: Any = None,
        curation_updates: list[dict[str, Any]] | None = None,
        *,
        created_by_id: uuid.UUID | None = None,
        source_url: str | None = None,
    ) -> VersionSaveResult:
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        base_version = self._base_version(profile, versions)
        # Preserve the saved source URL across upgrades unless explicitly changed;
        # it is also the document base for resolving relative server URLs.
        if source_url is None:
            effective_source_url = (
                getattr(base_version, "source_url", None)
                if base_version is not None
                else None
            )
        else:
            effective_source_url = source_url.strip() or None
        parsed = self._parse_candidate(
            content,
            slug=server.slug,
            source_format=source_format,
            source_url=effective_source_url,
        )
        comparison = await self._compare(
            db,
            server,
            profile,
            versions,
            base_version,
            parsed,
            curation_updates=curation_updates,
        )

        if not comparison.has_changes:
            return VersionSaveResult(
                changed=False,
                message="No changes",
                version=None,
                base_version_id=(
                    base_version.id if base_version is not None else None
                ),
                change_summary=comparison.change_summary,
                counts=comparison.counts,
                warnings=parsed.warnings,
                candidate_catalogue=comparison.candidate_catalogue,
                version_number=None,
            )

        collisions = await self.projector.find_tool_name_collisions(
            db,
            server,
            [
                (entry["operation_key"], entry["tool_name"])
                for entry in comparison.candidate_catalogue
            ],
        )
        if collisions:
            raise VersionConflictError(
                "Tool-name collision blocks saving this version.",
                collisions,
                code="tool_name_collision",
                status_code=409,
            )

        next_number = (
            max((v.version_number for v in versions), default=0) + 1
        )
        version = ApiIntegrationVersion(
            profile_id=profile.id,
            version_number=next_number,
            status=ApiVersionStatus.draft,
            source_format=parsed.source_format,
            spec_title=parsed.spec_title,
            spec_version=parsed.spec_version,
            base_url=parsed.base_url,
            source_url=effective_source_url,
            source_document=parsed.source_document,
            content_hash=parsed.content_hash,
            parse_status=parsed.parse_status,
            parse_errors=[],
            warnings=parsed.warnings,
            base_version_id=base_version.id if base_version is not None else None,
            change_summary=comparison.change_summary,
            created_by_id=created_by_id,
            created_at=datetime.now(timezone.utc),
        )
        db.add(version)
        await db.flush()
        curation = {
            entry["operation_key"]: {
                "is_selected": entry["is_selected"],
                "curated_description": entry["curated_description"],
            }
            for entry in comparison.candidate_catalogue
        }
        try:
            await self.projector.persist_version_catalogue(
                db, version, parsed, curation
            )
        except Exception:
            await db.rollback()
            raise
        await db.flush()
        return VersionSaveResult(
            changed=True,
            message="Version saved.",
            version=version,
            base_version_id=base_version.id if base_version is not None else None,
            change_summary=comparison.change_summary,
            counts=comparison.counts,
            warnings=parsed.warnings,
            candidate_catalogue=comparison.candidate_catalogue,
            version_number=version.version_number,
        )

    # ── Listing / detail ──────────────────────────────────────────────────

    async def list_versions(
        self, db: AsyncSession, server: McpServer
    ) -> list[tuple[ApiIntegrationVersion, bool, bool]]:
        """Return ``(version, editable, is_active)`` newest first."""
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        ordered = sorted(versions, key=lambda v: v.version_number, reverse=True)
        return [
            (
                version,
                is_version_editable(profile, version, versions),
                profile.active_version_id == version.id,
            )
            for version in ordered
        ]

    async def get_version_context(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        version = await self._get_version(db, profile, version_id)
        return {
            "version": version,
            "profile": profile,
            "versions": versions,
            "editable": is_version_editable(profile, version, versions),
            "is_active": profile.active_version_id == version.id,
        }

    # ── In-place operations update ────────────────────────────────────────

    async def update_version_operations(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
        updates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        context = await self.get_version_context(db, server, version_id)
        version: ApiIntegrationVersion = context["version"]
        if not context["editable"]:
            raise VersionConflictError(
                "This version is view-only and cannot be modified.",
                [
                    {
                        "code": "version_not_editable",
                        "field": "version_id",
                        "problem": (
                            "Only the active version and the latest draft are editable; "
                            "other inactive versions are view-only."
                        ),
                        "remedy": "Activate this version or edit the active/latest-draft version.",
                    }
                ],
                code="version_not_editable",
                status_code=409,
            )
        try:
            result = await self.projector.update_version_curation(
                db, server, version, updates
            )
        except ProjectionValidationError as exc:
            if exc.code == "validation_failed" and exc.status_code == 404:
                raise VersionValidationError(
                    exc.message,
                    exc.errors,
                    code="operation_not_found",
                    status_code=404,
                ) from exc
            if exc.status_code == 404:
                raise VersionValidationError(
                    exc.message, exc.errors, code=exc.code, status_code=404
                ) from exc
            raise VersionValidationError(
                exc.message, exc.errors, code=exc.code
            ) from exc
        return {
            **result,
            "editable": context["editable"],
            "is_active": context["is_active"],
        }

    # ── Activation / rollback ─────────────────────────────────────────────

    async def activate_version(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
        *,
        activated_by_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        profile = await self._load_profile(db, server)
        versions = await self._load_versions(db, profile)
        version = await self._get_version(db, profile, version_id)
        await self.projector.validate_activation_prerequisites(
            db, version, server
        )
        summary = await self.projector.activate_version_projection(
            db,
            version,
            server=server,
            activated_by_id=activated_by_id,
        )
        summary["profile"] = profile
        summary["versions"] = versions
        return summary

    async def discard_version(
        self,
        db: AsyncSession,
        server: McpServer,
        version_id: uuid.UUID | str,
    ) -> dict[str, Any]:
        profile = await self._load_profile(db, server)
        version = await self._get_version(db, profile, version_id)
        if (
            profile.active_version_id == version.id
            or version.status == ApiVersionStatus.active
        ):
            raise VersionConflictError(
                "The active version cannot be discarded.",
                [
                    {
                        "code": "active_version_cannot_be_discarded",
                        "field": "version_id",
                        "problem": "The active version cannot be discarded.",
                        "remedy": "Activate a different version first, or keep this version.",
                    }
                ],
                code="active_version_cannot_be_discarded",
                status_code=409,
            )
        if version.status != ApiVersionStatus.draft:
            raise VersionConflictError(
                "Only unactivated draft versions can be discarded.",
                [
                    {
                        "code": "version_not_discardable",
                        "field": "version_id",
                        "problem": (
                            "Only a draft version that has never been activated can be discarded."
                        ),
                        "remedy": "Activate another version to supersede an inactive version.",
                    }
                ],
                code="version_not_discardable",
                status_code=409,
            )
        version_number = version.version_number
        # Clear traceability references before removal (FK is SET NULL).
        await db.execute(
            update(ApiIntegrationVersion)
            .where(ApiIntegrationVersion.base_version_id == version.id)
            .values(base_version_id=None)
        )
        await db.delete(version)
        await db.flush()
        return {
            "discarded_version_id": version.id,
            "version_number": version_number,
        }
